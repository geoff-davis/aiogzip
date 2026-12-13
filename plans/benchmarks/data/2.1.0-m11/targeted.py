"""M11 targeted test: is the zlib-ng compressible-peak gap a run-order effect?

Run in a fresh process per measurement. argv: prelude (0 or 1), repeats.
The source under test comes from PYTHONPATH (a clean worktree's src).
The prelude runs gzip's own calls in a thread on an 8 MiB payload, which
exists on every source, to reproduce the heap and thread state that the
one-shot cases leave behind on main in the full streaming category.
"""

import asyncio
import gzip
import json
import sys
import time
import tracemalloc

import aiogzip

SIZE = 8 * 1024 * 1024


async def source(data, chunk_size):
    for offset in range(0, len(data), chunk_size):
        yield data[offset : offset + chunk_size]


async def stream(compressed):
    total = 0
    async for chunk in aiogzip.decompress_chunks(
        source(compressed, 4096), output_chunk_size=64 * 1024
    ):
        total += len(chunk)
    return total


async def full_read(path):
    return len(await aiogzip.read(path))


async def measure(operation):
    tracemalloc.start()
    start = time.perf_counter()
    total = await operation()
    duration = time.perf_counter() - start
    tracemalloc.stop()
    assert total == SIZE
    return duration


async def main():
    prelude, repeats, path = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    payload = b"A" * SIZE
    compressed = gzip.compress(payload, mtime=0)
    if prelude:
        incompressible = __import__("random").Random(0).randbytes(SIZE)
        packed = gzip.compress(incompressible, mtime=0)
        await asyncio.to_thread(gzip.decompress, packed)
        await asyncio.to_thread(gzip.compress, incompressible, compresslevel=6, mtime=0)
    results = {"stream": [], "full_read": []}
    for _ in range(repeats):
        results["stream"].append(await measure(lambda: stream(compressed)))
        results["full_read"].append(await measure(lambda: full_read(path)))
    print(
        json.dumps(
            {
                "file": aiogzip.__file__,
                "engine": aiogzip.engine_info().decompression,
                "prelude": prelude,
                **results,
            }
        )
    )


asyncio.run(main())
