# Performance Guide

`aiogzip` is designed to keep gzip file processing from blocking an asyncio
application while providing competitive codec throughput. It is not uniformly
faster than synchronous `gzip`: the result depends on the codec, access pattern,
line size, storage latency, and how much concurrency the application can use.

## Benchmark Summary

The table below is from aiogzip 2.0.2, measured on 2026-11-16 on Linux x86-64
with Python 3.14.2. Full environment metadata, the raw captures and the same
measurements for 2.0.0a1 and 1.11.0 are in the
[2.0.2 benchmark record](https://github.com/geoff-davis/aiogzip/blob/main/plans/benchmarks/v2.0.2-table-refresh.md).
Each figure is a best-observed comparison, not a typical one: a capture runs
each workload five times and reports the run whose aiogzip time was the
median, and the table compares the lowest aiogzip time with the lowest `gzip`
time across three interleaved captures. Direct I/O uses 8 MiB
of uncompressed input; the concurrency case uses ten 1 MiB files plus
simulated latency. Read comparisons use the exact same deterministic gzip
bytes, and write comparisons use `compresslevel=6` for both libraries. These
numbers illustrate tradeoffs rather than promising performance on different
hardware or data.

| Workload | aiogzip (stdlib) vs `gzip` | aiogzip (zlib-ng) vs `gzip` |
| --- | ---: | ---: |
| Bulk text write, level 6 | parity (~1.01x slower) | parity (~1.01x slower) |
| Bulk LF-only text read | ~1.11x slower | ~2.0x faster |
| Tuned JSONL line iteration | ~1.62x slower | ~1.44x slower |
| Tuned JSONL read and parse | ~1.11x slower | ~1.14x slower |
| JSONL batched `readlines()` and parse | parity (~1.02x faster) | ~1.07x faster |
| Highly compressible bulk `read(-1)` | ~1.05x faster | ~12.2x faster |
| Ten files with simulated 10 ms latency | ~7.1x faster | ~6.8x faster |

The previous table, from 2.0.0a1 on Python 3.12, is in the
[2.0.0a1 candidate record](https://github.com/geoff-davis/aiogzip/blob/main/plans/benchmarks/v2.0.0a1-candidate.md).
Much of the difference between its ratios and these does not come from the
library: the 2.0.0a1 source measured again in this environment gives ratios
close to the ones above. The interpreter, the zlib-ng package, the machine
state and the way runs are combined all differ from that record, and their
effects were not separated. Measured side by side here, 2.0.2 is faster
than 2.0.0a1 on bulk text reads and within about 2% of it on the other table
workloads, with one exception: the highly compressible `read(-1)` on zlib-ng
takes about 10% longer (0.1 ms on an 8 MiB read), which a pinned micro-test
confirmed.

### 2.0.0a2 decoder evidence

The final release-reference measurements were captured on the Framework
Desktop from the clean candidate and both locked historical revisions. Full
environment metadata, samples, dispersion, hashes, and delta dispositions are
in the
[2.0.0a2 candidate record](https://github.com/geoff-davis/aiogzip/blob/main/plans/benchmarks/v2.0.0a2-candidate.md).

| Engine | 8 MiB stream, 64/64 KiB | 8 MiB stream, 512/256 KiB | 32 MiB one item | 64 MiB one item |
| --- | ---: | ---: | ---: | ---: |
| stdlib | 2.255 ms | 1.857 ms | 20.498 ms | 40.792 ms |
| zlib-ng | 1.241 ms | 0.837 ms | 16.219 ms | 32.274 ms |

In the isolated release matrix, the 512/256 KiB case was 21.5% below the
same-machine `v1.11.0` stdlib median and 23.2% below its zlib-ng median.
One-feed decode scales linearly from 8 through 64 MiB. For the one-item
32 MiB scheduler case, maximum observed ticker gaps were 0.850 ms with stdlib
and 0.696 ms with zlib-ng. These values support the bounded-window and
scheduler choices; they are not portable speed claims.

The decoder now consumes immutable queued spans through 256 KiB compressed
windows and inflates into separate internal output blocks that adapt between
64 KiB and 256 KiB. Public `output_chunk_size` controls emitted slices and the
bounded batch chosen within that range, so a one-byte public bound does not
trigger one inflate call per byte. A complete archive supplied in one source
item no longer incurs repeated whole-suffix copying. Transport-sized source
items remain sensible because they bound snapshot lifetime, executor work, and
per-source backpressure.

The diagnostic 10-byte write case remains materially slower than `v1.11.0`,
although immediate nine-repeat comparisons stay within the release plan's
+10% anti-regression guard against `2.0.0a1`. The remaining cost is one
deterministic codec operation per accepted write. Buffering across writes is
deferred because it would change when compression and sink errors surface.

See the committed
[buffer tuning](https://github.com/geoff-davis/aiogzip/blob/main/plans/benchmarks/v2.0.0a2-wp3-buffer-tuning.md),
[scheduler](https://github.com/geoff-davis/aiogzip/blob/main/plans/benchmarks/v2.0.0a2-wp5-scheduler.md),
and
[compression analysis](https://github.com/geoff-davis/aiogzip/blob/main/plans/benchmarks/v2.0.0a2-compression-analysis.md)
records for commands, samples, dispersion, and fixture hashes.

Run the suite from a clean committed checkout on the target workload before
making a capacity or latency decision:

```bash
uv run python benchmarks/run_benchmarks.py \
  --category io,scenarios,concurrency --size 8 --repeat 5 \
  --engine stdlib --source-root .
```

Repeat with `--engine zlib-ng` to measure the optional zlib-ng engine.
See the repository's
[benchmark methodology](https://github.com/geoff-davis/aiogzip/tree/main/benchmarks)
for before/after comparison commands.

### Text operations

For a single warm local file, synchronous `gzip` has less per-operation
overhead. In particular, every `async for` line crosses an async-iterator
boundary, so direct line iteration can be slower even though aiogzip bulk-splits
decoded chunks internally.

That batched line path remains valuable: it made aiogzip 1.7 roughly 1.3x
faster than aiogzip 1.6's previous per-line scanning implementation. It should
not be interpreted as a 1.3x advantage over stdlib `gzip`.

For batch-oriented reads, `readlines(hint)` avoids awaiting that per-line path.
In the current 100,000-line stdlib-engine microbenchmark, `readlines()` took
about 5.2 ms versus 16.5 ms for a `readline()` loop in their fastest runs,
roughly 3.1x faster. Batched line
splitting also uses C-level `str.splitlines()` when a cheap probe confirms the
region contains only standard newlines. On the representative 8 MiB JSONL
fixture, parsing 1 MiB groups was about 13% faster than direct `async for`
and finished at parity with synchronous `gzip` or slightly ahead of it. This
optimization does not change direct
async-iteration performance.

Default universal-newline reads also have a common LF-only fast path. It scans
once for CR and returns the decoded text unchanged when none is present,
instead of counting CRLF, LF, and CR separately. On the 8 MiB fixture this made
the zlib-ng bulk text read about 2.0x faster than `gzip`; stdlib-zlib aiogzip
narrowed to about 1.1x slower. Mixed CR, LF, and CRLF input retains the full
tracking and translation path.

For writing many small records, prefer `writelines()` over an explicit loop of
`await f.write(line)`. It combines inputs into bounded `chunk_size` batches,
reducing Python coroutine and compressor-call overhead without loading the full
iterable into memory. For records produced asynchronously, collect a bounded
application batch before each `write()`; about 64 KiB was the best of the
measured 64 KiB and 256 KiB batches, but tune the bound for the workload. These
batching approaches combine failure boundaries: use individual awaited writes
when each record must report its own sink failure.

### Binary operations

Bulk binary I/O with stdlib zlib is close to `gzip`; many tiny awaited calls are
slower. Whole-file reads of highly compressible input are where the optional
zlib-ng engine can produce a substantial throughput gain.

The async write path adds a per-call cost, so batch small writes when throughput
matters. A full `read(-1)` is fastest when the output comfortably fits in
memory; use incremental reads for large or untrusted data.

### Concurrency

Concurrency and event-loop responsiveness are aiogzip's primary advantages over
calling synchronous `gzip` directly inside an async application.

- A synthetic ten-file workload with 10 ms of simulated latency measured about
  7x faster than sequential synchronous processing. The gain comes from
  overlapping the delays; it is not a raw codec-speed comparison.
- The suite also includes a short five-operation mixed read/write workload;
  treat its ratio as latency-sensitive rather than a stable throughput claim.
- Large CPU-bound codec work may be offloaded to a thread, while bounded
  decoder steps below that private threshold use cooperative checkpoints.
- Independent application tasks can continue while file or offloaded codec
  work is pending.

### Optional Faster Codec (`aiogzip[fast]` / zlib-ng)

Installing the optional extra pulls in [`zlib-ng`](https://pypi.org/project/zlib-ng/),
a drop-in deflate implementation that is faster than stdlib `zlib`:

```bash
pip install "aiogzip[fast]"
```

- **Decompression** uses zlib-ng automatically whenever it is installed. Its
  output is **byte-identical** to stdlib `zlib`, so this is transparent. In the
  representative runs above it changed bulk LF-only text reading from slower
than `gzip` to faster, and made highly compressible bulk `read(-1)` about 12x
  faster. Gains depend strongly on the data and access pattern.
- **CRC-32 checksums** also use zlib-ng's SIMD implementation when it is
  installed, except on macOS where Apple's hardware-accelerated stdlib zlib is
  faster and remains selected. CRC-32 output is fully specified and
  bit-identical across engines, so this affects only speed (measured ~10x
  faster than stdlib on one x86-64 Linux machine). The write path, streaming
  encoder, and inspection/verification all share the selection.
- **Compression** stays on stdlib `zlib` by default, because zlib-ng's compressed
  *bytes* are not identical to stdlib's — installing the extra alone must not
  change produced `.gz` output. Opt in per file with `fast_compress=True` for
  faster compression; the output is valid gzip readable by any decompressor,
  just not byte-for-byte identical to stdlib. Measure the compression gain on
  representative input rather than assuming a fixed multiplier.

  ```python
  async with AsyncGzipBinaryFile("out.gz", "wb", fast_compress=True) as f:
      await f.write(payload)
  ```

- Set `AIOGZIP_ENGINE=stdlib` to force stdlib everywhere (e.g. for reproducible
  output or debugging). When the extra is not installed, `aiogzip` remains
  pure-Python and behaves exactly as before.

## Optimization Tips

### Async-iterable streaming benchmarks

The focused streaming benchmark compares source and output chunk sizes,
file-reader/file-writer baselines, event-loop ticker progress, and peak Python
allocations for highly compressible data. It also times the one-shot
`compress()` and `decompress()` beside `asyncio.to_thread()` running
`gzip.compress()` and `gzip.decompress()`. It also times sized reads through
`IterableReader` beside `decompress_chunks()` with the same source and output
sizes. It includes zlib-ng compression when the optional engine is installed:

```bash
uv run python benchmarks/run_benchmarks.py \
  --category streaming --size 32 --repeat 3
```

Inputs below the private codec-offload thresholds often maximize raw throughput
for short operations. Inline decoder work checkpoints after bounded output,
no-output progress, or cumulative source input; larger codec calls are
offloaded, trading a thread hop for event-loop responsiveness. Measure with
source chunk sizes representative of the real producer rather than selecting
solely from synthetic throughput.

On the 2.1.0 candidate, these were the fastest times on 8 MiB of random data,
with the stdlib engine first and zlib-ng second. Each case ran beside an
event-loop ticker, so the thread-based comparisons share the GIL with a busy
loop. Both measured on one x86-64 Linux machine with CPython 3.14.

| Case | stdlib | zlib-ng |
| --- | ---: | ---: |
| `await aiogzip.decompress(data)` | 2.11 ms | 1.00 ms |
| `await asyncio.to_thread(gzip.decompress, data)` | 5.56 ms | 4.68 ms |
| `await aiogzip.compress(data)`, level 6 | 120 ms | 119 ms |
| `await asyncio.to_thread(gzip.compress, data)`, level 6 | 122 ms | 122 ms |
| `IterableReader` sized reads, 64 KiB items and reads | 3.03 ms | 2.00 ms |
| `decompress_chunks()`, same source and output sizes | 2.31 ms | 1.25 ms |

`IterableReader` costs more than `decompress_chunks()` because it goes through
the file handle's read path. Use it when you need `readline()`, text mode or
sized reads; to pass decompressed chunks along, `decompress_chunks()` is the
cheaper choice. The full results are in the
[M11 record](https://github.com/geoff-davis/aiogzip/blob/main/plans/benchmarks/v2.1.0-m11-performance-check.md).

The synchronous `GzipEncoder` and `GzipDecoder` never offload. Their direct
8 MiB release measurements are informational because v1.11.0 had no public
codec equivalent. `GzipEncoder` measured 120.77 ms beside a 118.56 ms
`gzip.compress` reference. Bounded `GzipDecoder` measured 15.05 ms beside an
unbounded 2.24 ms `gzip.decompress` reference; the latter performs framing and
integrity work in C and materializes the whole result, so it is context rather
than an equivalent pull API.

### 1. Choose the Right Chunk Size

The default `chunk_size` is 256 KiB. Values must be positive and no larger than
128 MiB, which prevents accidental huge allocations from unsanitized input.

- **Increase it** (e.g., `512*1024` or `1024*1024`) for large-file throughput if you have memory to spare.
- **Decrease it** (e.g., `64*1024`) if you are memory constrained and keeping many files open at once.
- Async wrappers may offload sufficiently large codec steps; the exact
  threshold behavior is an implementation detail and the synchronous codec
  itself never uses an executor.
- If you push chunk sizes into the multi-megabyte range, budget the extra memory per open file to avoid accidental OOMs.

```python
# Example: Using a larger chunk size for speed
async with AsyncGzipBinaryFile("large.gz", "rb", chunk_size=1024*1024) as f:
    ...
```

### 2. Use `read(-1)` Carefully

Reading the entire file into memory (`read(-1)`) is the fastest way to process data if it fits in RAM. `aiogzip` optimizes this by reading chunks and joining them at the end.

However, for multi-gigabyte files, always prefer **streaming** (line-by-line or fixed-size reads) to avoid OOM (Out of Memory) crashes.

### 3. Text vs. Binary

- If you need text, use `AsyncGzipTextFile` (or `mode="rt"/"wt"`). It handles decoding more efficiently than you can typically do manually in Python loop.
- If you just need to move bytes (e.g., upload to S3), use `AsyncGzipBinaryFile`.

### 4. Tune JSONL Reads Explicitly

For gzipped JSONL, prefer text mode and tell the reader exactly what newline
format to expect:

```python
import json
from aiogzip import AsyncGzipTextFile

async with AsyncGzipTextFile(
    "events.jsonl.gz",
    "rt",
    newline="\n",
    chunk_size=512 * 1024,
) as f:
    async for line in f:
        record = json.loads(line)
```

Why this is faster:

- `newline="\n"` avoids universal-newline detection and translation overhead.
- Larger `chunk_size` values reduce the number of async reads and line-scanning passes.
- For JSONL workloads, `AsyncGzipTextFile` is typically faster than iterating
  bytes from `AsyncGzipBinaryFile` and calling `json.loads()` on each line.

In local measurements on gzipped JSONL reads, `newline="\n"` plus a larger
chunk size was materially faster than the default text-mode configuration.

If the work performed for each line is synchronous, iterate in batches to
amortize the async-iterator transition for every individual line:

```python
import json

import aiogzip

async with aiogzip.open(
    "events.jsonl.gz",
    "rt",
    newline="\n",
    chunk_size=512 * 1024,
) as f:
    async for batch in f.iter_batches():
        for line in batch:
            record = json.loads(line)
```

`iter_batches(hint)` is exactly `readlines(hint)` in a loop: each batch is a
non-empty list of complete lines totalling at least `hint` decoded characters
(default 1 MiB), with the line that crosses the hint returned whole. In this
project's interleaved min-of-N measurements on a line-dense file, batched
iteration roughly halved wall-clock time versus per-line `async for`, and
throughput was flat for hints between 256 KiB and ~1 MiB (degrading slightly
above 2 MiB — there is no benefit to very large batches). Use ordinary
`async for` when per-line backpressure or the smallest practical result
buffer matters more than throughput.

The binary handle has the same `iter_batches(hint)`, counting bytes, for code
that needs exact `tell()` offsets between batches. For bulk binary reads,
`iter_chunks(size)` replaces a `while chunk := await f.read(size)` loop. See
[binary iteration](api.md#binary-iteration).

### 5. Buffer Management

`aiogzip` maintains an internal buffer.

- **Binary Mode**: Uses an efficient offset-pointer strategy to avoid expensive memory copies (`del buffer[:n]`) when reading small chunks.
- **Text Mode**: Buffers decoded text to handle split multi-byte characters and split newlines correctly.
- **Non-seekable `fileobj` Inputs**: Retains a bounded compressed-input rewind cache so backward seeks can replay the stream. The default cap is 128 MiB; lower `max_rewind_cache_size` for memory-sensitive streaming, or set it to `None` only when unbounded rewind support is acceptable.

## When stdlib gzip is fine

aiogzip's value is keeping an event loop responsive while gzip work happens.
If there is no event loop to protect, the stdlib is the right tool:

- **Synchronous scripts and batch jobs.** A CLI tool or cron job that just
  decompresses a file gains nothing from async I/O; `gzip.open()` has less
  overhead and no event-loop requirement.
- **Small files.** Below roughly a chunk (256 KiB compressed), the whole
  operation completes in one or two codec calls; wrapping it in coroutines
  adds transitions without meaningful concurrency benefit.
- **One file, nothing else to do.** Raw single-stream decompression is
  CPU-bound in zlib either way; on equal engines, stdlib and aiogzip land in
  the same range, and aiogzip's advantage in the benchmark tables above comes
  from the accelerated codec, executor offload, and batched line handling —
  not from making zlib itself faster.

Reach for aiogzip when gzip I/O shares a process with other async work
(servers, pipelines with concurrent files, object-store streaming), when you
want CPU-heavy codec calls off the event loop, or when the async ecosystem
(`aiocsv`, async fileobjs) is already in play.
