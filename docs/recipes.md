# Recipes

These recipes use the public API and the behavior covered by aiogzip's test
suite. Use `open()` for streaming; the whole-file `read()` and `write()` helpers
are intended for payloads that comfortably fit in memory.

## Reading JSON Lines

```python
import json

import aiogzip

async with aiogzip.open("events.jsonl.gz", "rt") as f:
    async for line in f:
        event = json.loads(line)
        await process(event)
```

For large UTF-8 JSON Lines files that are known to use `\n` terminators,
`newline="\n"` avoids universal-newline translation. Benchmarks in this
project use `chunk_size=512 * 1024` to reduce async read overhead; tune that
value for your memory budget and workload.

For CPU-bound parsing, batched iteration avoids one async transition per input
line while retaining a predictable application-level working set:

```python
async with aiogzip.open(
    "events.jsonl.gz",
    "rt",
    newline="\n",
    chunk_size=512 * 1024,
) as f:
    async for batch in f.iter_batches():
        for line in batch:
            event = json.loads(line)
            process(event)
```

`iter_batches(hint)` yields non-empty lists of complete lines and is exactly
equivalent to calling `readlines(hint)` in a loop. The hint (default 1 MiB)
counts decoded characters and a batch is complete after the whole line that
reaches it, so it is an approximate batch target rather than a strict memory
limit. (`gzip.open(...).readlines(hint)` reads one more line when the total
exactly equals the hint.) Prefer `async for line in f` when each record is handed to an
asynchronous consumer and per-line backpressure is desirable.

## Writing JSON Lines

Write records as they become available instead of building the complete file
in memory:

```python
import json

import aiogzip

async with aiogzip.open("events.jsonl.gz", "wt", newline="\n") as f:
    async for event in events:
        await f.write(json.dumps(event) + "\n")
```

If the records already exist as a synchronous iterable of strings,
`await f.writelines(records)` batches small writes while keeping memory use
bounded.

Each `await f.write(data)` deliberately completes that call's codec work and
delivers every compressed byte it produced to the sink before returning. This
keeps sink failures attached to the call that triggered them, but makes a loop
of tiny awaited writes expensive. Prefer `writelines()` or build explicit
bounded batches when per-record sink-failure boundaries are unnecessary:

```python
pending: list[str] = []
pending_chars = 0

async for record in records:
    line = json.dumps(record) + "\n"
    pending.append(line)
    pending_chars += len(line)
    if pending_chars >= 64 * 1024:
        await f.writelines(pending)
        pending.clear()
        pending_chars = 0

await f.writelines(pending)
```

aiogzip does not buffer across separate `write()` calls by default. Do not
catch a write error and continue the same writer: the incomplete gzip member
is poisoned and must be discarded.

## Processing untrusted gzip input

Set an application-appropriate decompressed-size ceiling, and a member
ceiling next to it:

```python
import aiogzip

async with aiogzip.open(
    "uploaded-data.gz",
    "rb",
    max_decompressed_size=100 * 1024 * 1024,
    max_members=1_000,
) as f:
    while chunk := await f.read(64 * 1024):
        await process(chunk)
```

The right limits depend on the file format, account quotas, and available
resources. Crossing the size limit raises `OSError`; the inflater is bounded
to the remaining allowance plus one byte for overflow detection instead of
first allocating the complete expanded payload.

`max_members` covers what the size limit cannot see. An empty gzip member is
20 bytes of input and no output, so a small file can hold a very large number
of them. A file written through a single aiogzip handle has one member. Files built
by appending or concatenating gzip files, and block formats such as `bgzip`,
have many, so choose a count that fits the files you expect. Input that continues after
that many members raises `OSError` before the next header is parsed.

A small file read, such as `read(1)` or `peek(1)`, can inflate and retain much
more plaintext than it returns. The file wrapper drains the compressed input
it has already accepted; a highly compressible file can fit in a single source
read. Trailer validation and member metadata can therefore advance beyond the
logical read position. The streaming codec's `output_chunk_size` limits each
emitted chunk, not the total plaintext retained by a file handle.

For concurrent untrusted inputs, set `max_decompressed_size` and bound the
number of active handles according to available memory. Treat requested read
sizes as delivery sizes, not memory budgets. The async-iterable
`decompress_chunks()` API offers consumer-driven output when file seeking and
file-layer validation timing are not required.

When the payload is not needed, use `verify()` to perform the same complete
validation scan while discarding decompressed bytes:

```python
result = await aiogzip.verify(
    "uploaded-data.gz",
    max_decompressed_size=100 * 1024 * 1024,
    max_members=1_000,
)
print(result.uncompressed_size)
```

`inspect()` keeps a record for every member, so always give it `max_members`
on untrusted input: without it, memory grows with a count the sender
controls.

## Reproducible gzip output

