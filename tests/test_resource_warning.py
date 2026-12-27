"""A handle opened and dropped without ``close()`` warns, and only warns."""

import asyncio
import gc
import gzip
import subprocess
import sys
import warnings

import pytest

import aiogzip

INCOMPLETE = "the gzip member was never finalized and the output is incomplete"


@pytest.fixture
def path(tmp_path):
    path = tmp_path / "in.gz"
    path.write_bytes(gzip.compress(b"a\nb\n"))
    return path


def _collected(caught):
    gc.collect()
    return [str(w.message) for w in caught if "unclosed AsyncGzip" in str(w.message)]


@pytest.mark.parametrize(
    ("mode", "name"),
    [
        ("rb", "AsyncGzipBinaryFile"),
        ("rt", "AsyncGzipTextFile"),
        ("wb", "AsyncGzipBinaryFile"),
        ("wt", "AsyncGzipTextFile"),
    ],
)
async def test_dropped_handle_warns_once(path, mode, name):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        f = await aiogzip.open(str(path), mode)
        del f
        messages = _collected(caught)
    expected = f"unclosed {name} name={str(path)!r} mode={mode!r}"
    if mode[0] == "w":
        expected += f"; {INCOMPLETE}"
    assert messages == [expected]


@pytest.mark.parametrize("mode", ["rb", "rt", "wb", "wt"])
async def test_no_warning_without_a_leak(path, tmp_path, mode):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        async with aiogzip.open(path, mode):
            pass
        aiogzip.open(path, mode)  # never opened
        failed = aiogzip.open(tmp_path / "missing" / "x.gz", mode)
        with pytest.raises(FileNotFoundError):
            await failed
        del failed
        with pytest.raises(ValueError):
            aiogzip.open(path, mode, compresslevel=99)
        assert _collected(caught) == []


async def test_the_finalizer_does_not_touch_the_file():
    class Sink:
        calls = []

        async def write(self, data):
            self.calls.append("write")
            return len(data)

        async def close(self):
            self.calls.append("close")

    f = await aiogzip.open(None, "wb", fileobj=Sink(), closefd=True)
    before = list(Sink.calls)
    with pytest.warns(ResourceWarning, match=INCOMPLETE):
        del f
        gc.collect()
    assert Sink.calls == before


class _Hostile:
    """A file object and path that must not be consulted by a finalizer."""

    def __init__(self, path=None):
        self.path = path
        self.opened = False

    def _check(self):
        if self.opened:
            raise RuntimeError("used during finalization")

    @property
    def name(self):
        raise RuntimeError("no name")

    def __repr__(self):
        raise RuntimeError("no repr")

    def __fspath__(self):
        self._check()
        return self.path

    async def read(self, size=-1):
        return b""


@pytest.mark.parametrize("mode", ["rb", "rt"])
@pytest.mark.parametrize("kind", ["fileobj", "path"])
async def test_the_finalizer_runs_no_caller_code(path, mode, kind):
    if kind == "fileobj":
        hostile = _Hostile()
        f = await aiogzip.open(None, mode, fileobj=hostile)
        expected = "fileobj=<_Hostile>"
    else:
        hostile = _Hostile(str(path))
        f = await aiogzip.open(hostile, mode)
        expected = f"name={str(path)!r}"
    hostile.opened = True
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        del f
        messages = _collected(caught)
    assert len(messages) == 1
    assert expected in messages[0]


class _NamelessMeta(type):
    @property
    def __name__(cls):
        raise RuntimeError("metadata unavailable")


async def test_a_metaclass_cannot_break_open_or_the_warning(path):
    class Source(metaclass=_NamelessMeta):
        async def read(self, size=-1):
            return b""

    class Handle(aiogzip.AsyncGzipBinaryFile, metaclass=_NamelessMeta):
        pass

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        f = await aiogzip.open(None, "rb", fileobj=Source())
        del f
        f = await Handle(str(path), "rb")
        del f
        gc.collect()
    messages = [str(w.message) for w in caught if "unclosed" in str(w.message)]
    assert "unclosed AsyncGzipBinaryFile fileobj=<Source> mode='rb'" in messages
    assert f"unclosed Handle name={str(path)!r} mode='rb'" in messages


async def test_a_class_name_cannot_break_the_warning(path):
    class Name(str):
        def __str__(self):
            raise RuntimeError("no str")

        def __format__(self, spec):
            raise RuntimeError("no format")

    class Handle(aiogzip.AsyncGzipBinaryFile):
        pass

    Handle.__name__ = Name("AsyncGzipRenamed")
    f = await Handle(path, "rb")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        del f
        messages = _collected(caught)
    assert len(messages) == 1
    assert messages[0].startswith("unclosed AsyncGzipRenamed ")


async def test_a_cancelled_open_is_silent():
    entered = asyncio.Event()

    class Sink:
        async def write(self, data):
            entered.set()
            await asyncio.Future()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        f = aiogzip.open(None, "wb", fileobj=Sink())
        task = asyncio.create_task(f.open())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        del f, task
        await asyncio.sleep(0)  # the loop drops its reference to the task
        assert _collected(caught) == []


async def test_closing_the_text_buffer_is_enough(path):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        f = await aiogzip.open(path, "rt")
        await f.buffer.close()
        del f
        assert _collected(caught) == []


async def test_a_context_exit_that_could_not_close_warns():
    entered = asyncio.Event()

    class Source:
        async def read(self, size=-1):
            entered.set()
            await asyncio.Future()

        async def close(self):
            raise OSError("close failed")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        f = aiogzip.open(None, "rb", fileobj=Source(), closefd=True)
        try:
            async with f:
                reader = asyncio.create_task(f.read())
                await entered.wait()
                raise KeyError("body")
        except KeyError:
            pass
        await asyncio.gather(reader, return_exceptions=True)
        assert not f.closed
        del f, reader
        await asyncio.sleep(0)  # the loop drops its references to the task
        assert len(_collected(caught)) == 1


async def test_a_failed_close_is_not_reported_again():
    class Source:
        async def read(self, size=-1):
            return b""

        async def close(self):
            raise OSError("close failed")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        f = await aiogzip.open(None, "rb", fileobj=Source(), closefd=True)
        with pytest.raises(OSError, match="close failed"):
            await f.close()
        del f
        assert _collected(caught) == []


def test_leak_at_interpreter_exit_is_reported_cleanly(path):
    code = (
        "import asyncio, sys, aiogzip\n"
        "async def main():\n"
        "    global f\n"
        "    f = await aiogzip.open(sys.argv[1])\n"
        "asyncio.run(main())\n"
    )
    result = subprocess.run(
        [sys.executable, "-W", "always::ResourceWarning", "-c", code, str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0
    assert "unclosed AsyncGzipBinaryFile" in result.stderr
    assert "Traceback" not in result.stderr
