"""Tests for AsyncGzipBinaryFile.iter_batches() and iter_chunks().

Both are thin loops over the public ``readlines(hint)`` and ``read(size)``.
These tests pin that equivalence, eager argument validation, and that
``tell()`` is exact at every batch and chunk boundary.
"""

import asyncio
import gzip
import io

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import aiogzip
from aiogzip import AsyncGzipBinaryFile

LINES = [b"alpha\n", b"\n", b"beta\r\n", b"gamma\r", b"x" * 5000 + b"\n", b"tail"]
PAYLOAD = b"".join(LINES)


@pytest.fixture
def lines_gz(tmp_path):
    # Two members, split inside a line, so batches and chunks cross members.
    path = tmp_path / "lines.gz"
    split = len(PAYLOAD) // 2
    path.write_bytes(gzip.compress(PAYLOAD[:split]) + gzip.compress(PAYLOAD[split:]))
    return path


def oracle_lines(data: bytes) -> list[bytes]:
    return io.BytesIO(data).readlines()


class TestIterBatches:
    @pytest.mark.parametrize("chunk_size", [1, 7, 64, 1 << 20])
    @pytest.mark.parametrize("hint", [1, 10, 4096, 1 << 20])
    async def test_flattened_batches_match_readlines(self, lines_gz, chunk_size, hint):
        async with AsyncGzipBinaryFile(lines_gz, "rb", chunk_size=chunk_size) as f:
            got = [line async for batch in f.iter_batches(hint) for line in batch]
        assert got == oracle_lines(PAYLOAD)

    async def test_batches_are_nonempty_and_bounded_by_hint(self, tmp_path):
        expected = [b"item %d\n" % i for i in range(5000)]
        longest = max(map(len, expected))
        path = tmp_path / "bounds.gz"
        path.write_bytes(gzip.compress(b"".join(expected)))

        actual = []
        async with AsyncGzipBinaryFile(path, "rb") as f:
            async for batch in f.iter_batches(512):
                assert isinstance(batch, list)
                assert batch
                size = sum(map(len, batch))
                assert size >= 512 or batch[-1] == expected[-1]
                assert size < 512 + longest
                actual.extend(batch)
        assert actual == expected

    async def test_default_hint_matches_the_text_handle(self, lines_gz):
        assert AsyncGzipBinaryFile.DEFAULT_BATCH_HINT == 1024 * 1024
        assert (
            AsyncGzipBinaryFile.DEFAULT_BATCH_HINT
            == aiogzip.AsyncGzipTextFile.DEFAULT_BATCH_HINT
        )
        async with AsyncGzipBinaryFile(lines_gz, "rb") as f:
            batches = [batch async for batch in f.iter_batches()]
        assert batches == [oracle_lines(PAYLOAD)]

    async def test_tell_is_exact_at_every_batch_boundary(self, lines_gz):
        async with AsyncGzipBinaryFile(lines_gz, "rb", chunk_size=7) as f:
            consumed = 0
            async for batch in f.iter_batches(8):
                consumed += sum(map(len, batch))
                assert await f.tell() == consumed
        assert consumed == len(PAYLOAD)

    async def test_seek_back_to_a_batch_boundary_replays_it(self, lines_gz):
        async with AsyncGzipBinaryFile(lines_gz, "rb", chunk_size=7) as f:
            it = f.iter_batches(8)
            await it.__anext__()
            offset = await f.tell()
            second = await it.__anext__()
            await f.seek(offset)
            assert await it.__anext__() == second

    @pytest.mark.parametrize(
        ("bad_hint", "expected_error"),
        [
            (0, ValueError),
            (-1, ValueError),
            (True, TypeError),
            (False, TypeError),
            (1.5, TypeError),
            ("1024", TypeError),
            (None, TypeError),
        ],
    )
    async def test_hint_validated_at_the_call(self, lines_gz, bad_hint, expected_error):
        async with AsyncGzipBinaryFile(lines_gz, "rb") as f:
            with pytest.raises(expected_error, match="positive integer"):
                f.iter_batches(bad_hint)

    async def test_closed_file_raises_on_first_step(self, lines_gz):
        f = AsyncGzipBinaryFile(lines_gz, "rb")
        await f.open()
        await f.close()
        with pytest.raises(ValueError, match="closed"):
            await f.iter_batches(1024).__anext__()

    async def test_write_mode_raises_on_first_step(self, tmp_path):
        async with AsyncGzipBinaryFile(tmp_path / "w.gz", "wb") as f:
            with pytest.raises(OSError, match="not open for reading"):
                await f.iter_batches(1024).__anext__()


