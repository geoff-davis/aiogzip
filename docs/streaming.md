# Async-iterable streaming

Use `decompress_chunks()` and `compress_chunks()` when bytes arrive as an
`AsyncIterable[bytes]` rather than through a file object's `read()` method.
Paths and file objects belong with `open()`, `read()`, `write()`, `inspect()`,
or `verify()`; the chunk APIs are deliberately limited to asynchronous
iterables.

These are asynchronous transport wrappers, distinct from the synchronous
[`GzipEncoder` and `GzipDecoder`](codec.md) state machines. The wrappers own
async-source cleanup, cancellation, backpressure, and optional executor
offload; the codec owns gzip framing and validation and performs no I/O.
Both chunk helpers are part of the [frozen 2.0 API](stability.md).

## Decompressing

```python
import aiogzip


async def compressed_source():
    async for chunk in receive_compressed_bytes():
        yield chunk


async for data in aiogzip.decompress_chunks(compressed_source()):
    await consume(data)
```

The source must yield `bytes`. Empty byte chunks are ignored. Synchronous
iterables and other item types are rejected rather than being converted
implicitly.

## Chunking and backpressure

Input and output boundaries are independent. A gzip header, deflate block, or
trailer may span any number of input items, and one input item may produce many
output chunks. Every yielded chunk is non-empty and no larger than
`output_chunk_size` (256 KiB by default).

The iterator is pull-driven: it requests compressed input only when the
consumer requests more decompressed output. It creates no producer task or
queue and holds only the current source item, incomplete gzip structure, codec
state, and bounded output. Concatenated gzip members are decoded transparently.

```python
async for data in aiogzip.decompress_chunks(
    compressed_source(),
    output_chunk_size=64 * 1024,
):
    await consume(data)
```

A zero-byte compressed source produces no output, matching a zero-byte file.
This differs intentionally from streaming compression, where an empty payload
must still produce a valid empty gzip member.

## Fairness

Both `decompress_chunks()` and `compress_chunks()` yield to the event loop
at bounded intervals while they work, even when the source is always ready
or yields many empty or tiny items, so sibling tasks keep making progress.
These checkpoints are internal: they produce no empty output chunks, read no
item ahead and start no background task, and their budgets are not
configurable. They bound the work between yields, not wall-clock time, so a
single large synchronous step can still hold the loop for its duration;
large codec steps run in an executor. Your own consumer code runs between
checkpoints, so slow synchronous work in an `async for` body still delays
other tasks.

File handles follow the same rule since 2.2. A read from a `fileobj` that is
always ready, or a replay of cached input after a rewind, yields about once per
MiB before it takes more input. Cancelling or timing out the read there loses
no data, and the handle stays usable. Two cases still need `seek(0)` before you
can read again, as they do for any other source: a cancellation while one very
compressible chunk is being decoded, and one during a text `seek()` to a
position other than the start or end, once it has moved the underlying binary
reader. A source that can no longer be rewound has to be reopened instead.

Data that is already decoded, such as lines waiting in the buffer, is consumed
without yielding.

## Integrity validation

> **Warning — exhaust the iterator to establish integrity.** Decompression
> integrity is not established merely because payload bytes were yielded.
> Consume the async iterator to normal completion so the final trailer and
> stream ending are validated.

The iterator validates gzip headers, optional header CRCs, deflate data,
per-member CRC-32 values, trailer `ISIZE` values, concatenated members, and
final stream completeness. Complete validation requires consuming the iterator
to normal completion.

Payload bytes can be yielded before the corresponding member trailer is
available. A later corrupt trailer or truncated source therefore raises after
the consumer has already processed earlier output. This is inherent to
streaming validation; use `verify()` first when output must not be acted on
until the entire stream is known to be valid.

For untrusted input, set an application-specific cumulative output limit:

```python
async for data in aiogzip.decompress_chunks(
    compressed_source(),
    max_decompressed_size=100 * 1024 * 1024,
):
    await consume(data)
```

`max_members` limits the number of gzip members in the same call; input that
continues after that many raises `OSError`.

The codec is limited to the remaining allowance plus one byte on each inflate
call, so overflow is detected without first materializing an arbitrarily large
expansion. Exceeding the limit raises `OSError`.

## Early exit and cancellation

