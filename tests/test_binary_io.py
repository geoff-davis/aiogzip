# pyrefly: ignore
# pyrefly: disable=all
import gzip
import io
import os
import tarfile
import time

import pytest
from conftest import parse_gzip_header_bytes

from aiogzip import AsyncGzipBinaryFile, AsyncGzipTextFile


class TestAsyncGzipBinaryFile:
    """Test the AsyncGzipBinaryFile class."""

    async def test_binary_write_read_roundtrip(self, temp_file, sample_data):
        """Test basic write/read roundtrip in binary mode."""
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            read_data = await f.read()
            assert read_data == sample_data

    async def test_binary_partial_read(self, temp_file, sample_data):
        """Test partial reading in binary mode."""
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            partial_data = await f.read(10)
            assert partial_data == sample_data[:10]

            remaining_data = await f.read()
            assert remaining_data == sample_data[10:]

    @pytest.mark.parametrize(
        ("chunk_size", "expected_output_size"),
        [
            (17, AsyncGzipBinaryFile.DEFAULT_CHUNK_SIZE),
            (512 * 1024, 512 * 1024),
        ],
    )
    async def test_codec_output_granularity_keeps_tuned_floor(
        self, temp_file, chunk_size, expected_output_size
    ):
        async with AsyncGzipBinaryFile(temp_file, "wb") as stream:
            await stream.write(b"payload")

        async with AsyncGzipBinaryFile(
            temp_file, "rb", chunk_size=chunk_size
        ) as stream:
            assert stream._decoder is not None
            assert stream._decoder._output_chunk_size == expected_output_size
            assert await stream.read() == b"payload"

    async def test_binary_read_negative_size_returns_all(self, temp_file, sample_data):
        """Negative size arguments should read the entire remaining stream."""
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            data = await f.read(-5)
            assert data == sample_data

    async def test_binary_large_data(self, temp_file, large_data):
        """Test with large data in binary mode."""
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(large_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            read_data = await f.read()
            assert read_data == large_data

    async def test_binary_type_error(self, temp_file):
        """Test type error when writing string to binary file."""
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            with pytest.raises(
                TypeError, match="write\\(\\) argument must be a bytes-like object"
            ):
                await f.write("string data")  # pyrefly: ignore

    async def test_binary_mode_xb(self, temp_file, sample_data):
        """Exclusive create mode should work for binary files."""
        exclusive_path = temp_file + ".xb"
        if os.path.exists(exclusive_path):
            os.unlink(exclusive_path)

        async with AsyncGzipBinaryFile(exclusive_path, "xb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(exclusive_path, "rb") as f:
            assert await f.read() == sample_data

        os.unlink(exclusive_path)

    async def test_binary_mode_rb_plus_allows_read_only(self, temp_file, sample_data):
        """rb+ should open successfully but still disallow writes, matching gzip."""
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb+") as f:
            assert await f.read() == sample_data
            with pytest.raises(IOError, match="File not open for writing"):
                await f.write(sample_data)

    async def test_binary_bytes_path(self, temp_file, sample_data):
        """Ensure binary mode accepts bytes paths."""
        path_bytes = os.fsencode(temp_file)

        async with AsyncGzipBinaryFile(path_bytes, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(path_bytes, "rb") as f:
            assert await f.read() == sample_data

    async def test_binary_accepts_bytearray_and_memoryview(self, temp_file):
        """Binary writes should support general buffer-protocol inputs."""
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(bytearray(b"abc"))
            await f.write(memoryview(b"def"))

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            assert await f.read() == b"abcdef"

    async def test_binary_accepts_simple_bytes_subclass(self, temp_file):
        """The established file boundary treats a bytes subclass as bytes."""

        class Payload(bytes):
            pass

        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            assert await f.write(Payload(b"subclass payload")) == 16

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            assert await f.read() == b"subclass payload"

    async def test_binary_accepts_hostile_bytes_subclass(self, temp_file):
        """Subclass hooks cannot alter or observe the immutable codec snapshot."""

        class Hostile(bytes):
            def __bytes__(self):
                raise AssertionError("__bytes__ must not run")

            def __len__(self):
                raise AssertionError("__len__ must not run")

            def __getitem__(self, key):
                raise AssertionError("__getitem__ must not run")

            def __iter__(self):
                raise AssertionError("__iter__ must not run")

        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            assert await f.write(Hostile(b"raw subclass bytes")) == 18

        with gzip.open(temp_file, "rb") as f:
            assert f.read() == b"raw subclass bytes"

    async def test_mutable_write_input_is_snapshotted_before_offload(
        self, temp_file, monkeypatch
    ):
        """Caller mutation cannot race executor-backed compression."""
        import asyncio

        from aiogzip import _codec_async

        started = asyncio.Event()
        release = asyncio.Event()
        original = _codec_async._run_in_thread

        async def delayed(method, data):
            started.set()
            await release.wait()
            return await original(method, data)

        monkeypatch.setattr(_codec_async, "_run_in_thread", delayed)
        source = bytearray(os.urandom(512 * 1024))
        expected = bytes(source)

        f = AsyncGzipBinaryFile(temp_file, "wb")
        await f.open()
        task = asyncio.create_task(f.write(source))
        await started.wait()
        source[:] = b"x" * len(source)
        release.set()
        assert await task == len(expected)
        await f.close()

        with gzip.open(temp_file, "rb") as raw:
            assert raw.read() == expected

    async def test_write_does_not_repeat_codec_snapshot(self, temp_file, monkeypatch):
        from aiogzip import codec

        def unexpected_snapshot(data):
            raise AssertionError("writer already owns an exact bytes snapshot")

        monkeypatch.setattr(codec, "_snapshot_bytes_input", unexpected_snapshot)
        async with AsyncGzipBinaryFile(temp_file, "wb", mtime=0) as stream:
            assert await stream.write(b"payload") == 7

        with gzip.open(temp_file, "rb") as raw:
            assert raw.read() == b"payload"

    async def test_binary_accepts_noncontiguous_and_multibyte_buffers(self, temp_file):
        """write() must coerce buffer-protocol inputs that are not already a
        flat, single-byte, contiguous view.

        Exercises the _coerce_byteslike branches for:
        - a memoryview with itemsize != 1 (cast to bytes),
        - a non-contiguous memoryview (copied via tobytes()),
        - a generic buffer object that is not a memoryview (array).
        """
        from array import array

        int_view = memoryview(array("i", [1, 2, 3]))  # itemsize 4 memoryview
        noncontiguous = memoryview(bytearray(b"abcdef"))[::2]  # -> b"ace"
        int_array = array("i", [4, 5, 6])  # generic buffer, itemsize 4
        byte_array = array("b", [104, 105])  # generic itemsize-1 buffer -> b"hi"

        assert not noncontiguous.contiguous  # guard the branch we mean to hit

        expected = (
            array("i", [1, 2, 3]).tobytes()
            + b"ace"
            + array("i", [4, 5, 6]).tobytes()
            + b"hi"
        )

        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            assert await f.write(int_view) == len(array("i", [1, 2, 3]).tobytes())
            assert await f.write(noncontiguous) == 3
            assert await f.write(int_array) == len(array("i", [4, 5, 6]).tobytes())
            assert await f.write(byte_array) == 2

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            assert await f.read() == expected

    async def test_binary_interoperability_with_gzip(self, temp_file, sample_data):
        """Test interoperability with gzip.open for binary data."""
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        with gzip.open(temp_file, "rb") as f:
            read_data = f.read()
            assert read_data == sample_data

        with gzip.open(temp_file, "wb") as f:
            f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            read_data = await f.read()
            assert read_data == sample_data

    async def test_binary_custom_header_metadata(self, tmp_path):
        """Binary writer should honor provided mtime and original filename."""
        target = tmp_path / "custom_meta.gz"
        async with AsyncGzipBinaryFile(
            target, "wb", mtime=0, original_filename="report.csv"
        ) as f:
            await f.write(b"payload")

        header = parse_gzip_header_bytes(target)
        assert header["mtime"] == 0
        assert header["filename"] == b"report.csv"
        assert header["flags"] & 0x08

        with gzip.open(target, "rb") as fh:
            assert fh.read() == b"payload"

    async def test_binary_header_defaults_to_basename(self, tmp_path):
        """When no original filename provided, derive from the gzip path."""
        target = tmp_path / "dataset.gz"
        async with AsyncGzipBinaryFile(target, "wb") as f:
            await f.write(b"x")

        header = parse_gzip_header_bytes(target)
        assert header["filename"] == b"dataset"
        assert abs(header["mtime"] - int(time.time())) < 10

    @pytest.mark.parametrize(
        ("target_name", "original_filename", "expected_filename"),
        [
            ("archive.gz.gz", None, b"archive.gz"),
            ("archive.gz", "report.gz.gz", b"report.gz"),
        ],
    )
    async def test_binary_header_strips_only_one_gzip_suffix(
        self, tmp_path, target_name, original_filename, expected_filename
    ):
        """The codec should normalize path-derived and explicit names once."""
        target = tmp_path / target_name
        async with AsyncGzipBinaryFile(
            target, "wb", original_filename=original_filename
        ) as f:
            await f.write(b"x")

        header = parse_gzip_header_bytes(target)
        assert header["filename"] == expected_filename

    async def test_text_custom_header_metadata(self, tmp_path):
        """Text writer should forward metadata options to the binary layer."""
        target = tmp_path / "text_meta.gz"
        async with AsyncGzipTextFile(
            target, "wt", mtime=12345, original_filename=b"notes.txt"
        ) as f:
            await f.write("hello")

        header = parse_gzip_header_bytes(target)
        assert header["mtime"] == 12345
        assert header["filename"] == b"notes.txt"

        with gzip.open(target, "rt") as fh:
            assert fh.read() == "hello"

    async def test_binary_seek_tell_peek(self, temp_file, sample_data):
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            first = await f.read(5)
            assert first == sample_data[:5]
            assert await f.tell() == 5

            peeked = await f.peek(4)
            assert peeked.startswith(sample_data[5:9])

            await f.seek(2)
            assert await f.tell() == 2
            chunk = await f.read(4)
            assert chunk == sample_data[2:6]

            await f.seek(1, os.SEEK_CUR)
            assert await f.tell() == 7

    async def test_binary_seek_from_end_clamps_to_stream_bounds(self, temp_file):
        payload = b"abcdef"
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(payload)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            assert await f.seek(0, os.SEEK_END) == len(payload)
            assert await f.read() == b""

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            assert await f.seek(-1, os.SEEK_END) == len(payload) - 1
            assert await f.read() == payload[-1:]

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            assert await f.seek(-100, os.SEEK_END) == 0
            assert await f.read() == payload

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            assert await f.seek(100, os.SEEK_END) == len(payload)
            assert await f.read() == b""

    async def test_binary_readinto(self, temp_file, sample_data):
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            buf = bytearray(10)
            read = await f.readinto(buf)
            assert read == 10
            assert bytes(buf) == sample_data[:10]

    async def test_binary_peek_zero_returns_data_without_advancing(self, temp_file):
        """peek(0) should still return available bytes like gzip.GzipFile.peek()."""
        payload = b"abcdef"
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(payload)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            before = await f.tell()
            peeked = await f.peek(0)
            after = await f.tell()

            assert peeked != b""
            assert before == after
            assert await f.read() == payload

    async def test_binary_peek_on_closed_file_raises(self, temp_file):
        """peek() on a closed file raises the same ValueError as read()."""
        payload = b"abcdef"
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(payload)

        f = AsyncGzipBinaryFile(temp_file, "rb")
        await f.open()
        await f.close()
        with pytest.raises(ValueError, match="closed"):
            await f.peek(1)

    async def test_binary_peek_from_start_returns_data(self, temp_file):
        """peek() from a fresh reader should not return empty for valid gzip data."""
        payload = b"abcdefghijklmnopqrstuvwxyz"
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(payload)

        async with AsyncGzipBinaryFile(temp_file, "rb", chunk_size=9) as f:
            assert await f.tell() == 0
            peeked = await f.peek(5)
            assert peeked != b""
            assert await f.tell() == 0
            assert await f.read(len(payload)) == payload

    async def test_binary_fileno_and_raw(self, temp_file, sample_data):
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            fd = f.fileno()
            assert isinstance(fd, int)
            assert f.raw() is not None

    async def test_binary_fileno_missing(self, temp_file, sample_data):
        class NoFileno:
            async def write(self, data):
                return len(data)

            async def read(self, size=-1):
                return b""

        f = AsyncGzipBinaryFile(temp_file, "rb")
        f._file = NoFileno()
        with pytest.raises(io.UnsupportedOperation, match="fileno\\(\\)"):
            f.fileno()
        f._file = None  # never opened, so there is nothing to close

    async def test_binary_read1_and_readinto1(self, temp_file, sample_data):
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(sample_data)

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            data = await f.read1(10)
            assert len(data) == 10
            buf = bytearray(5)
            read = await f.readinto1(buf)
            assert read == 5

    async def test_binary_read1_negative_size_leaves_remaining_data(self, temp_file):
        payload = os.urandom(200000)
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(payload)

        async with AsyncGzipBinaryFile(temp_file, "rb", chunk_size=128) as f:
            first = await f.read1(-1)
            rest = await f.read()

        assert first != b""
        assert rest != b""
        assert first + rest == payload

    async def test_binary_read1_zero_length_does_not_touch_underlying_reader(self):
        payload = gzip.compress(b"abcdef")

        class CountingAsyncReader:
            def __init__(self, data):
                self._buffer = io.BytesIO(data)
                self.read_calls = 0

            async def read(self, size=-1):
                self.read_calls += 1
                return self._buffer.read(size)

            async def close(self):
                pass

        reader = CountingAsyncReader(payload)
        async with AsyncGzipBinaryFile(None, "rb", fileobj=reader, closefd=False) as f:
            assert await f.read1(0) == b""
            assert reader.read_calls == 0

            buf = bytearray(0)
            assert await f.readinto1(buf) == 0
            assert reader.read_calls == 0

    def test_binary_seekable_and_writable_flags(self, temp_file):
        f = AsyncGzipBinaryFile(temp_file, "wb")
        assert f.seekable()
        assert f.writable()
        assert not f.readable()

    def test_text_seekable_and_writable_flags(self, temp_file):
        reader = AsyncGzipTextFile(temp_file, "rt")
        assert reader.seekable()
        assert reader.readable()
        assert not reader.writable()

        writer = AsyncGzipTextFile(temp_file, "wt")
        assert writer.seekable()
        assert writer.writable()
        assert not writer.readable()

    async def test_binary_seek_write_extends_with_zeros(self, temp_file):
        async with AsyncGzipBinaryFile(temp_file, "wb") as f:
            await f.write(b"hi")
            await f.seek(5)
            await f.write(b"X")

        async with AsyncGzipBinaryFile(temp_file, "rb") as f:
            data = await f.read()
            assert data == b"hi" + b"\x00" * 3 + b"X"

    async def test_tarfile_like_iteration(self, tmp_path):
        """Simulate tarfile's seek/tell pattern over a gzip tarball."""
        tar_path = tmp_path / "archive.tar.gz"
        file1 = tmp_path / "inner1.txt"
        file2 = tmp_path / "inner2.txt"
        contents = {
            "inner1.txt": "alpha\nbeta",
            "inner2.txt": "gamma",
        }
        # write_bytes (not write_text) so "\n" is never translated to
        # os.linesep on Windows; the on-disk bytes and info.size then match
        # the literal contents on every platform.
        file1.write_bytes(contents["inner1.txt"].encode("utf-8"))
        file2.write_bytes(contents["inner2.txt"].encode("utf-8"))
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(file1, arcname="inner1.txt")
            tar.add(file2, arcname="inner2.txt")

        seen = []
        async with AsyncGzipBinaryFile(tar_path, "rb") as f:
            while True:
                header = await f.read(512)
                if not header or header == b"\x00" * 512:
                    break
                info = tarfile.TarInfo.frombuf(
                    header, encoding="utf-8", errors="surrogateescape"
                )
                seen.append(info.name)
                file_start = await f.tell()
                data = await f.read(info.size)
                if info.name in contents:
                    assert data.decode("utf-8") == contents[info.name]
                await f.seek(file_start)
                if data:
                    assert await f.read(1) == data[:1]
                await f.seek(file_start + info.size)
                pad = (-info.size) % 512
                if pad:
                    await f.seek(await f.tell() + pad)

        actual = [name for name in seen if name in contents]
        assert sorted(actual) == sorted(contents.keys())