The gzip header timestamp and embedded filename both affect output bytes. Set
`mtime` and `original_filename` explicitly when output must be identical even
if the destination path changes:

```python
import aiogzip

await aiogzip.write(
    "build/output.gz",
    b"stable payload",
    mtime=0,
    original_filename="payload.bin",
)
```

Use `original_filename=""` to omit the filename header field. Keep the
compression engine and level fixed as well: default compression uses stdlib
zlib at level 6, while `fast_compress=True` can produce different valid gzip
bytes.

## Append mode and concatenated gzip members

```python
import aiogzip

async with aiogzip.open("events.gz", "wb") as f:
    await f.write(b"first\n")

async with aiogzip.open("events.gz", "ab") as f:
    await f.write(b"second\n")

assert await aiogzip.read("events.gz") == b"first\nsecond\n"
```

Append mode adds a new gzip member; it does not rewrite or extend the first
deflate stream. `aiogzip`, `gzip.open()`, and other standards-compliant readers
return the concatenated decompressed contents.

## Seeking

```python
import aiogzip

async with aiogzip.open("events.gz", "rb") as f:
    header = await f.read(100)
    await f.seek(0)
    complete_data = await f.read()
```

Backward seeking rewinds and replays decompression because gzip has no random
access index. Prefer sequential processing when possible. If repeated replay
is expensive, reopening can make lifecycle intent clearer but does not avoid
the decompression cost required to reach a later uncompressed offset.

A binary reader's `seek(offset, SEEK_END)` decompresses the rest of the stream
(validating every trailer) to find the end, then moves to `end + offset`,
clamped to the range from zero to the end. Output already buffered by a
`peek()` or partial read counts exactly once, so the result is the same
whether or not the reader had already reached EOF.

