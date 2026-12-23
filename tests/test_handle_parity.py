"""``await aiogzip.open()``, ``aclose()``, ``mode`` and entering an open handle."""

import asyncio
import contextlib
import gzip
import inspect
import sys
from pathlib import Path

import pytest

import aiogzip

sys.path.insert(0, str(Path(__file__).parent / "stateful"))
from model import CLOSED, OPEN  # noqa: E402
from observer import assert_lifecycle  # noqa: E402

PAYLOAD = b"a\nb\n"
MODES = ["rb", "rt"]


@pytest.fixture
def path(tmp_path):
    path = tmp_path / "in.gz"
    path.write_bytes(gzip.compress(PAYLOAD))
    return path


def _expected(mode):
    return PAYLOAD if mode == "rb" else PAYLOAD.decode()


@pytest.mark.parametrize("mode", MODES)
class TestAwait:
    async def test_await_opens_and_returns_the_handle(self, path, mode):
        handle = aiogzip.open(path, mode)
        assert await handle is handle
        assert await handle.read() == _expected(mode)
        await handle.close()

    async def test_async_with_await(self, path, mode):
        async with await aiogzip.open(path, mode) as f:
            assert await f.read() == _expected(mode)
        assert f.closed

    async def test_awaiting_an_open_or_closed_handle_raises(self, path, mode):
        f = await aiogzip.open(path, mode)
        with pytest.raises(ValueError, match="already open"):
            await f
        assert await f.read() == _expected(mode)
        await f.close()
        with pytest.raises(ValueError, match="Cannot reopen"):
            await f

    async def test_failed_await_can_be_retried(self, tmp_path, mode):
        path = tmp_path / "late.gz"
        f = aiogzip.open(path, mode)
        with pytest.raises(FileNotFoundError):
            await f
        path.write_bytes(gzip.compress(PAYLOAD))
        async with await f:
            assert await f.read() == _expected(mode)

    async def test_works_with_wait_for_and_gather(self, path, mode):
        first = await asyncio.wait_for(aiogzip.open(path, mode), 5)
        second, third = await asyncio.gather(
            aiogzip.open(path, mode), aiogzip.open(path, mode)
        )
        for f in (first, second, third):
            assert await f.read() == _expected(mode)
            await f.close()


@pytest.mark.parametrize("mode", MODES)
class TestEnterOpenHandle:
    async def test_enter_open_handle_returns_it(self, path, mode):
        f = aiogzip.open(path, mode)
        await f.open()
        assert await f.readline() == _expected(mode)[:2]
        assert await f.__aenter__() is f
        assert_lifecycle(f, OPEN, "enter")
        # The position is kept: entering does not reopen.
        assert await f.read() == _expected(mode)[2:]
        await f.close()
        assert_lifecycle(f, OPEN, "close")

    async def test_enter_closed_handle_raises(self, path, mode):
        f = await aiogzip.open(path, mode)
        await f.close()
        with pytest.raises(ValueError, match="Cannot reopen"):
            await f.__aenter__()
        assert_lifecycle(f, CLOSED, "open")

    async def test_nested_entry_closes_once_at_the_inner_exit(self, path, mode):
        async with aiogzip.open(path, mode) as f:
            async with f:
                pass
            assert f.closed
        assert f.closed

    async def test_enter_while_opening_is_refused(self, path, mode):
        f = aiogzip.open(path, mode)
        opener = asyncio.ensure_future(f)
        await asyncio.sleep(0)
        assert not opener.done()  # parked in the native open
        with pytest.raises(aiogzip.ConcurrentOperationError):
            await f.__aenter__()
        assert await opener is f
        await f.close()


async def test_body_error_closes_an_already_open_writer(tmp_path):
    path = tmp_path / "out.gz"
    f = await aiogzip.open(path, "wb")
    with pytest.raises(RuntimeError, match="body"):
        async with f:
            await f.write(b"partial")
            raise RuntimeError("body")
    assert f.closed


