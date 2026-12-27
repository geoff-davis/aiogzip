"""#247: whole-file read of 8 MiB of b"A". Run with PYTHONPATH=<root>/src.
micro247.py VARIANT [--check]; --check reads no clock."""

import asyncio
import gzip
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

import aiogzip

variant = sys.argv[1]
if variant in ("batch", "both"):
    from aiogzip import codec

    assert codec._INFLATE_OUTPUT_BATCH == 256 * 1024
    codec._INFLATE_OUTPUT_BATCH = 512 * 1024
if variant in ("noyield", "both"):
    from aiogzip import _codec_async as ca

    assert ca._INLINE_OUTPUT_BYTES_CHECKPOINT == 1024 * 1024
    ca._INLINE_OUTPUT_BYTES_CHECKPOINT = 1 << 60
payload = b"A" * (8 * 1024 * 1024)


async def main():
    with tempfile.TemporaryDirectory(prefix="micro247-") as d:
        p = Path(d) / "a.gz"
        p.write_bytes(gzip.compress(payload, compresslevel=6, mtime=0))

        async def once():
            async with aiogzip.AsyncGzipBinaryFile(p, "rb", chunk_size=512 * 1024) as f:
                return await f.read()

        result = await once()
        assert result == payload
        if "--check" in sys.argv:
            print(variant, "ok", aiogzip.__file__)
            return
        for _ in range(20):
            result = await once()
        t = []
        for _ in range(300):
            s = time.perf_counter()
            result = await once()
            t.append(time.perf_counter() - s)
        print(
            json.dumps(
                {
                    "variant": variant,
                    "file": aiogzip.__file__,
                    "min": min(t) * 1e3,
                    "median": statistics.median(t) * 1e3,
                }
            )
        )


asyncio.run(main())