Stopping iteration stops source consumption immediately. The unconsumed gzip
tail is not drained or validated. For deterministic cleanup when breaking
early, explicitly close the returned async generator:

```python
import aiogzip


stream = aiogzip.decompress_chunks(compressed_source())
try:
    async for data in stream:
        if await consume_until_done(data):
            break
finally:
    await stream.aclose()
```

Finalization discards decoder buffers and calls `aclose()` on the source
iterator when it provides that async-generator lifecycle method. An aiogzip
file handle used as the source is left open for its owner to close. It does not
promise to close an unrelated transport or resource owned by the source.

Cancellation while waiting for input or codec work propagates
`asyncio.CancelledError`, stops pulling the source, and discards decoder state.
Unlike a reusable file reader, a one-shot streaming iterator has no recovery
state: discard it and start a new stream if needed.

Each returned iterator is single-consumer. Do not issue overlapping `anext()`
calls from multiple tasks; normal async-generator concurrency protection raises
`RuntimeError` instead of allowing codec-state corruption.

Argument validation for `source`, `output_chunk_size`,
`max_decompressed_size` and `max_members` happens when `decompress_chunks()` is called. Source
item errors, corruption, I/O-like source failures, and cancellation occur while
the iterator is consumed.

## Compressing

`compress_chunks()` accepts an asynchronous iterable of uncompressed `bytes`
and yields the complete bytes for exactly one gzip member:

```python
import aiogzip


async def raw_source():
    yield b"hello "
    yield b"world"


async for data in aiogzip.compress_chunks(raw_source(), mtime=0):
    await send(data)
```

The gzip header is yielded promptly when iteration begins, before the first
source item is requested. An empty source therefore produces a valid empty
member rather than zero bytes. Empty source chunks are ignored, input order is
preserved, output chunks are non-empty, and `output_chunk_size` is a strict
upper bound.

Compression is pull-driven and reads no farther ahead than the input currently
needed to produce output. Each source item must be `bytes`; synchronous
iterables, strings, and implicit bytes-like conversions are not accepted.

### Metadata and reproducibility

Compression options match the binary file writer: `compresslevel=6`, `mtime`,
`original_filename`, `fast_compress`, and `strict_size`. Set deterministic
metadata explicitly when output bytes must be reproducible:

```python
stream = aiogzip.compress_chunks(
    raw_source(),
    mtime=0,
    original_filename="payload.bin",
)
async for data in stream:
    await send(data)
```

With `mtime=None`, the header uses the time at which streaming begins. Unlike a
path-based writer, the iterable API has no destination filename to infer, so
the original-filename header field is absent unless `original_filename` is
provided. The filename is reduced to its basename and a trailing `.gz` is
removed, matching the existing writer.

`strict_size=False` stores uncompressed size modulo 2³² in the trailer, as gzip
requires. Set `strict_size=True` to reject a member that would exceed the
32-bit `ISIZE` field. `fast_compress=True` opts into zlib-ng when installed and
otherwise emits the same fallback warning as the file writer.

Both options require the exact built-in values `True` or `False`. Values such
as `0`, `1`, strings, and custom truthy or falsy objects raise a
parameter-specific `TypeError` when `compress_chunks()` is called, before its
lazy iterator is returned, zlib-ng warning logic runs, or the async source is
iterated.

### Failure, cancellation, and early exit

The final deflate bytes and eight-byte trailer are emitted only after the
source ends normally. If the source raises, compression fails, cancellation
occurs, or the consumer exits early, bytes already yielded are an incomplete
gzip member and must be discarded. Streaming output cannot retract bytes that
have already been transmitted.

The iterator stops consuming its source and does not attempt to finalize during
cleanup because there would be no consumer for those bytes. Cancellation during
executor-backed compression propagates `asyncio.CancelledError`; the encoder is
discarded, no trailer is emitted, and the source is not read again.

No public deflate flush control is provided. One call creates one finite member;
append-style member boundaries and `Z_SYNC_FLUSH` controls remain file-writer
concerns.

## Direct pipeline

The two APIs compose without a queue or adapter:

```python
async for data in aiogzip.decompress_chunks(
    aiogzip.compress_chunks(raw_source(), mtime=0)
):
    await consume(data)
```

Input boundaries, compressed output boundaries, and restored output boundaries
are all independent. Consume each iterator from only one task and never issue
overlapping `anext()` calls.
