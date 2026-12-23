"""File reads yield when neither the source nor the cache suspends (#272).

A ``fileobj`` whose ``read()`` never suspends, and a replay from the rewind
cache, used to run a whole call without a turn for another task, and the call
could not be cancelled or timed out until it finished.
"""

import asyncio
import gzip
import io
import random

import pytest

import aiogzip

LINES = [f"line {i} {i * 7919 % 100003}\n" for i in range(300_000)]
TEXT = "".join(LINES).encode()
NOISE = random.Random(272).randbytes(8 * 1024 * 1024)
TEXT_GZ = gzip.compress(TEXT, 1)
NOISE_GZ = gzip.compress(NOISE, 1)
CHUNK = 64 * 1024


class Ready:
    """An in-memory source whose ``read()`` never suspends."""

    def __init__(self, data, seekable=True):
        self._raw = io.BytesIO(data)
        self._seekable = seekable
        self.reads = 0

    async def read(self, size=-1):
        self.reads += 1
        return self._raw.read(size)

    def seekable(self):
        return self._seekable

    async def seek(self, offset, whence=0):
        return self._raw.seek(offset, whence)

    async def tell(self):
        return self._raw.tell()


async def _items(data):
    for start in range(0, len(data), CHUNK):
        yield data[start : start + CHUNK]


async def _iterate(f):
    return [line async for line in f]


async def _small_reads(f):
    while await f.read(1000):
        pass


CALLS = {
    "read": ("rb", NOISE_GZ, lambda f: f.read()),
    "sized-read": ("rb", NOISE_GZ, lambda f: f.read(7_000_000)),
    "small-reads": ("rb", NOISE_GZ, _small_reads),
    "seek": ("rb", NOISE_GZ, lambda f: f.seek(7_000_000)),
    "seek-end": ("rb", NOISE_GZ, lambda f: f.seek(0, 2)),
    "readlines": ("rb", TEXT_GZ, lambda f: f.readlines()),
    "iteration": ("rb", TEXT_GZ, _iterate),
    "text-read": ("rt", TEXT_GZ, lambda f: f.read()),
    "text-readlines": ("rt", TEXT_GZ, lambda f: f.readlines()),
    "text-iteration": ("rt", TEXT_GZ, _iterate),
    "text-seek-end": ("rt", TEXT_GZ, lambda f: f.seek(0, 2)),
}


async def _turns_during(call):
    turns = 0

    async def sibling():
        nonlocal turns
        while True:
            await asyncio.sleep(0)
            turns += 1

    task = asyncio.create_task(sibling())
    await asyncio.sleep(0)
    start = turns
    try:
        await call
        return turns - start
    finally:
        task.cancel()


@pytest.mark.parametrize("name", CALLS)
async def test_sibling_progress(name):
    mode, data, call = CALLS[name]
    async with aiogzip.open(None, mode, fileobj=Ready(data), chunk_size=CHUNK) as f:
        assert await _turns_during(call(f)) >= 3


# A cancelled call of these publishes nothing, so the position must not move.
TRANSACTIONAL = {"read", "sized-read", "readlines", "text-read", "text-readlines"}


@pytest.mark.parametrize("start", [0, 100_000])
@pytest.mark.parametrize("name", CALLS)
async def test_timeout_is_delivered_and_loses_nothing(name, start):
    mode, data, call = CALLS[name]
    source = Ready(data)
    async with aiogzip.open(None, mode, fileobj=source, chunk_size=CHUNK) as f:
        await f.read(start)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0):
                await call(f)
        assert source.reads < len(data) // CHUNK  # stopped early
        # The reader is still usable from wherever the call left it.
        position = await f.tell()
        rest = await f.read()
        await f.seek(0)
        whole = await f.read()
    expected = NOISE if data is NOISE_GZ else TEXT
    assert whole == (expected if mode == "rb" else expected.decode())
    if name in TRANSACTIONAL:
        assert rest == whole[start:]
    elif mode == "rb":
        assert position >= start
        assert rest == expected[position:]
    else:
        assert rest and whole.endswith(rest)