class TestIterChunks:
    @pytest.mark.parametrize("chunk_size", [1, 7, 64, 1 << 20])
    @pytest.mark.parametrize("size", [1, 333, 4096, 1 << 20])
    async def test_chunks_match_a_read_loop(self, lines_gz, chunk_size, size):
        async with AsyncGzipBinaryFile(lines_gz, "rb", chunk_size=chunk_size) as f:
            chunks = [chunk async for chunk in f.iter_chunks(size)]
        assert b"".join(chunks) == PAYLOAD
        assert all(chunks)
        assert all(len(chunk) == size for chunk in chunks[:-1])
        assert 0 < len(chunks[-1]) <= size

    async def test_tell_is_exact_at_every_chunk_boundary(self, lines_gz):
        async with AsyncGzipBinaryFile(lines_gz, "rb", chunk_size=7) as f:
            consumed = 0
            async for chunk in f.iter_chunks(100):
                consumed += len(chunk)
                assert await f.tell() == consumed
        assert consumed == len(PAYLOAD)

    async def test_empty_file_yields_nothing(self, tmp_path):
        path = tmp_path / "empty.gz"
        path.write_bytes(gzip.compress(b""))
        async with AsyncGzipBinaryFile(path, "rb") as f:
            assert [chunk async for chunk in f.iter_chunks(10)] == []
            assert [batch async for batch in f.iter_batches(10)] == []

    async def test_abandoned_iterator_leaves_the_handle_usable(self, lines_gz):
        async with AsyncGzipBinaryFile(lines_gz, "rb") as f:
            it = f.iter_chunks(10)
            first = await it.__anext__()
            await it.aclose()
            assert await f.tell() == 10
            assert first + await f.read() == PAYLOAD

    @pytest.mark.parametrize("kind", ["batches", "chunks"])
    async def test_bare_break_leaves_the_handle_at_the_reported_offset(
        self, lines_gz, kind
    ):
        async with AsyncGzipBinaryFile(lines_gz, "rb", chunk_size=7) as f:
            it = f.iter_batches(8) if kind == "batches" else f.iter_chunks(8)
            seen = b""
            async for item in it:
                seen += b"".join(item) if kind == "batches" else item
                break
            # The iterator is still alive and unclosed here.
            offset = await f.tell()
            assert offset == len(seen)
            assert seen + await f.read() == PAYLOAD
            # The suspended iterator resumes from the handle's position.
            assert [x async for x in it] == []

    @pytest.mark.parametrize("kind", ["batches", "chunks"])
    async def test_overlapping_read_is_rejected(self, lines_gz, kind):
        started = asyncio.Event()
        release = asyncio.Event()

        class SlowSource:
            def __init__(self, data):
                self._data = io.BytesIO(data)

            async def read(self, size=-1):
                started.set()
                await release.wait()
                return self._data.read(size)

        source = SlowSource(lines_gz.read_bytes())
        async with AsyncGzipBinaryFile(None, "rb", fileobj=source) as f:
            it = f.iter_batches(8) if kind == "batches" else f.iter_chunks(8)
            first = asyncio.ensure_future(it.__anext__())
            try:
                await asyncio.wait_for(started.wait(), timeout=10)
                # A regressed guard would block here on the source, not hang.
                with pytest.raises(aiogzip.ConcurrentOperationError):
                    await asyncio.wait_for(f.read(1), timeout=10)
            finally:
                release.set()
                result = await asyncio.wait_for(first, timeout=10)
                await it.aclose()
            assert result

    async def test_reads_an_iterable_reader(self):
        async def source():
            blob = gzip.compress(PAYLOAD)
            for start in range(0, len(blob), 5):
                yield blob[start : start + 5]

        reader = aiogzip.IterableReader(source())
        async with aiogzip.open(None, "rb", fileobj=reader, closefd=True) as f:
            chunks = [chunk async for chunk in f.iter_chunks(1000)]
        assert b"".join(chunks) == PAYLOAD

    @pytest.mark.parametrize(
        ("bad_size", "expected_error"),
        [
            (0, ValueError),
            (-1, ValueError),
            (True, TypeError),
            (1.5, TypeError),
            (None, TypeError),
        ],
    )
    async def test_size_validated_at_the_call(self, lines_gz, bad_size, expected_error):
        async with AsyncGzipBinaryFile(lines_gz, "rb") as f:
            with pytest.raises(expected_error, match="positive integer"):
                f.iter_chunks(bad_size)

    async def test_closed_file_raises_on_first_step(self, lines_gz):
        f = AsyncGzipBinaryFile(lines_gz, "rb")
        await f.open()
        await f.close()
        with pytest.raises(ValueError, match="closed"):
            await f.iter_chunks(10).__anext__()


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    data=st.binary(max_size=400).map(lambda b: b.replace(b"\x00", b"\n")),
    chunk_size=st.sampled_from([1, 3, 7, 64]),
    hint=st.integers(min_value=1, max_value=64),
    size=st.integers(min_value=1, max_value=64),
)
def test_hypothesis_parity(tmp_path_factory, data, chunk_size, hint, size):
    path = tmp_path_factory.mktemp("hyp") / "doc.gz"
    path.write_bytes(gzip.compress(data))

    async def run():
        async with AsyncGzipBinaryFile(path, "rb", chunk_size=chunk_size) as f:
            lines = [line async for batch in f.iter_batches(hint) for line in batch]
        async with AsyncGzipBinaryFile(path, "rb", chunk_size=chunk_size) as f:
            chunks = [chunk async for chunk in f.iter_chunks(size)]
        return lines, chunks

    lines, chunks = asyncio.run(run())
    assert lines == oracle_lines(data)
    assert b"".join(chunks) == data
    assert all(len(chunk) == size for chunk in chunks[:-1])
