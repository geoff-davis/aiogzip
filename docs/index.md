# aiogzip ⚡️

**An asynchronous library for reading and writing gzip-compressed files.**

[![PyPI version](https://img.shields.io/pypi/v/aiogzip.svg)](https://pypi.org/project/aiogzip/)
[![Python versions](https://img.shields.io/badge/python-3.11%E2%80%933.15-blue)](https://pypi.org/project/aiogzip/)
[![Downloads](https://img.shields.io/pepy/dt/aiogzip)](https://pepy.tech/projects/aiogzip)
[![Tests](https://github.com/geoff-davis/aiogzip/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/geoff-davis/aiogzip/actions/workflows/ci.yml?query=branch%3Amain)
[![Coverage](https://raw.githubusercontent.com/geoff-davis/aiogzip/python-coverage-comment-action-data/badge.svg)](https://github.com/geoff-davis/aiogzip/tree/python-coverage-comment-action-data)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

`aiogzip` provides a fast, simple, and asyncio-native interface for handling `.gz` files, making it a useful complement to Python's built-in `gzip` module for asynchronous applications.

It is designed for high-performance I/O operations, especially for text-based data pipelines, and integrates seamlessly with other `async` libraries like `aiocsv`.

## Features

- **Truly Asynchronous**: Built with `asyncio` and `aiofiles` for non-blocking file I/O.
- **Async-Native Text Processing**: Bounded line batching and optional zlib-ng
  acceleration provide competitive text and JSONL throughput without blocking
  the event loop. Direct single-file line iteration can be slower than
  synchronous `gzip`; see the [Performance Guide](performance.md).
- **Familiar API**: `aiogzip.open()` takes the paths, modes and keyword arguments of `gzip.open()`, and the file methods keep their `gzip` names. I/O methods are coroutines, so they are awaited; see the [migration guide](migration.md).
- **Separate Binary and Text Modes**: `AsyncGzipBinaryFile` and `AsyncGzipTextFile` provide clear, type-safe handling of data.
- **Excellent Compression Quality**: Achieves compression ratios nearly identical to the standard `gzip` module.
- **`aiocsv` Integration**: Read and write compressed CSV files effortlessly.
- **Optional Faster Codec**: Install `aiogzip[fast]` to use [`zlib-ng`](https://pypi.org/project/zlib-ng/) for faster decompression automatically (byte-identical output) and, with `fast_compress=True`, for compression. See the [Performance Guide](performance.md).

---

## Quick Links

- [Installation & Usage](examples.md)
- [Focused Recipes](recipes.md)
- [Async-iterable Streaming](streaming.md)
- [Performance Benchmarks](performance.md)
- [API Reference](api.md)
- [Stability Policy](stability.md)
- [Contributing](contributing.md)

---

## Quickstart

Using `aiogzip` is as simple as using the standard `gzip` module, but with `async`/`await`.

### Writing to a Compressed File

```python
import asyncio

import aiogzip

async def main():
    # Write binary data
    async with aiogzip.open("file.gz", "wb") as f:
        await f.write(b"Hello, async world!")

    # Write text data
    async with aiogzip.open("file.txt.gz", "wt") as f:
        await f.write("This is a text file.")

asyncio.run(main())
```

### Reading from a Compressed File

```python
import asyncio

import aiogzip

async def main():
    # Read the entire file
    async with aiogzip.open("file.gz", "rb") as f:
        content = await f.read()
        print(content)

    # Iterate over lines in a text file
    async with aiogzip.open("file.txt.gz", "rt") as f:
        async for line in f:
            print(line.strip())

asyncio.run(main())
```

### Manual lifecycle (`open()` / `close()`)

`async with` is the recommended way to use a file, but when a `with` block is
impractical you can manage the lifecycle imperatively with `open()` and
`close()`. Always pair them with `try`/`finally` so the file is closed even if
an error occurs:

```python
f = await aiogzip.open("file.txt.gz", "rt")
try:
    async for line in f:
        print(line.strip())
finally:
    await f.close()
```

Awaiting the handle (new in 2.2) is the same as calling `await f.open()`, which
works in every version. An open handle can also be entered with `async with
f:`, which closes it at the end of the block. `contextlib.aclosing(f)` works
too, because `aclose()` is an alias of `close()`. A handle that is opened and never
closed emits a [`ResourceWarning`](errors.md#unclosed-handles).

`open()` returns the file object. Calling it on an already-open file raises
`ValueError`, and a closed instance cannot be reopened (it raises `ValueError`,
matching standard `io` objects) — create a new instance instead. Operations
before `open()` raise `ValueError` ("File not opened. Call await open() or
use async with.").

## Compatibility

`aiogzip` reads and writes the same `.gz` format as the standard `gzip` module, and its file objects offer the familiar file operations of `gzip.GzipFile` under the same names. It is an asynchronous API, not a drop-in replacement: methods that perform I/O are coroutines and must be awaited, a `fileobj` must be an async file object, and some methods differ in detail (for example, `peek()` may return fewer bytes than `gzip` does, and `flush()` takes no `zlib_mode`). The [migration guide](migration.md) shows what changes when moving from `gzip.open()`. What is matched includes:

- ✅ `seek()` and `tell()` methods for stream navigation (with the same performance characteristics as `gzip.GzipFile`)
- ✅ `peek()` and `readinto()` for advanced reading patterns
- ✅ Reading and writing gzip headers and metadata (e.g., `mtime`, `original_filename`)
- ✅ Text and binary mode operations with proper encoding/decoding
- ✅ `tarfile`-style sequential reads of `.tar.gz` data (fixed-size header and member blocks). `tarfile.open(fileobj=...)` itself needs a synchronous file object, so it cannot take an aiogzip handle
- ✅ Seamless integration with `aiocsv` for CSV processing

> **Default compression level.** `aiogzip` defaults to `compresslevel=6` (the
> zlib default — a better speed/ratio tradeoff). Before Python 3.15,
> `gzip.open()` defaults to `9`, so the two produce different `.gz` sizes by
> default; Python 3.15 lowers the stdlib default to `6` as well. For byte-size
> parity with stdlib's level 9, pass `compresslevel=9`:
>
> ```python
> async with aiogzip.open("file.gz", "wb", compresslevel=9) as f:
>     await f.write(b"...")
> ```

For `AsyncGzipTextFile`, `tell()` returns a plain non-negative byte offset when the stream is at a clean boundary, and an opaque cookie value (a negative integer encoding the decoder state) when it is mid-character, mid-line, or mid-`\r\n`. Use a cookie only with `seek(cookie)` on the **same open handle**.

> **Warning — text cookies are not portable across handles.** This differs from `io.TextIOWrapper` and `gzip.open("rt")`, whose `tell()` cookies encode only decoder state and stay valid after re-opening the same file. An `aiogzip` text cookie embeds a random per-instance nonce, so a cookie minted by one handle is rejected with `OSError` by any other handle (and after the file is re-opened). This is deliberate: a stale cookie fails fast instead of silently restoring the wrong decoder state against an unrelated stream. To checkpoint progress for a later run or a different process, persist a *plain* offset (see [Resumable text processing](#resumable-text-processing)), never a cookie.

Backward seeks restart decompression from the beginning of the gzip stream. For non-seekable `fileobj` inputs, `aiogzip` keeps a bounded compressed-input replay cache so rewind can work without loading unbounded data; tune it with `max_rewind_cache_size` or set it to `None` for the previous unbounded behavior.

**Concurrency:** An open `aiogzip` file is owned by one `asyncio` task at a time. A read, seek, write, flush or close that overlaps a call already in flight on the same handle raises `ConcurrentOperationError` and leaves the active call intact; it is not a lock. Give each task its own file object, or hold your own lock across each complete logical operation (see [Same-handle concurrency](errors.md#same-handle-concurrency)).

**In-memory data and other sources:** for a payload already held as `bytes`,
[`aiogzip.compress()` and `aiogzip.decompress()`](api.md#in-memory-compression-and-decompression)
are the asynchronous counterparts of `gzip.compress()` and `gzip.decompress()`.
For asynchronous byte sources, use [`compress_chunks()` and
`decompress_chunks()`](streaming.md), or wrap the source in
[`IterableReader`](api.md#reading-from-an-async-iterable) to read lines and
text from it through `open()`.

## Resumable text processing

To stop processing and resume later — especially in a **different process** — you cannot persist a `tell()` cookie, because it is bound to the handle that produced it (see the warning above). Instead, checkpoint a *plain* offset: a non-negative count of decompressed bytes that any handle can `seek()` to.

A plain offset is only meaningful where the text stream is "plain" — no buffered text and a clean decoder, i.e. the offset does not fall in the middle of a multibyte character. Line boundaries delimited by `\n` are always such positions: `\n` (`0x0A`) can never be part of a UTF-8 (or any ASCII-compatible) multibyte sequence.

The supported pattern is to drive the **binary layer** (`f.buffer`, or `AsyncGzipBinaryFile` directly), which splits lines without the text layer's read-ahead, so `await f.tell()` after each line is an exact decompressed byte offset. Decode each line yourself with the file's encoding, and persist that offset as your checkpoint:

```python
import asyncio
import gzip
from aiogzip import AsyncGzipBinaryFile, AsyncGzipTextFile

async def main():
    path = "events.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for i in range(1000):
            fh.write(f'{{"id": {i}}}\n')

    # Pass 1: process lines via the binary layer, checkpointing a plain
    # offset after each line, then "crash" partway through.
    saved_offset = 0
    async with AsyncGzipBinaryFile(path, "rb") as f:
        async for raw_line in f:                  # tell() counts only consumed bytes
            line = raw_line.decode("utf-8")
            ...                                   # do your work with `line`
            saved_offset = await f.tell()         # plain decompressed byte offset
            if line.startswith('{"id": 499}'):
                break                             # simulate interruption

    # Pass 2: a brand-new handle (e.g. a fresh process) resumes by opening
    # the file in text mode and seeking to the saved plain offset.
    async with AsyncGzipTextFile(path, "rt", encoding="utf-8") as f:
        await f.seek(saved_offset)                # non-negative plain offset, not a cookie
        async for line in f:
            ...                                   # continues at id 500

asyncio.run(main())
```

On the binary layer, `iter_batches()` keeps the same guarantee: `await f.tell()`
between batches is the plain offset of the next line, so you can checkpoint
once per batch instead of once per line. `iter_chunks(size)` also reports exact
byte offsets, but a chunk can end inside a line or a multibyte character, so
resume from a line boundary rather than a chunk boundary. See
[binary iteration](api.md#binary-iteration).

`seek()` to a forward plain offset is **O(n)**: gzip cannot index into a compressed stream, so `aiogzip` restarts decompression from the beginning and replays `offset` bytes. If the replay cost matters, checkpoint at a coarse granularity (e.g. every N lines) rather than after every line.