@pytest.mark.parametrize("cookie", [False, True])
async def test_a_cancelled_absolute_text_seek_needs_a_rewind(cookie):
    """It has moved the binary cursor, so BC11 applies as for any source."""
    source = Ready(TEXT_GZ)
    async with aiogzip.open(None, "rt", fileobj=source, chunk_size=CHUNK) as f:
        target = 5_000_000
        if cookie:
            await f.read(target)
            target = await f.tell()
            await f.seek(0)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0):
                await f.seek(target)
        with pytest.raises(OSError, match="broken"):
            await f.read(1)
        await f.seek(0)
        assert await f.read() == TEXT.decode()
        # Not cancelled, the same seek lets others run and lands exactly.
        await f.seek(0)
        assert await _turns_during(f.seek(target)) >= 3
        assert await f.read() == TEXT.decode()[5_000_000:]


async def test_compressed_input_counts_after_a_larger_decoded_total():
    """Zero padding is input without output, after 8 MiB of output."""
    source = Ready(gzip.compress(bytes(8 * 1024 * 1024)) + bytes(6 * 1024 * 1024))
    async with aiogzip.open(None, "rb", fileobj=source, chunk_size=CHUNK) as f:
        assert len(await f.read(8 * 1024 * 1024)) == 8 * 1024 * 1024
        assert await _turns_during(f.read()) >= 4


@pytest.mark.parametrize("seekable", [True, False])
async def test_the_count_survives_a_rewind(seekable):
    source = Ready(gzip.compress(bytes(512 * 1024)), seekable=seekable)

    async def loop(f):
        for _ in range(12):
            await f.read()
            await f.seek(0)

    async with aiogzip.open(None, "rb", fileobj=source) as f:
        assert await _turns_during(loop(f)) >= 3


async def test_many_tiny_chunks_yield_by_count():
    source = Ready(NOISE_GZ)
    async with aiogzip.open(None, "rb", fileobj=source, chunk_size=1) as f:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0):
                await f.read(100_000)
        assert source.reads == 256
        assert await f.tell() == 0
        assert await f.read(1000) == NOISE[:1000]


@pytest.mark.parametrize("call", ["read", "text-read"])
async def test_a_cancelled_read_all_keeps_its_place(call):
    mode, data, run = CALLS[call]
    expected = NOISE if data is NOISE_GZ else TEXT.decode()
    async with aiogzip.open(None, mode, fileobj=Ready(data), chunk_size=CHUNK) as f:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0):
                await run(f)
        assert await f.read() == expected


@pytest.mark.parametrize("mode", ["rb", "rt"])
async def test_rewind_cache_replay(mode):
    data = NOISE_GZ if mode == "rb" else TEXT_GZ
    expected = NOISE if mode == "rb" else TEXT.decode()
    source = Ready(data, seekable=False)
    async with aiogzip.open(None, mode, fileobj=source, chunk_size=CHUNK) as f:
        assert await f.read() == expected
        await f.seek(0)
        reads = source.reads
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0):
                await f.read()
        await f.seek(0)
        assert await _turns_during(f.read()) >= 3
        assert source.reads - reads <= 2  # served from the cache
        await f.seek(0)
        assert await f.read() == expected


async def test_iterable_reader_over_a_ready_source():
    reader = aiogzip.IterableReader(_items(NOISE_GZ))
    async with aiogzip.open(None, "rb", fileobj=reader, closefd=True) as f:
        assert await _turns_during(f.read()) >= 3


async def test_context_exit_can_abort_a_read_at_the_checkpoint():
    source = Ready(NOISE_GZ)
    f = aiogzip.open(None, "rb", fileobj=source, chunk_size=CHUNK)
    with pytest.raises(KeyError):
        async with f:
            reader = asyncio.create_task(f.read())
            await asyncio.sleep(0)
            assert not reader.done()
            raise KeyError("body")
    reads = source.reads
    with pytest.raises(OSError, match="aborted"):
        await reader
    assert source.reads == reads
    assert f.closed


async def test_path_reads_add_no_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "noise.gz"
    path.write_bytes(NOISE_GZ)
    calls = 0

    async def checkpoint():
        nonlocal calls
        calls += 1

    monkeypatch.setattr("aiogzip._binary._cooperative_checkpoint", checkpoint)
    async with aiogzip.open(path, "rb", chunk_size=CHUNK) as f:
        assert await f.read() == NOISE
    assert calls == 0
