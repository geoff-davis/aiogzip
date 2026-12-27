"""Pinned micro-test for #272 (reads yield) and #204 (finalizer).

Run with PYTHONPATH=<source root>/src. `micro272.py SECONDS` prints one JSON
line with times in ms. `micro272.py --check` runs every case once, checks the
results and reads no clock.
"""

import asyncio
import gzip
import io
import json
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

import aiogzip

CHECK = sys.argv[1] == "--check"
SECONDS = 0 if CHECK else float(sys.argv[1])
NOISE = random.Random(1).randbytes(4 * 1024 * 1024)
TEXT = "".join(f"line {i} {i * 7919 % 100003}\n" for i in range(100_000)).encode()
NOISE_GZ, TEXT_GZ, TINY_GZ = (gzip.compress(d, 6) for d in (NOISE, TEXT, b"tiny\n"))


class Ready:
    def __init__(self, data, seekable=True):
        self.raw, self.ok = io.BytesIO(data), seekable

    async def read(self, size=-1):
        return self.raw.read(size)

    def seekable(self):
        return self.ok

    async def seek(self, offset, whence=0):
        return self.raw.seek(offset, whence)


async def main():
    tmp = Path(tempfile.mkdtemp(prefix="micro272-"))
    paths = {}
    for name, blob in (("noise", NOISE_GZ), ("text", TEXT_GZ), ("tiny", TINY_GZ)):
        paths[name] = tmp / f"{name}.gz"
        paths[name].write_bytes(blob)
    out = tmp / "out.gz"

    async def read_all(**kw):
        async with aiogzip.open(kw.pop("path", None), kw.pop("mode", "rb"), **kw) as f:
            return len(await f.read())

    async def lines(mode, **kw):
        n = 0
        async with aiogzip.open(kw.pop("path", None), mode, **kw) as f:
            async for _ in f:
                n += 1
        return n

    async def sized(**kw):
        n = 0
        async with aiogzip.open(kw.pop("path", None), "rb", **kw) as f:
            while data := await f.read(4096):
                n += len(data)
        return n

    async def replay():
        async with aiogzip.open(None, "rb", fileobj=Ready(NOISE_GZ, False)) as f:
            await f.read()
            await f.seek(0)
            return len(await f.read())

    async def open_close():
        for _ in range(200):
            async with aiogzip.open(None, "rb", fileobj=Ready(TINY_GZ)):
                pass
        return 200

    async def write_small():
        for _ in range(20):
            async with aiogzip.open(out, "wb") as f:
                await f.write(b"tiny\n")
        return 20

    N, L, T = len(NOISE), 100_000, len(TEXT)
    small = dict(chunk_size=16 * 1024)
    cases = {
        "mem-read-noise": (lambda: read_all(fileobj=Ready(NOISE_GZ)), N),
        "mem-read-noise-16k": (lambda: read_all(fileobj=Ready(NOISE_GZ), **small), N),
        "mem-read-text": (lambda: read_all(fileobj=Ready(TEXT_GZ)), T),
        "mem-lines-rb": (lambda: lines("rb", fileobj=Ready(TEXT_GZ)), L),
        "mem-lines-rt": (lambda: lines("rt", fileobj=Ready(TEXT_GZ)), L),
        "mem-sized": (lambda: sized(fileobj=Ready(NOISE_GZ)), N),
        "replay": (replay, N),
        "path-read-noise": (lambda: read_all(path=paths["noise"]), N),
        "path-read-noise-16k": (lambda: read_all(path=paths["noise"], **small), N),
        "path-lines-rt": (lambda: lines("rt", path=paths["text"]), L),
        "open-close-200": (open_close, 200),
        "write-small-20": (write_small, 20),
    }
    result = {}
    for name, (run, expected) in cases.items():
        assert await run() == expected, name
        if CHECK:
            continue
        for _ in range(2):
            await run()
        times, end = [], time.perf_counter() + SECONDS
        while (start := time.perf_counter()) < end or len(times) < 5:
            await run()
            times.append(time.perf_counter() - start)
        times.sort()
        result[name] = {
            "min": times[0] * 1e3,
            "p10": times[len(times) // 10] * 1e3,
            "median": statistics.median(times) * 1e3,
            "n": len(times),
        }
    print(
        json.dumps(
            {
                "file": aiogzip.__file__,
                "engine": str(aiogzip.engine_info()),
                "cases": result,
            }
        )
    )
    for p in (*paths.values(), out):
        p.unlink(missing_ok=True)
    tmp.rmdir()


asyncio.run(main())