A read-mode `seek()` whose target is negative, such as `seek(-5)` or a
`SEEK_CUR` offset that goes before the start, raises `OSError("Negative seek
in read mode")`. The stdlib `gzip.GzipFile` instead clamps it and returns 0.
Clamp the target yourself if you depend on that behavior. In text mode a
negative argument is a `tell()` cookie, not an offset (see
[`seek()` and `tell()` in text mode](api.md#seek-and-tell-in-text-mode)).

## Cancellation

Large compression and decompression calls may run in an executor. A worker
thread cannot be stopped after its awaiting task is cancelled, so cancellation
waits until the worker has finished before it propagates; the codec state has
then advanced.

If a read is cancelled while decompression runs in an executor, the reader
is broken: later reads raise `OSError`. A successful `seek(0)` recovers it,
either because the source can rewind or because a non-seekable source's
replay cache still holds the compressed input from the start. If `seek(0)`
fails, close the reader and open a new one.
If an executor-backed write is cancelled, discard that incomplete output
member and create a new writer rather than continuing on the broken stream.
A cancelled source read has different consequences, described under
[Source failures and cancellation](#source-failures-and-cancellation).

```python
import asyncio

import aiogzip

async def read_payload(path):
    try:
        return await aiogzip.read(path)
    except asyncio.CancelledError:
        # aiogzip.read() closes its handle before propagating cancellation.
        raise
```

## External async file objects

The `fileobj` argument accepts objects with asynchronous `read()` or `write()`
methods. For example, an existing `aiofiles` handle can be wrapped without
transferring ownership:

```python
import aiofiles

import aiogzip

async with aiofiles.open("payload.gz", "rb") as raw:
    async with aiogzip.open(None, "rb", fileobj=raw, closefd=False) as f:
        payload = await f.read()
```

With `closefd=False`, closing the gzip wrapper leaves the external object open.
Pass `closefd=True` only when the wrapper should close it. Non-seekable readers
use a bounded compressed-input replay cache for backward seeks.

### Source failures and cancellation

An unmodified binary aiofiles source is allowed to finish an outstanding read
before cancellation propagates. The gzip reader retains the completed bytes for
its next read, so cancellation cannot silently skip part of the compressed stream.
Cancellation can therefore wait for blocked native I/O.

Other custom sources must finish all source access before `read()` or `seek()`
returns or raises, including cancellation. They must not leave hidden background
work accessing the source. After an error or cancellation inside the source's own
`read()` or `seek()`, the gzip reader becomes broken unless an unchanged, trustworthy synchronous `tell()` proves that no input
was consumed. That cursor must account for consumption even when the method raises;
a success-only byte counter does not establish safe retry. Async `tell()` methods
do not provide this checkpoint. A cancellation that lands between source reads,
where the gzip reader itself [yields](streaming.md#fairness), consumes nothing and
needs no `tell()`.

The custom-source checkpoint calls synchronous `tell()` once before each physical
read (and seek), plus once after a failure when a valid initial checkpoint exists.
These are new calls into source code: `tell()` must be observational and inexpensive.
A successful read does not require a second checkpoint.

A broken source-read path does not expose buffered data as validation salvage.
Recover with a successfully completed physical `seek(0)`, or reopen the source
from the beginning. A non-seekable replay cache cannot recover input that the
source consumed without returning. An `OSError` alone does not imply that
retrying a custom source is safe.
Do not access a borrowed source concurrently through another owner.

## Gzip over HTTP

These recipes are for a `.gz` *file* served as it is: the body is gzip and
you want its contents. That is different from `Content-Encoding: gzip`, which
is compression the server applied for transport and which HTTP clients undo
for you. Each client below has a way to hand over the body untouched; use it,
or the client may decompress the body before aiogzip sees it.

None of these libraries is an aiogzip dependency. The client behaviour
described here was checked against the httpx, aiohttp 3.14 and aiobotocore
3.8 documentation.

Set `max_decompressed_size` whenever the server is not one you control; see
[Processing untrusted gzip input](#processing-untrusted-gzip-input).

### httpx

`response.aiter_raw()` yields the body bytes without content decoding, so it
is the right source. `response.aiter_bytes()` yields the body *after* httpx
has decoded `Content-Encoding`, so use that one only when the gzip was
transport compression and you want httpx to remove it.

For decompressed byte chunks, pass the iterator to `decompress_chunks()`:

```python
import httpx

import aiogzip


async def download(url: str, sink) -> None:
    async with httpx.AsyncClient() as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            async for chunk in aiogzip.decompress_chunks(
                response.aiter_raw(), max_decompressed_size=1024**3
            ):
                await sink.write(chunk)
```

For lines or text, wrap the iterator in `IterableReader` and open it:

```python
import httpx

import aiogzip


async def count_lines(url: str) -> int:
    async with httpx.AsyncClient() as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            reader = aiogzip.IterableReader(response.aiter_raw())
            async with aiogzip.open(
                None,
                "rt",
                fileobj=reader,
                closefd=True,
                max_decompressed_size=1024**3,
            ) as f:
                count = 0
                async for _ in f:
                    count += 1
                return count
```

### aiohttp

aiohttp decompresses a response that carries `Content-Encoding` unless
`auto_decompress=False` is set on the `ClientSession` (or, from aiohttp 3.9,
on the request). Set it when the server labels a `.gz` file that way, so the
body reaches aiogzip still compressed.

`response.content` has an asynchronous `read(n)`, so it works as `fileobj`
directly:

```python
import aiohttp

import aiogzip


async def count_lines(url: str) -> int:
    async with aiohttp.ClientSession(auto_decompress=False) as session:
        async with session.get(url) as response:
            response.raise_for_status()
            async with aiogzip.open(
                None,
                "rt",
                fileobj=response.content,
                closefd=False,
                max_decompressed_size=1024**3,
            ) as f:
                count = 0
                async for _ in f:
                    count += 1
                return count
```

`closefd=False` leaves closing the response to its own `async with`.

For decompressed byte chunks, use `response.content.iter_chunked()`:

```python
import aiohttp

import aiogzip


async def download(url: str, sink) -> None:
    async with aiohttp.ClientSession(auto_decompress=False) as session:
        async with session.get(url) as response:
            response.raise_for_status()
            async for chunk in aiogzip.decompress_chunks(
                response.content.iter_chunked(256 * 1024),
                max_decompressed_size=1024**3,
            ):
                await sink.write(chunk)
```

### S3 with aiobotocore

The `Body` of a `get_object()` response is a streaming body. Its interface
changed in aiobotocore 3.8.0: from that version `read(n)` with a size works
and `async with response["Body"] as stream` returns the body itself. On
3.8.0 or newer the body can be passed as `fileobj`:

```python
from aiobotocore.session import get_session

import aiogzip


async def count_lines(bucket: str, key: str) -> int:
    session = get_session()
    async with session.create_client("s3") as client:
        response = await client.get_object(Bucket=bucket, Key=key)
        async with response["Body"] as stream:
            async with aiogzip.open(
                None, "rt", fileobj=stream, closefd=False
            ) as f:
                count = 0
                async for _ in f:
                    count += 1
                return count
```

On an older aiobotocore, or to avoid depending on its body interface at all,
use the [fsspec recipe](#gzip-over-s3-with-fsspec) below.

### Uploading compressed output

`compress_chunks()` turns an async iterable of `bytes` into an async iterable
of gzip `bytes`, which is the shape both clients accept as a streamed request
body: `content=` in httpx, `data=` in aiohttp.

```python
import httpx

import aiogzip


async def upload(url: str, chunks) -> None:
    async with httpx.AsyncClient() as client:
        response = await client.put(
            url,
            content=aiogzip.compress_chunks(chunks),
            headers={"Content-Type": "application/gzip"},
        )
        response.raise_for_status()
```

A body produced this way can be sent only once, so a client cannot resend it
for a retry. aiohttp raises `ClientPayloadError` when it follows a redirect
that needs the body again; a redirect that turns the request into a `GET`
drops the body instead.

## Gzip over S3 with fsspec

The same `fileobj` mechanism streams gzip straight from object storage:
anything exposing an async `read()` (for reading) or async `write()` (for
writing) satisfies the protocol. With [fsspec](https://filesystem-spec.readthedocs.io/)'s
async filesystems (e.g. `s3fs`):

```python
import json

import aiogzip
import s3fs

fs = s3fs.S3FileSystem(asynchronous=True)

async def read_events(bucket_key):
    session = await fs.set_session()
    raw = await fs.open_async(bucket_key, "rb")
    try:
        async with aiogzip.open(None, "rt", fileobj=raw, closefd=False) as f:
            async for batch in f.iter_batches():
                for line in batch:
                    process(json.loads(line))
    finally:
        await raw.close()
        await session.close()
```

Notes:

- Pass `filename=None` when supplying `fileobj`.
- Object-store readers are typically non-seekable; forward reads stream
  normally, while backward `seek()` relies on the bounded replay cache
  (`max_rewind_cache_size`). For pure forward iteration, no tuning is needed.
- Writing works symmetrically: open the remote object for binary write and
  pass it as `fileobj` to `aiogzip.open(None, "wt", fileobj=...)`.
- For untrusted buckets, combine this with `max_decompressed_size` — see
  [Processing untrusted gzip input](#processing-untrusted-gzip-input).

## Opening ownership

Await `open()` before sharing a gzip handle with other tasks. A concurrent
`open()` or `close()` during acquisition or initialization raises
`ConcurrentOperationError`. Cancellation of a path-backed open waits for native
acquisition and cleanup; it cannot abandon a file that the executor opens later.
A handle becomes available only after its codec and initial header or seekability
probe are ready. Closing a handle again does nothing. Calling `open()` on a handle
that is already open raises `ValueError`, but `async with` accepts one.

An external file object remains caller-owned if opening fails, preserving failed-open
retry behavior. After opening succeeds, `closefd` controls whether closing the gzip
handle also closes that object. Custom async sources/sinks must finish their resource
access before returning or raising, including cancellation.

## Gzip data already in memory

For a complete gzip stream held as `bytes`, use the one-shot helpers. They
need no file object and no event-loop file I/O:

```python
import aiogzip


async def roundtrip(payload: bytes) -> bytes:
    blob = await aiogzip.compress(payload)
    return await aiogzip.decompress(blob, max_decompressed_size=64 * 1024 * 1024)
```

Pass `max_decompressed_size` whenever the bytes came from someone else; see
[Processing untrusted gzip input](#processing-untrusted-gzip-input).

To read lines or text from in-memory data, or to use any other handle method,
wrap a synchronous file object with `aiofiles.threadpool.wrap()` and pass it
as `fileobj`. `wrap()` accepts the standard library's file types, including
`io.BytesIO` and the buffered binary files that `open(path, "rb")` returns.
It raises `TypeError` for a type it does not know, such as a class of your
own that only has a `read()` method:

```python
import io

import aiofiles.threadpool

import aiogzip


async def lines(blob: bytes) -> list[str]:
    source = aiofiles.threadpool.wrap(io.BytesIO(blob))
    async with aiogzip.open(None, "rt", fileobj=source) as f:
        return [line async for line in f]
```

The same wrapper works for writing: open with `"wb"` or `"wt"` and read the
result from the `BytesIO` afterwards.

## Command line

`python -m aiogzip` checks gzip files without writing any code. Both commands
read the whole file and validate every member's header, payload, CRC and
size.

```console
$ python -m aiogzip verify data.gz
OK: data.gz: 1 member(s), 23 bytes compressed, 3 bytes uncompressed
$ python -m aiogzip inspect --json data.gz
{"ok": true, "members": [{"index": 0, "compressed_offset": 0, ...}], ...}
```

- `verify` reports whether the file is valid.
- `inspect` also lists each member's offset, sizes, `mtime`, original
  filename, comment and CRC.
- `--json` prints one JSON object for scripts, for a failed scan too. A mistake in
  the arguments is still reported as plain text.
- `--max-decompressed-size BYTES` and `--max-members COUNT` stop the scan when
  the file goes past either limit. Neither is limited by default, so set both
  for a file you do not trust:

  ```console
  python -m aiogzip verify --max-decompressed-size 100000000 --max-members 1000 upload.gz
  ```

- The exit status is `0` for a valid file, `1` for an invalid or unreadable
  one, `2` for a usage or other error, and `3` when a limit was passed, which
  does not mean the file is invalid. If the reader of a pipe closes it early,
  as `| head -1` can, the status is `141`.
