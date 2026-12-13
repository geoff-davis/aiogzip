"""Benchmarks for async-iterable gzip compression and decompression."""

import asyncio
import gzip
import time
import tracemalloc

from bench_common import BenchmarkBase

import aiogzip
from aiogzip import _engine


class StreamingBenchmarks(BenchmarkBase):
    """Compare iterable chunk sizes, file APIs, responsiveness, and memory."""

    def setup(self):
        super().setup()
        size = max(self.data_size_bytes, 1)
        self.payload = self.data_gen.generate_binary(self.data_size_mb)
        self.compressed = gzip.compress(self.payload, mtime=0)
        self.path = self.temp_mgr.get_path("streaming.gz")
        self.path.write_bytes(self.compressed)
        self.compressible_size = size
        self.compressible_payload = b"A" * size
        self.compressible = gzip.compress(self.compressible_payload, mtime=0)
        self.compressible_path = self.temp_mgr.get_path("compressible.gz")
        self.compressible_path.write_bytes(self.compressible)
        self.output_path = self.temp_mgr.get_path("streaming-output.gz")

    async def _source(self, data, chunk_size):
        for offset in range(0, len(data), chunk_size):
            yield data[offset : offset + chunk_size]

    async def _consume_stream(self, data, input_size, output_size):
        total = 0
        async for chunk in aiogzip.decompress_chunks(
            self._source(data, input_size), output_chunk_size=output_size
        ):
            total += len(chunk)
        return total

    async def _measure_stream(self, input_size, output_size):
        stop = asyncio.Event()
        ticks = 0

        async def ticker():
            nonlocal ticks
            while not stop.is_set():
                ticks += 1
                await asyncio.sleep(0)

        ticker_task = asyncio.create_task(ticker())
        start = time.perf_counter()
        total = await self._consume_stream(self.compressed, input_size, output_size)
        duration = time.perf_counter() - start
        stop.set()
        await ticker_task
        assert total == len(self.payload)
        self.add_result(
            f"decompress_chunks ({input_size // 1024}K in, {output_size // 1024}K out)",
            "streaming",
            duration,
            event_loop_ticks=ticks,
            engine=aiogzip.engine_info().decompression,
        )

    async def _measure_file_reader(self):
        start = time.perf_counter()
        total = 0
        async with aiogzip.open(self.path, "rb") as stream:
            while chunk := await stream.read(64 * 1024):
                total += len(chunk)
        duration = time.perf_counter() - start
        assert total == len(self.payload)
        self.add_result(
            "file reader (64K output)",
            "streaming",
            duration,
            engine=aiogzip.engine_info().decompression,
        )

    async def _consume_compression(self, data, input_size, output_size, *, fast=False):
        total = 0
        async for chunk in aiogzip.compress_chunks(
            self._source(data, input_size),
            mtime=0,
            fast_compress=fast,
            output_chunk_size=output_size,
        ):
            total += len(chunk)
        return total

    async def _measure_compression(self, input_size, output_size, *, fast=False):
        stop = asyncio.Event()
        ticks = 0

        async def ticker():
            nonlocal ticks
            while not stop.is_set():
                ticks += 1
                await asyncio.sleep(0)

        ticker_task = asyncio.create_task(ticker())
        start = time.perf_counter()
        total = await self._consume_compression(
            self.payload, input_size, output_size, fast=fast
        )
        duration = time.perf_counter() - start
        stop.set()
        await ticker_task
        assert total > 0
        engine = "zlib-ng" if fast and _have_fast_compression() else "stdlib-zlib"
        label = " fast" if fast else ""
        self.add_result(
            f"compress_chunks{label} ({input_size // 1024}K in, "
            f"{output_size // 1024}K out)",
            "streaming",
            duration,
            compressed_bytes=total,
            event_loop_ticks=ticks,
            engine=engine,
        )

    async def _measure_file_writer(self):
        start = time.perf_counter()
        async with aiogzip.open(self.output_path, "wb", mtime=0) as stream:
            async for chunk in self._source(self.payload, 64 * 1024):
                await stream.write(chunk)
        duration = time.perf_counter() - start
        self.add_result(
            "file writer (64K input)",
            "streaming",
            duration,
            compressed_bytes=self.output_path.stat().st_size,
            engine=aiogzip.engine_info().compression,
        )

    def _measure_direct_codecs(self):
        """Record informational direct-codec and equivalent stdlib timings."""
        if not hasattr(aiogzip, "GzipEncoder") or not hasattr(aiogzip, "GzipDecoder"):
            for name in (
                "stdlib gzip.compress reference",
                "sans-I/O codec encode (informational)",
                "stdlib gzip.decompress reference",
                "sans-I/O codec decode (informational)",
            ):
                self.add_result(
                    name,
                    "streaming",
                    0.0,
                    status="skipped",
                    reason="target predates the public sans-I/O codec",
                    informational=True,
                )
            return
        output_chunk_size = 256 * 1024

        start = time.perf_counter()
        stdlib_encoded = gzip.compress(self.payload, compresslevel=6, mtime=0)
        stdlib_encode_duration = time.perf_counter() - start
        self.add_result(
            "stdlib gzip.compress reference",
            "streaming",
            stdlib_encode_duration,
            input_bytes=len(self.payload),
            compressed_bytes=len(stdlib_encoded),
            informational=True,
        )

        encoder = aiogzip.GzipEncoder(
            compresslevel=6,
            mtime=0,
            output_chunk_size=output_chunk_size,
        )
        encoded = bytearray()
        encode_chunk_sizes = []
        start = time.perf_counter()
        for chunk in encoder.start():
            encoded.extend(chunk)
            encode_chunk_sizes.append(len(chunk))
        for chunk in encoder.feed(self.payload):
            encoded.extend(chunk)
            encode_chunk_sizes.append(len(chunk))
        for chunk in encoder.finish():
            encoded.extend(chunk)
            encode_chunk_sizes.append(len(chunk))
        codec_encode_duration = time.perf_counter() - start
        assert gzip.decompress(encoded) == self.payload
        assert max(encode_chunk_sizes, default=0) <= output_chunk_size
        self.add_result(
            "sans-I/O codec encode (informational)",
            "streaming",
            codec_encode_duration,
            input_bytes=len(self.payload),
            compressed_bytes=len(encoded),
            output_chunks=len(encode_chunk_sizes),
            stdlib_reference_seconds=stdlib_encode_duration,
            informational=True,
            engine=aiogzip.engine_info().compression,
        )

        start = time.perf_counter()
        stdlib_decoded = gzip.decompress(self.compressed)
        stdlib_decode_duration = time.perf_counter() - start
        assert stdlib_decoded == self.payload
        self.add_result(
            "stdlib gzip.decompress reference",
            "streaming",
            stdlib_decode_duration,
            input_bytes=len(self.compressed),
            output_bytes=len(stdlib_decoded),
            informational=True,
        )

        decoder = aiogzip.GzipDecoder(output_chunk_size=output_chunk_size)
        decoded = bytearray()
        decode_chunk_sizes = []
        start = time.perf_counter()
        for chunk in decoder.feed(self.compressed):
            decoded.extend(chunk)
            decode_chunk_sizes.append(len(chunk))
        for chunk in decoder.finish():
            decoded.extend(chunk)
            decode_chunk_sizes.append(len(chunk))
        codec_decode_duration = time.perf_counter() - start
        assert decoded == self.payload
        assert max(decode_chunk_sizes, default=0) <= output_chunk_size
        self.add_result(
            "sans-I/O codec decode (informational)",
            "streaming",
            codec_decode_duration,
            input_bytes=len(self.compressed),
            output_bytes=len(decoded),
            output_chunks=len(decode_chunk_sizes),
            stdlib_reference_seconds=stdlib_decode_duration,
            informational=True,
            engine=aiogzip.engine_info().decompression,
        )

    async def _measure_memory(self, name, operation):
        tracemalloc.start()
        start = time.perf_counter()
        total = await operation()
        duration = time.perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert total == self.compressible_size
        self.add_result(
            name,
            "streaming",
            duration,
            peak_python_mb=peak / (1024 * 1024),
            engine=aiogzip.engine_info().decompression,
        )

    async def _stream_compressible(self):
        return await self._consume_stream(self.compressible, 4096, 64 * 1024)

    async def _read_compressible(self):
        return len(await aiogzip.read(self.compressible_path))

    async def _compress_compressible(self):
        return await self._consume_compression(
            self.compressible_payload, 64 * 1024, 64 * 1024
        )

    async def _measure_compression_memory(self):
        tracemalloc.start()
        start = time.perf_counter()
        total = await self._compress_compressible()
        duration = time.perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert total > 0
        self.add_result(
            "compress_chunks compressible peak",
            "streaming",
            duration,
            peak_python_mb=peak / (1024 * 1024),
            compressed_bytes=total,
            engine=aiogzip.engine_info().compression,
        )

    async def _timed_with_ticks(self, operation):
        """Time ``operation()`` while counting event-loop turns beside it."""
        stop = asyncio.Event()
        ticks = 0

        async def ticker():
            nonlocal ticks
            while not stop.is_set():
                ticks += 1
                await asyncio.sleep(0)

        ticker_task = asyncio.create_task(ticker())
        start = time.perf_counter()
        try:
            result = await operation()
        finally:
            duration = time.perf_counter() - start
            stop.set()
            await ticker_task
        return result, duration, ticks

    def _skip(self, names, reason):
        for name in names:
            self.add_result(name, "streaming", 0.0, status="skipped", reason=reason)

    async def _measure_one_shot(self):
        """Compare the 2.1 one-shot helpers with gzip's calls in a thread."""
        names = (
            "decompress() one-shot",
            "to_thread(gzip.decompress) reference",
            "compress() one-shot",
            "to_thread(gzip.compress) reference",
        )
        if not hasattr(aiogzip, "decompress") or not hasattr(aiogzip, "compress"):
            self._skip(names, "target predates the one-shot helpers")
            return
        engine = aiogzip.engine_info().decompression
        cases = (
            (names[0], lambda: aiogzip.decompress(self.compressed), engine),
            (
                names[1],
                lambda: asyncio.to_thread(gzip.decompress, self.compressed),
                "stdlib-zlib",
            ),
        )
        for name, operation, engine_name in cases:
            output, duration, ticks = await self._timed_with_ticks(operation)
            assert output == self.payload
            self.add_result(
                name,
                "streaming",
                duration,
                output_bytes=len(output),
                event_loop_ticks=ticks,
                engine=engine_name,
            )

        cases = (
            (
                names[2],
                lambda: aiogzip.compress(self.payload, compresslevel=6, mtime=0),
            ),
            (
                names[3],
                lambda: asyncio.to_thread(
                    gzip.compress, self.payload, compresslevel=6, mtime=0
                ),
            ),
        )
        for name, operation in cases:
            output, duration, ticks = await self._timed_with_ticks(operation)
            assert gzip.decompress(output) == self.payload
            self.add_result(
                name,
                "streaming",
                duration,
                compressed_bytes=len(output),
                event_loop_ticks=ticks,
                engine="stdlib-zlib",
            )

    async def _read_iterable(self, input_size, output_size):
        reader = aiogzip.IterableReader(self._source(self.compressed, input_size))
        total = 0
        async with aiogzip.open(None, "rb", fileobj=reader, closefd=True) as stream:
            while chunk := await stream.read(output_size):
                total += len(chunk)
        return total

    async def _measure_iterable_reader(self, input_size, output_size):
        """Read an async iterable through ``IterableReader``.

        ``decompress_chunks`` with the same sizes is the comparison: both
        decode the same source, one as a file handle and one as a stream.
        """
        name = (
            f"IterableReader read ({input_size // 1024}K in, "
            f"{output_size // 1024}K out)"
        )
        if not hasattr(aiogzip, "IterableReader"):
            self._skip((name,), "target predates IterableReader")
            return
        total, duration, ticks = await self._timed_with_ticks(
            lambda: self._read_iterable(input_size, output_size)
        )
        assert total == len(self.payload)
        self.add_result(
            name,
            "streaming",
            duration,
            event_loop_ticks=ticks,
            engine=aiogzip.engine_info().decompression,
        )

    async def run_all(self):
        """Benchmark both iterable codecs and their file-API baselines.

        The 2.1 cases run last. They are skipped on older targets, so placing
        them earlier would leave the cases after them starting from a
        different heap and thread state on each target: the M11 run measured
        that as a false 13-18% gap in the compressible-peak cases on zlib-ng.
        """
        self._measure_direct_codecs()
        await self._measure_stream(64 * 1024, 64 * 1024)
        await self._measure_stream(512 * 1024, 256 * 1024)
        await self._measure_file_reader()
        await self._measure_memory(
            "decompress_chunks compressible peak", self._stream_compressible
        )
        await self._measure_memory(
            "full read compressible peak", self._read_compressible
        )
        await self._measure_compression(64 * 1024, 64 * 1024)
        await self._measure_compression(512 * 1024, 256 * 1024)
        if _have_fast_compression():
            await self._measure_compression(512 * 1024, 256 * 1024, fast=True)
        await self._measure_file_writer()
        await self._measure_compression_memory()
        await self._measure_iterable_reader(64 * 1024, 64 * 1024)
        await self._measure_iterable_reader(512 * 1024, 256 * 1024)
        await self._measure_one_shot()


def _have_fast_compression():
    """Return whether the optional compression engine is active."""
    return _engine.have_fast_engine()
