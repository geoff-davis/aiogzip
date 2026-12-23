"""A handle opened and dropped without ``close()`` warns, and only warns."""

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