class TestAclose:
    @pytest.mark.parametrize("mode", MODES)
    async def test_aclosing(self, path, mode):
        async with contextlib.aclosing(await aiogzip.open(path, mode)) as f:
            assert await f.read() == _expected(mode)
        assert f.closed
        await f.aclose()  # closing again has no effect, like close()

    @pytest.mark.parametrize(("mode", "data"), [("wb", b"x"), ("wt", "x")])
    async def test_aclose_finishes_the_member(self, tmp_path, mode, data):
        path = tmp_path / "out.gz"
        f = await aiogzip.open(path, mode)
        await f.write(data)
        await f.aclose()
        assert gzip.decompress(path.read_bytes()) == b"x"

    async def test_handle_as_a_decompression_source_stays_open(self, tmp_path):
        path = tmp_path / "twice.gz"
        path.write_bytes(gzip.compress(gzip.compress(PAYLOAD)))
        async with aiogzip.open(path, "rb") as f:
            chunks = [chunk async for chunk in aiogzip.decompress_chunks(f)]
            assert b"".join(chunks) == PAYLOAD
            assert not f.closed

    async def test_handle_as_a_chunk_source_stays_open(self, path):
        """These close a source generator, but a handle belongs to the caller."""
        async with aiogzip.open(path, "rb") as f:
            chunks = [chunk async for chunk in aiogzip.compress_chunks(f)]
            assert gzip.decompress(b"".join(chunks)) == PAYLOAD
            assert not f.closed

            await f.seek(0)
            started = aiogzip.IterableReader(f)
            assert await started.read() == PAYLOAD
            await started.close()
            await aiogzip.IterableReader(f).close()
            assert not f.closed


class _Forwarding:
    """An iterator that forwards every other attribute to a handle."""

    def __init__(self, handle):
        self._handle = handle

    def __getattr__(self, name):
        return getattr(self._handle, name)

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await anext(self._handle)


class _OwnCleanup(aiogzip.AsyncGzipBinaryFile):
    cleaned = 0

    async def aclose(self):
        self.cleaned += 1
        await super().aclose()


async def _consume(consumer, source):
    if consumer == "IterableReader":
        reader = aiogzip.IterableReader(source)
        await reader.read()
        await reader.close()
    else:
        async for _ in getattr(aiogzip, consumer)(source):
            pass


@pytest.mark.parametrize(
    "consumer", ["compress_chunks", "decompress_chunks", "IterableReader"]
)
class TestSourceOwnership:
    @pytest.fixture
    def nested(self, tmp_path):
        path = tmp_path / "nested.gz"
        path.write_bytes(gzip.compress(gzip.compress(PAYLOAD)))
        return path

    async def test_wrapper_forwarding_to_a_handle_leaves_it_open(
        self, nested, consumer
    ):
        async with aiogzip.open(nested, "rb") as f:
            await _consume(consumer, _Forwarding(f))
            assert not f.closed

    async def test_subclass_cleanup_is_still_called(self, nested, consumer):
        f = await _OwnCleanup(nested, "rb")
        await _consume(consumer, f)
        assert f.cleaned == 1
        assert f.closed


class TestMode:
    @pytest.mark.parametrize(
        ("given", "expected"),
        [
            ("r", "rb"),
            ("br", "rb"),
            ("w", "wb"),
            ("ab", "ab"),
            ("xb", "xb"),
            ("r+b", "rb+"),
            ("+wb", "wb+"),
            ("tr", "rt"),
            ("wt", "wt"),
            ("r+t", "rt+"),
        ],
    )
    def test_mode_is_normalized(self, tmp_path, given, expected):
        f = aiogzip.open(tmp_path / "x.gz", given)
        assert f.mode == expected
        assert f"mode={expected!r}" in repr(f)

    def test_text_class_defaults_the_t(self, tmp_path):
        assert aiogzip.AsyncGzipTextFile(tmp_path / "x.gz", "r").mode == "rt"

    async def test_mode_survives_close_and_is_read_only(self, path):
        async with aiogzip.open(path) as f:
            assert f.mode == "rb"
        assert f.mode == "rb"
        with pytest.raises(AttributeError):
            f.mode = "wb"


def test_handles_are_awaitable(tmp_path):
    assert inspect.isawaitable(aiogzip.open(tmp_path / "x.gz", "rb"))
    assert inspect.isawaitable(aiogzip.open(tmp_path / "x.gz", "rt"))
