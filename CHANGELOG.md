# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

## [2.2.0rc1] - 2026-12-27

### Added

- `--max-decompressed-size` and `--max-members` for `python -m aiogzip inspect`
  and `verify`. The command exits with status 3 when the file passes a limit;
  status 1 still means an invalid or unreadable file. (#230)
- `await aiogzip.open(...)` opens the file and returns the handle, and `async
  with await aiogzip.open(...)` works. Both handle classes also have
  `aclose()`, an alias of `close()` for `contextlib.aclosing()`, and a
  read-only `mode` attribute, a normalized string such as `"rb"` or `"wt"`.
  (#203)

### Changed

- A file handle that was opened and then dropped without `close()` emits a
  `ResourceWarning` naming the class, file and mode, and says the output is
  incomplete for a writer. Python hides this warning by default. **If your
  tests turn warnings into errors, a handle they never close is now reported:**
  close it, or use `async with`. (#204)
- `async with` accepts a handle that is already open, where it raised
  `ValueError`. Calling `open()` twice still raises. (#203)
- The `repr()` of a handle shows the normalized mode: a file opened with `"r"`
  shows `mode='rb'`.

### Fixed

- Reading a file handle over a `fileobj` whose `read()` never suspends, or
  replaying the rewind cache, now yields to the event loop about once per MiB,
  so other tasks make progress and the read can be cancelled or timed out. See
  [Fairness](docs/streaming.md#fairness) for what a cancellation leaves behind.
  (#272)
- Writing a non-string to a text handle raises a `TypeError` that names the
  actual type. It always said `bytes`.
- When opening a file is cancelled or interrupted, a cancellation during its
  cleanup is no longer noted as a cleanup failure. If closing the file failed,
  the note names that error. (#213)

### Documentation

- `readlines(hint)` documents that it stops when the total equals the hint,
  where the standard library reads one more line, and `flush()` that it does
  nothing on a handle that has not been opened.

## [2.1.0] - 2026-12-20

This entry summarizes the changes from 2.0.3 for users who skipped the
release candidate; the `2.1.0rc1` entry below has the details. 2.1 only adds
names and parameters, so code written for 2.0 runs unchanged. The
[migration guide](docs/migration.md#new-in-21) maps each 2.0 workaround to
its 2.1 replacement.

### Changed since 2.1.0rc1

- No library code or packaged documentation has changed since `2.1.0rc1`.

### Added

- `aiogzip.compress()` and `aiogzip.decompress()`, one-shot coroutines for a
  payload already in memory; `decompress()` takes `max_decompressed_size`.
  `aiogzip.codec.compress()` and `aiogzip.codec.decompress()` are their
  synchronous twins.
- `aiogzip.IterableReader`, which lets an `AsyncIterable[bytes]` such as an
  HTTP response body be passed as `fileobj`.
- `max_members`, a limit on the number of gzip members for untrusted input,
  on every entry point that decompresses.
- `AsyncGzipBinaryFile.iter_batches(hint)` and `iter_chunks(size)`.

### Changed

- `GzipEncoder` and `GzipDecoder` use `__slots__`: setting an undefined
  attribute on an instance raises `AttributeError`, and a codec pickled by an
  earlier version cannot be unpickled.

### Supported releases

- From 2.1.0, fixes ship as 2.1.x patch releases. There will be no further
  2.0.x releases; upgrading within 2.x is how to get a fix.

## [2.1.0rc1] - 2026-12-13

### Added

- `aiogzip.compress()` and `aiogzip.decompress()`: one-shot coroutines for a
  payload already in memory, such as an HTTP body or a cache value. (#200)
  - `decompress()` takes `max_decompressed_size` and stops inflating one
    byte past the limit, which `await asyncio.to_thread(gzip.decompress, data)` cannot do.
    It decodes all members and accepts trailing zero padding, as
    `gzip.decompress()` does.
  - `compress()` takes `compresslevel`, `mtime`, `original_filename`,
    `fast_compress` and `strict_size`, and returns one gzip member.
  - Both accept `bytes`, `bytearray` or `memoryview`. `compress()` runs a
    payload of 256 KiB or more in the default executor. `decompress()` runs
    its first step there for an input of 1 MiB or more, and yields to other
    tasks at intervals while it inflates.
- `aiogzip.IterableReader`: wraps an `AsyncIterable[bytes]`, such as an
  HTTP response body or an object-store download, so that it can be passed
  as `fileobj`. Lines, text, `iter_batches()` and sized reads then work on
  a source that only offers async iteration. (#201)
  - Items may be `bytes`, `bytearray` or `memoryview`; empty items are
    skipped, and the source is never read ahead.
  - It cannot seek. Rewinding goes through the handle's rewind cache,
    bounded by `max_rewind_cache_size`.
  - If the source raises or a read is cancelled while waiting for an item,
    the reader becomes unusable and the gzip handle reports a broken stream.
- `aiogzip.codec.compress()` and `aiogzip.codec.decompress()`: synchronous
  twins with the same options, for code outside an event loop. They accept
  `bytes` only, like the rest of the codec.
- `max_members`: a limit on the number of gzip members, for untrusted
  input. `max_decompressed_size` cannot see members: an empty one is 20
  bytes of input and no output, and `inspect()` keeps a record for each.
  (#231)
  - Accepted by `open()` and the file classes, `read()`, `inspect()`,
    `verify()`, `decompress_chunks()`, `decompress()`,
    `aiogzip.codec.decompress()` and `GzipDecoder`. The default, `None`,
    sets no limit.
  - Input that continues after that many members raises a plain `OSError`
    whose message starts with `gzip stream exceeded max_members`, before the
    next header is parsed. Trailing zero padding is not a member.
- `AsyncGzipBinaryFile.iter_batches(hint)` and `iter_chunks(size)`. (#202)
  - `iter_batches()` is `readlines(hint)` in a loop, as on the text handle,
    with `hint` in bytes and the same 1 MiB default. Batched line iteration
    was previously text-only, so code that needed the binary layer's exact
    `tell()` offsets gave it up.
  - `iter_chunks()` is a `read(size)` loop: chunks of exactly `size` bytes
    except the last.
  - Both check their argument when called, and `tell()` is exact between
    batches and chunks.

### Changed

- `GzipEncoder` and `GzipDecoder` now use `__slots__`. Setting an attribute
  that the class does not define on an instance raises `AttributeError`,
  and `vars()` no longer works on one. A subclass that does not declare
  `__slots__` still gets an instance `__dict__`, and codecs can still be
  weakly referenced. A codec pickled by an earlier version cannot be
  unpickled by this one, and a subclass that also inherits from a base
  whose instance slots are incompatible with the codec's now fails at class
  creation with `TypeError`. This keeps attribute access on the per-member paths
  fast: on CPython 3.14 and 3.15 a decoder with one more attribute in its
  `__dict__` decoded streams of many small members about 3% slower. (#248)

### Documentation

- **Recipes for gzip that is not in a local file**: `docs/recipes.md` now
  covers a `.gz` file served over HTTP with httpx and aiohttp, an S3 object
  with aiobotocore, uploading compressed output as a streamed request body,
  and data already in memory. Each HTTP recipe says how to stop the client
  from undoing `Content-Encoding` first. The fsspec recipe's heading is now
  "Gzip over S3 with fsspec", which changes its link anchor. (#205)
- **The command line is documented**: `python -m aiogzip inspect` and
  `verify`, with `--json` and the exit status. (#205)
- The migration guide has a "New in 2.1" section that maps each 2.0
  workaround to the 2.1 name that replaces it. The README and the docs home
  page show `compress()`, `decompress()` and `IterableReader`; the home page
  no longer says that aiogzip has no whole-buffer helpers. `SECURITY.md`
  says which limits apply to a source read through `IterableReader`.
- The stability policy now covers the 2.x line rather than 2.0 alone. It says
  that the names and parameters added in 2.1 carry the same compatibility
  commitment from 2.1.0.
- The stability policy says which 2.x releases get fixes: patch releases of
  the newest minor. Once 2.1.0 is published, there are no further 2.0.x
  releases.

## [2.0.3] - 2026-11-26

### Changed

- Clearer errors for common mistakes. Exception types are unchanged. (#199)
  - A synchronous file object passed as `fileobj` is reported as such:
    `fileobj.read() returned bytes, not an awaitable; aiogzip needs an async
    file object. Wrap a sync file with aiofiles.threadpool.wrap(f), or use
    gzip.open().` It gave `'bytes' object can't be awaited` on the first
    read, and a bare `'int' object can't be awaited` when opening for
    writing.
  - A `BadGzipFile` from the file reader, `inspect()` or `verify()` names the
    file in a note (`while reading 'shard-0042.gz'`), which Python prints
    under the traceback and exposes as `__notes__`. The message is not
    rewritten.
  - Input that is not gzip shows its first two bytes, as the standard
    library does, and names the format for Zstandard, bzip2, xz and zip:
    `Not a gzipped file (b'(\xb5'): looks like Zstandard`.
  - A file object passed as the filename gets a pointer to `fileobj=`.
- `repr()` of `GzipEncoder` and `GzipDecoder` shows their progress, and
  `repr()` of a file that was never opened says `unopened` where it said
  `closed=False`.

### Fixed

- Validate `compresslevel` on binary and text readers as well as writers.
  Invalid values now raise `TypeError` or `ValueError` when the handle is
  constructed, before any file is opened. (#233)
- The `fast_compress=True` fallback warning (zlib-ng unavailable) from a file
  handle now behaves as it does for `GzipEncoder`. (#234)
  - It names the line of your code that called `aiogzip.open()`,
    `aiogzip.write()` or a file class, where it named a line inside aiogzip.
  - Python's default filter shows it once for each such line. It was shown
    again on every open.
  - A text handle warns when it is constructed, as a binary handle does,
    where it warned on entering `async with`.
- `AsyncGzipTextFile` and `aiogzip.open()` in a text mode reject an `errors`
  value that is neither a `str` nor `None` with `TypeError` when the handle
  is constructed, as `io.TextIOWrapper` does. Such a value was accepted, and
  every read or write then failed with the codec's own `TypeError`. An
  unknown handler name is still reported by the first read or write that
  needs it. (#232)

### Documentation

- **The performance table is re-measured**: `docs/performance.md` and the
  README now quote aiogzip 2.0.2 on Python 3.14.2, replacing figures from the
  2.0.0a1 candidate on Python 3.12. The record, with 2.0.0a1 and 1.11.0
  measured alongside, is `plans/benchmarks/v2.0.2-table-refresh.md`. (#206,
  #161)
- The error guide's taxonomy lists text decoding and encoding failures
  (`UnicodeDecodeError`, `UnicodeEncodeError`), an unknown `encoding` or
  `errors` handler (`LookupError`) and the library's two warnings. New
  sections state what a text handle can still do after each Unicode error,
  when each `LookupError` is raised, and when and how often the
  `fast_compress` fallback `UserWarning` and the `AIOGZIP_ENGINE`
  `RuntimeWarning` are issued, with the `-W` filters that turn them into
  errors in tests. The guide also describes the `while reading '...'` note
  on `BadGzipFile`. (#220)
- The security policy (`SECURITY.md`) covers every entry point that reads
  untrusted gzip input, not only the file handle: `open()`, `read()`,
  `decompress_chunks()`, `GzipDecoder`, `inspect()`, `verify()` and the
  command line. It states that `max_decompressed_size` defaults to no limit
  everywhere, and describes the rewind cache, member count and metadata, and
  when integrity is checked. (#219)
- The API reference has a "Parameters" section that documents every
  parameter of `open()`, `AsyncGzipFile`, `AsyncGzipBinaryFile` and
  `AsyncGzipTextFile` in one place: its meaning, default and valid range,
  whether it is used for reading or writing, and the exception raised for an
  invalid value. It covers `encoding`, `errors` and `newline`, which the page
  did not mention, and lists the parameters of `read()`, `write()`,
  `inspect()` and `verify()`. A test keeps the section in step with the
  constructor signatures. (#217)
- The docs no longer overstate compatibility with `gzip`. The home page says
  what is matched (the file format and the familiar file operations, with
  I/O methods awaited) and links the migration guide for the differences. The
  `AsyncGzipBinaryFile` docstring no longer calls the class a drop-in
  replacement for `gzip.open()`, and the `AsyncGzipFile` docstring describes
  the function as it is now. (#218)
- The README, codec guide and API reference state the current stability
  policy instead of describing the codec API and exact boolean options by
  the 2.0 prerelease in which they were frozen. (#218)
- The ISA-L decision record has a dated review: the consumption-accounting
  condition for revisiting it is met, and the decision stands. (#218)
- The docstrings of `AsyncGzipBinaryFile`, `AsyncGzipTextFile`, `open()`,
  `AsyncGzipFile`, `read()` and `write()` have an `Args` section with an
  entry for each parameter, so `help()` and the generated API reference show
  what each one means, its default and range, and the exception raised for
  an invalid value. The usage examples in the two class docstrings are
  fenced code blocks and now render as code in the API reference. A test
  fails if a parameter has no entry. (#217)

### Maintenance

- The scripts, benchmark harnesses and tooling tests that each served one
  finished 2.0 pre-release gate are removed, so the sdist no longer ships
  them. The recorded results stay under `plans/`, and the code is available
  at the `v2.0.2` tag. Library tests and trace scripts that carried a release
  name (`test_b2_*`, `test_wp5_*`, `capture_b2_*`) are renamed for their
  subject. (#212)

## [2.0.2] - 2026-11-14

### Fixed

- `readlines(None)` reads every remaining line on binary and text handles. It
  raised `TypeError`, although `read(None)` and `readline(None)` are accepted.
- `mtime=float("inf")` and `mtime=float("nan")` raise `ValueError` saying that
  `mtime` must be finite; infinity raised `OverflowError`. `mtime=True` and
  `mtime=False` raise `TypeError`; they were accepted as 1 and 0.
- An unrecognized `AIOGZIP_ENGINE` value gives a `RuntimeWarning` at import.
  A mistyped value such as `std` was ignored silently and left zlib-ng
  active. The recognized values are `stdlib` and `zlib-ng`.
- Text `tell()` works for encodings whose decoder state does not fit in 32
  bits, such as ISO-2022-KR. It raised `struct.error`.
- `readline()` and iteration on a text handle that was never opened raise
  `ValueError("File not opened. ...")` in every newline mode. Some modes
  raised a bare `AssertionError`.
- A text `seek()` in write mode returns the current position when asked to
  seek there or to the end (`seek(0, os.SEEK_END)`), and raises
  `io.UnsupportedOperation` with a clear message for any other target. Every
  target failed with a misleading `OSError` once anything had been written.
- `compress_chunks(fast_compress=True)` without zlib-ng warns once per call
  site. It warned on every call and made Python show unrelated once-only
  warnings again.
- `python -m aiogzip` no longer reports a failure to write its output as a
  failure of the gzip file. With standard output closed, as in
  `inspect big.gz | head -1`, it printed `FAILED: big.gz: [Errno 32] Broken
  pipe` and exited with status 120; it now exits quietly with status 141.
  Characters that the output encoding cannot represent are backslash-escaped;
  they stopped the report half way with a `UnicodeEncodeError`. Any other
  output failure is reported as `ERROR: cannot write output` with status 2.
- `python -m aiogzip inspect` prints each member's header name with `repr()`,
  for example `name='data.txt'`. The name was printed raw, so a crafted file
  could send terminal escape sequences or a forged line to the terminal.
- `python -m aiogzip inspect --json` includes `"ok": true` on success, as
  `verify --json` does. Its failure form already had `"ok": false`.
- `inspect()` and `verify()` yield to the event loop at bounded intervals
  when the `fileobj` never suspends, such as an in-memory reader. They could
  run a whole scan without letting another task run, and could not be
  cancelled or timed out until they finished. Path sources were unaffected.
- An early `aclose()` on a `compress_chunks()` or `decompress_chunks()`
  stream finishes its cleanup before returning. An internal generator was
  left for the event loop to close on a later turn, which could log `Task was
  destroyed but it is pending!` when the loop was closed straight after.
- Type annotations accept any `os.PathLike` as a filename, as the runtime
  always has: `open()`, `AsyncGzipFile`, the file classes, `read()`,
  `write()`, `inspect()` and `verify()` rejected `PurePath` and custom
  `__fspath__` objects under a type checker.
- Type annotations accept a bytes-only sink as a `fileobj` for writing, in
  `open()`, `AsyncGzipFile`, the file classes and `write()`. A binary sink
  such as an aiofiles `"wb"` handle or a custom `write(self, b: bytes)`
  failed `mypy --strict`, although aiogzip only ever writes `bytes` to a
  sink. The public `WithAsyncWrite` and `WithAsyncReadWrite` protocols are
  unchanged.
- `compress_chunks()` yields to the event loop after each 512 KiB of input
  that it compresses inline. Source items under 256 KiB are compressed
  without an executor hop, and the only checkpoints counted source items,
  source bytes and compressed output, so a source that never suspends could
  hold the loop while up to 16 MiB of small items, or more when the items
  are just under 256 KiB, were compressed. The compressed bytes are
  identical. (#194)
- `writelines()` and a forward `seek()` in write mode yield to the event loop
  at bounded intervals when the `fileobj` never suspends in `write()`, such
  as an in-memory sink. They could compress a whole call's data without
  letting another task run, and could not be cancelled or timed out until
  they finished. A cancellation delivered at one of the new yield points
  leaves the writer broken, as a cancellation during a sink write always
  has. A single `write()` call is unchanged. (#193)
- A gzip stream made of many tiny members no longer costs work in
  proportion to the square of the input. The decoder handed each member the
  whole remaining 256 KiB input window: 11,397 empty members in one feed made
  the engine examine about 5,700 times the input, with no output for
  `max_decompressed_size` to limit. A member that leaves most of its window
  unused now shrinks the window for the members after it, down to 4 KiB, and
  a member that outlasts its window grows it again; the same input costs
  about 200 times its size, as it does when fed in 4 KiB pieces.
  `inspect()`, `verify()`, the file reader, `decompress_chunks()` and
  `GzipDecoder` share the fix. The decompressed bytes are identical; for a
  multi-member stream the sizes of the chunks that `GzipDecoder` and
  `decompress_chunks()` yield can differ. For a corrupt member that follows
  small members, more of its valid bytes can be delivered before the error,
  and a stream that both exceeds `max_decompressed_size` and is corrupt
  later can report the size limit where it reported `BadGzipFile`; the file
  reader then offers no salvage read. (#192)

## [2.0.1] - 2026-11-10

### Fixed

- A custom `fileobj` whose `read()` returns `bytearray` or `memoryview` works
  again for reading, as it did in 1.x. In 2.0.0 the first read failed with a
  decompression error and left the reader broken. `inspect()` and `verify()`
  accept the same sources. (#174)
- Text `tell()` in write mode returns the encoded byte position for every
  encoding. For `utf-8-sig`, `utf-16`, `utf-32` and stateful encodings it
  returned a large negative number. (#175)
- Text `writelines()` writes every line before one that fails to encode, and
  the `UnicodeEncodeError` describes that line. Earlier lines in the same
  internal batch were dropped, so the amount lost depended on `chunk_size`.
  (#176)
- `seek()` raises `TypeError` for a non-integer offset and leaves the position
  unchanged. A read-mode binary handle accepted a `float`, after which every
  read failed until `seek(0)`. (#177)
- `compress_chunks()` and `decompress_chunks()` no longer lose a cancellation
  or timeout that arrives while they close the source after a failure or an
  early `aclose()`. The cancellation propagates with the stream failure as
  its context, as `verify()` already did. Another error raised by that close
  is now recorded as a note on the stream failure. (#173)
- A read-mode `seek(-n, os.SEEK_END)` that is in flight when the `async with`
  body raises now fails with the documented `read aborted` error. It could
  rewind and read a custom source after the file was closed, return a
  position and revive the reader when the close had failed, or raise
  `ValueError: seek of closed file` for a path-opened file. (#172)
- `GzipDecoder.feed()` emits everything its input can decode. When a bounded
  inflate step filled its output bound exactly as the input ran out, the last
  bytes of a message ended with `Z_PARTIAL_FLUSH` or `Z_BLOCK` were held
  until later input arrived, and `finish()` on a truncated stream raised
  without emitting them. Complete streams were not affected. The file,
  streaming, `inspect()` and `verify()` paths share the fix. (#171)
- A `KeyboardInterrupt` or `SystemExit` raised while closing a file whose
  open completed after the caller was cancelled now propagates, with the
  cancellation as its context. It was recorded as a note on the
  cancellation. (#158)
- A `bytes` subclass passed to `GzipEncoder.feed()`, `GzipDecoder.feed()`,
  `compress_chunks()`, `decompress_chunks()` or binary `write()`, or returned
  by a source's `read()`, is copied from its raw storage, as the codec
  documentation says. On Python 3.12 and newer a subclass that overrides
  `__buffer__` could substitute the data that was compressed or decompressed.
  On every version, a source chunk whose `__len__` reported zero ended the
  read early.

### Documentation

- The docs home page no longer claims full `tarfile` compatibility. The
  handles support `tarfile`-style sequential reads; `tarfile.open(fileobj=...)`
  needs a synchronous file object.
- The README and docs home page CI badge reports `main` only, so a
  cancelled or failing pull-request run no longer shows as a failure.
- The custom-source recovery recipe no longer describes its rule as a 2.0.0b2
  change.
- The README shows a total-downloads badge.
- The README and docs home page show their badges in the same order:
  release, Python versions, downloads, CI, coverage, documentation (README
  only) and license.
- The Python badge shows the supported range, `3.11–3.15`, instead of listing
  each version. A test keeps it in step with the package classifiers.
- A root `CONTRIBUTING.md` and an expanded contributing guide cover forking,
  uv-based setup, the commit and changelog conventions, the rules for API and
  behavior changes, and how pull requests are reviewed and tested.
- README links to documentation pages now name a docs version (`latest`, or
  `dev` for the contributing guide). The unversioned links returned 404,
  including on the PyPI project page; a test now rejects them.

## [2.0.0] - 2026-10-17

This entry summarizes the changes from 1.11.0 for users who skipped the 2.0
prereleases; each prerelease entry below has the details. The
[migration guide](docs/migration.md#moving-an-existing-aiogzip-application-to-20)
lists the behavior changes a 1.11 application can meet.

### Changed since 2.0.0rc2

- No library code has changed since `2.0.0rc2`.
- The package is classified `Development Status :: 5 - Production/Stable`.
- The [stability policy](docs/stability.md) now covers the stable line: what
  patch and minor releases may change, the deprecation rule, and when Python
  versions are added or dropped.

### Documentation since 2.0.0rc2

- The migration guide lists the key 1.11 → 2.0 behavior changes, each
  linked to its detailed rule, and states the 1.x support window.
- The home page describes same-handle concurrency as it is: an overlapping
  call raises `ConcurrentOperationError`.
- The development documentation built from `main` is published as a single
  `dev` version, so `latest` never shows development builds.

### Requirements

- Python 3.11 or newer; 3.11 through 3.15 are supported and tested. On
  Python 3.8 through 3.10, dependency resolution keeps selecting the latest
  1.x release.
- The tested dependency floors are `aiofiles>=23.2.1`, `aiocsv>=1.2.3` for
  the CSV integration, and `zlib-ng>=0.4.0` for the optional fast engine.
- The 1.x line receives security fixes only, until 2027-04-30.

### Added

- Public synchronous `GzipEncoder` and `GzipDecoder` sans-I/O codecs, with
  the typed `CodecOperation` their state changes return, for applications
  that drive gzip over their own transport. See the
  [codec guide](docs/codec.md).
- Public `ConcurrentOperationError`, raised when calls overlap on one file
  handle.
- A [stability policy](docs/stability.md) and a frozen public API, checked by
  a runtime contract manifest and typing fixtures.
- Two maintained examples: a fragmented transport over the codec, and
  concurrent JSONL ingest with one handle per task.

### Changed

- File reads and writes, `compress_chunks()`/`decompress_chunks()`,
  `inspect()` and `verify()` share one gzip state machine.
- Boolean options accept only exact `True` or `False` (and `None` for
  `closefd`).
- In read mode, `mtime` reports the most recently completed member header.
- After a custom source's read fails or is cancelled, the reader stays usable
  only if an unchanged synchronous `tell()` proves no input was consumed;
  otherwise it is terminal until `seek(0)`. That `tell()` is now called
  before each physical read and seek.
- After an integrity failure, decoded output stays readable as unvalidated
  recovery data, and later reads raise a terminal `OSError` instead of
  returning a clean EOF. A text `tell()` cookie saved before the failure may
  be refused; `seek(0)` is the guaranteed recovery.
- Cancellation cannot abandon native I/O or codec work already running in a
  worker thread; it propagates once that work has finished.
- Decoder output chunks are at most 256 KiB even when `output_chunk_size` is
  larger.

### Fixed

- The 2.0 prereleases corrected cancellation, ownership and recovery cases
  in which earlier builds could lose, skip or misreport data, leave a file
  open, or touch a resource after its owner had released it: compressed input
  skipped after a failed or cancelled source read, closes lost to
  cancellation, text returned from the wrong position after a failed seek,
  end-relative seeks after `peek()`, and cancellations lost by `inspect()`
  and `verify()`. See the `2.0.0b2`, `2.0.0rc1` and `2.0.0rc2` entries.

### Performance

- At `2.0.0a2`, `decompress_chunks()` with large items measured about 20%
  faster than 1.11.0 (see the `2.0.0a2` entry). That comparison was not
  repeated for 2.0.0.
- Small writes are slower than in 1.11.0, and per-call paths such as
  `flush()`, `read1()` and small-buffer `readline()` cost about 6–9% more
  than in `2.0.0b1`. Batch tiny records with `writelines()`.

### Security

- `max_decompressed_size` bounds every decompression path, and no path
  yields a byte beyond it. Stream integrity is established only once the
  whole stream has been read or decoded without an error.

## [2.0.0rc2] - 2026-10-10

This release candidate keeps the 2.0 public API frozen: every public
signature, type and codec-lifecycle rule is unchanged from `2.0.0b1`. It
fixes three cancellation cases deferred from `2.0.0rc1`, and adds Python 3.15
as a supported version.

### Added

- Python 3.15 is supported: it has a classifier and a required CI leg, which
  uses uv's CPython 3.15.0 build until `actions/setup-python` offers 3.15.0.

### Fixed

- Cancelling an `async with` exit while the body was raising and a read or
  write on the same handle was still active (as a timeout or `TaskGroup`
  does) skipped the close once that call had settled, leaving the handle and
  its file open until `close()` or garbage collection. The exit now closes
  the file before the cancellation propagates, as an uncancelled exit does,
  and the body's exception stays in the cancellation's exception chain. A
  clean exit cancelled twice while waiting for an active call is fixed the
  same way.
- When an open was cancelled after the file had been acquired, a repeated
  cancellation while the late file was being closed was noted as
  `Opening cleanup also failed: CancelledError(...)`, and a failure of that
  close was lost. Like the context exit and `inspect()`/`verify()`, opening
  cleanup now notes only a real close failure.
- On Python 3.14, a codec step or native file call that failed after its
  caller was cancelled was also logged by the event loop as an "exception in
  shielded future", although the failure was already raised as the
  cancellation's cause. Cancellation now waits for the work without
  `asyncio.shield`, so the failure is reported only through the exception.

## [2.0.0rc1] - 2026-10-09

This release candidate keeps the 2.0 public API frozen: every public
signature, type and codec-lifecycle rule is unchanged from `2.0.0b1`, and the
runtime contract manifest is identical. It fixes remaining cases in which
`2.0.0b2` could leave a file open after a cancelled close, return text from
the wrong position after a failed seek, miscount an end-relative seek after
`peek()`, or lose a cancellation in `inspect()` and `verify()`.

### Fixed

- Cancelling `close()`, or an `async with` exit, while the underlying file's
  native close was still queued in the executor could cancel that close, so
  the handle reported closed while the file stayed open until garbage
  collection. Once submitted, a library-owned aiofiles close now always
  runs, and the cancellation propagates after it has finished, with a close
  failure as its cause. If an exceptional exit's close returns normally this
  way, the handle is closed rather than left open for a retry. Borrowed files
  and custom `close()` methods are unchanged.
- Text `writelines()` stored every empty string it received in its pending
  batch, whose flush threshold counts characters, so a long run of empty
  strings grew memory with the number of inputs. Empty `str` values are no
  longer stored, so the batch stays within `chunk_size` items as documented;
  empty instances of `str` subclasses are still stored, as before. The bytes
  written are unchanged, including the byte-order mark an empty write emits
  for UTF-16 and UTF-32.
- An exceptional context exit that aborted a custom source or sink call whose
  code swallowed the cancellation left the calling task's cancellation count
  raised, so an enclosing `asyncio.timeout()` could report its own expiry as
  `CancelledError` instead of `TimeoutError`. The abort's cancellation is now
  consumed however the call ends.
- A failure while a context exit aborted and closed the file (for example the
  source's `close()` raising) was silently dropped. It is now attached to the
  propagating exception as a note; exception types and precedence are
  unchanged.
- `python -m aiogzip` printed a traceback for failures other than gzip, I/O
  and EOF errors, which broke `--json` output. Such failures are now reported
  in the same form with exit status 2.
- Cancelling `inspect()` or `verify()` while a native open or read was in a
  worker thread could leave a late-opened file unclosed, or close the source
  while the worker was still reading it. The scan now waits for the native
  open, read and close to settle before cancellation propagates, as the file
  handles do; a native read still queued is skipped without touching the
  source. Borrowed sources keep their ownership rules.
- If `inspect()` or `verify()` failed and the caller was cancelled while the
  source was being closed, the scan error was raised and the cancellation was
  lost. The cancellation now propagates, with the scan error as its context,
  and a close failure after a scan failure is attached to the scan error as a
  note instead of being dropped.
- An absolute text `seek()` (to a position or a `tell()` cookie) that failed
  or was cancelled after it had moved the underlying binary reader could
  leave the reader healthy over the old buffered text, so the next read
  returned text from the wrong position without an error. Such a reader now raises the terminal broken-stream
  `OSError` until `seek(0)` succeeds. A seek that failed before moving the
  binary reader keeps the text position, and later reads follow the usual
  rules for the error that stopped it. `seek(0, os.SEEK_END)` reads to the
  end and follows the `read()` failure rules, as before.
- A binary `seek(offset, os.SEEK_END)` after a `peek()` that had already
  reached the end of the data ignored the peeked bytes, so it returned a
  position short of the end (0 on a fresh file) and later reads returned
  data that should have been skipped. End-relative seeks now count those
  bytes, so offsets are measured from the true end, still after trailer
  validation and within `max_decompressed_size`.

### Documentation

- Documented behavior that differs from what callers might assume: `async
  for` over a closed handle ends rather than raising, `flush()` on an
  unopened write handle returns, `write()` and `flush()` report custom-sink
  errors differently, read-mode negative seeks raise `OSError` where stdlib
  gzip clamps, a text read must not be retried after `UnicodeDecodeError`,
  and `inspect()` memory grows with the member count and header fields.
  Also documented the end-relative seek and context-exit cleanup fixes in
  this release. The note on `compresslevel` defaults now says that
  `gzip.open()` defaults to 9 only before Python 3.15, which lowers it to 6.

## [2.0.0b2] - 2026-10-07

This beta keeps the 2.0 public API frozen: every public signature, type and
codec-lifecycle rule is unchanged from `2.0.0b1`, and the runtime contract
manifest is identical. It corrects cancellation, ownership and recovery
cases in which `2.0.0b1` could lose, skip or misreport data, or touch a
resource after its owner had released it.

### Fixed

- Cancelling a compression or decompression step, or a native read, write,
  flush, seek or open, whose work is running in an executor thread now waits
  for that thread to finish before the cancellation propagates. Closing a
  handle, or shutting down the event loop's executor, can no longer run
  cleanup while that work on the same handle is still active. As in
  `2.0.0b1`, cancelling `close()` itself does not wait for the underlying
  file's own native close to finish.
- A cancelled or failed source read can no longer make a later read silently
  skip compressed input. When a native aiofiles read completes after
  cancellation, the reader keeps its bytes and uses them on the next read.
  When a custom source fails or is cancelled and cannot prove it consumed
  nothing, the reader becomes broken instead of accepting whatever the
  source returns next. A `seek(0)` that completes, or reopening the source,
  recovers it.
- Every resource acquired while opening a handle now has exactly one owner. A
  concurrent `open()` or `close()` during acquisition raises
  `ConcurrentOperationError` instead of leaking a file, and cancelling a
  path-backed `open()` waits for the native open and closes what it opened.
  An external file object stays caller-owned if opening fails.
- `decompress_chunks()` and `compress_chunks()` yield to the event loop at
  bounded intervals even when the source is always ready or produces many
  empty or tiny items, so sibling tasks are no longer starved.
- `tell()` on a text file during an in-progress long-line or sized read no
  longer returns a cookie that skips characters the read had decoded but not
  yet returned. Seeking back to such a cookie now replays every character.
- After an integrity failure, when the recovery bytes end inside a
  multibyte character, text `read()` returns every complete recoverable
  character instead of raising `UnicodeDecodeError` and losing them. When
  the remaining recovery data completes no character, text `read()` raises
  the terminal broken-stream `OSError` instead of returning `''`, which
  looked like a clean EOF.
- Leaving a writer's context with an exception while a `write()` or
  `flush()` is still sending data now waits for that sink call to settle
  before closing the sink. A custom sink no longer receives a write after
  `close()`, and a native file no longer fails with "write to closed file".
  The interrupted call raises `write aborted…` or `flush aborted…`.
  Cancelling a native write that has not started yet now prevents it.
- Text `writelines([])` on a broken writer raises the broken-stream
  `OSError`, matching binary `writelines()` and every other text write,
  instead of returning success.
- Leaving a reader's context with an exception while a native file's
  `seek()` rewind is still running no longer lets that `seek()` return `0`
  (or raise `seek of closed file`) from the closed reader. It raises the
  `read aborted…` error, as a custom source already did.
- When a reader's context exits with an exception and closing the underlying
  file then fails, a text handle that stays open no longer returns text it
  had decoded before the exit. Later reads raise the broken-stream `OSError`.

### Changed

- Compatibility correction: after a custom source raises or is cancelled,
  an `OSError` no longer means a retry is safe. The reader stays usable
  only when an unchanged synchronous `tell()` on the source proves no input
  was consumed, so a custom source's `tell()` is now called
  once before each physical read and seek, and once after a failure. It must
  be cheap and free of side effects. Async `tell()` methods do not count.
- After an integrity failure, `seek(cookie)` on a text reader may refuse a
  cookie saved before the failure with the terminal `OSError`, where
  `2.0.0b1` sometimes rewound to it. Call `seek(0)` first; the saved cookie
  is then an ordinary position again. `seek(0)` remains the only guaranteed
  recovery, as documented.
- Internally, binary and text handles now share one read-health authority,
  one source and native-call owner, and an explicit opening state. This
  private refactor removes no public name and changes no documented
  behavior beyond the corrections above.

### Performance

- Text `readlines()` with small size hints now does linear total work over
  a pending batch of lines, instead of rescanning and copying the whole
  remaining batch on every call.
- Reading very long lines with `newline=""` or `newline="\r\n"` no longer
  takes superlinear time in the line length.
- The new ownership guarantees have a measured cost on per-call paths.
  Against `2.0.0b1`, `flush()` is about 6–8% slower in microbenchmarks, and
  `read1()`, `readinto1()` and small-buffer `readline()` are about 6–9%
  slower, because each source or sink call is now tracked until it settles.
  Reads at default chunk sizes amortize the cost. Every release-benchmark
  slowdown above 5% was investigated; none attributed to this release
  exceeds 10%.

### Documentation

- The errors guide describes provisional, validated and recovery output,
  memory retention by small reads, source failures and cancellation, and
  opening ownership. It now states correctly that a reader broken by a
  cancelled executor read recovers through a `seek(0)` that completes.
- The streaming guide documents event-loop fairness, and the codec guide
  warns that the last yielded bytes are not completion.

## [2.0.0b1] - 2026-09-01

### Added

- The documented public API is now beta-frozen for the 2.0 line and protected
  by a deterministic runtime contract manifest plus shared positive and
  negative mypy/ty fixtures.
- A stability policy defines public import paths, compatibility guarantees,
  diagnostic values, private implementation details, and example ownership.
- Installed wheel and sdist validation now covers the frozen API manifest,
  metadata and archive layout, core and optional integrations, CLI behavior,
  both compression engines, and maintained-example failure scenarios.

### Changed

- Corrected the tested minimum dependencies to `aiofiles>=23.2.1` and
  `aiocsv>=1.2.3`. The earlier declared bounds named versions that either do
  not exist or cannot support aiogzip's Python 3.11+ runtime contract;
  zlib-ng remains supported from `0.4.0`.

### Performance

- Preserved the `2.0.0a4` codec, scheduler, optional-header, high-level,
  concurrent-stream, memory, and small-write regression gates under both
  engines. The strict same-call write contract remains unchanged; use
  `writelines()` or explicit bounded batching for tiny records. No performance
  improvement is claimed for this beta.

## [2.0.0a4] - 2026-08-23

### Added

- A maintained, deterministic fragmented-transport example exercises the
  public sans-I/O encoder, decoder, and operation lifecycle over explicit
  length-prefixed frames. It demonstrates provisional JSONL visibility,
  verified completion, flush/backpressure behavior, arbitrary fragmentation,
  concatenated members, trailer failures, and explicit abandonment cleanup.
- A maintained concurrent JSONL ingest example demonstrates one-handle-per-task
  structured concurrency, bounded `iter_batches()` processing, independent
  per-shard and dataset-wide limits, incremental application validation, and
  sibling staging followed by one atomic dataset publication. Corruption,
  truncation, invalid JSON, write failure, and cancellation publish nothing.

### Fixed

- `GzipDecoder.members` now retains immutable records for earlier
  trailer-validated members when a later member fails or the decoder is
  explicitly discarded. The failing or incomplete member never receives a
  record, `member_count` remains coherent with collected metadata, and the
  decoder still releases transient state and remains unusable. `finished`
  continues to distinguish whole-stream validation from partial progress.

### Changed

- Public boolean configuration is now exact during the 2.0 alpha series.
  `fast_compress`, `strict_size`, and `collect_member_info` accept only the
  built-in `True` and `False` values; `closefd` accepts those values or `None`
  for its ownership default. Integer stand-ins such as `0` and `1` and other
  truthy or falsy objects now raise a parameter-specific `TypeError` before
  files, engines, warnings, source iterators, or codec operations are touched.

### Documentation

- Expanded stable guidance for single-task handle ownership, application-lock
  scope, integrity-failure recovery data, strict Boolean migration, and the
  unchanged same-call tiny-write contract. Both maintained examples now have
  clean-checkout and wheel-installed run instructions and clearly distinguish
  application helpers from public aiogzip API.

### Performance

- Preserved the `2.0.0a3` direct-codec, scheduler, optional-header,
  high-level, concurrent-stream, memory, and small-write regression gates.
  The strict same-call write contract is unchanged; use `writelines()` or
  explicit bounded batching for tiny records. No performance improvement is
  claimed for this release.

## [2.0.0a3] - 2026-08-16

### Added

- Public `ConcurrentOperationError`, an `OSError` subtype raised when calls
  overlap on one async file handle. Await the call that already owns the
  handle before retrying the rejected operation.

### Fixed

- Removed the binary reader's duplicate compatibility header parser. Live
  `mtime` updates now come from the shared incremental gzip parser, avoiding a
  second retained copy and repeated rescans of fragmented FNAME and FCOMMENT
  fields.
- A reader whose decompression or validation fails is now poisoned
  consistently whether the error is detected while accepting input or at
  underlying EOF. Integrity failures may still expose bytes decoded and
  buffered before the failure. Those bytes are recovery data, not an integrity
  guarantee: they may belong to a member whose later CRC/ISIZE check failed.
  This includes output emitted earlier by a decoder operation whose trailer is
  rejected later in the same compressed chunk. Binary and text readers expose
  that span with an error, then the decoded recovery data, then the terminal
  error. `read(-1)` preserves recovery bytes and the prior position when a
  later source chunk fails, while `readline()` does not turn an unterminated
  remainder into a clean final line. Limits, cancellation, and unexpected
  internal errors do not enable salvage or restore text into a healthy fast
  path. Once the buffer is consumed, access reports the terminal failure
  instead of returning clean EOF. An absolute `seek(0)` on a rewindable source
  recovers with a fresh decoder; non-rewindable sources recommend only closing
  and reopening the handle.
- Overlapping reads, seeks, writes, flushes, and closes on one handle are
  rejected before they can reserve or finalize codec work or poison the gzip
  member. Text calls reserve decoder/encoder and decoded-buffer state as well
  as the binary codec, including results served from the text buffer. Composite
  `readlines()`, `writelines()`, and write-mode `seek()` calls hold one
  reservation across their complete logical operation, so another task cannot
  consume or splice data between internal batches. A rejected composite read
  cannot run rollback against state still owned by the active call. Concurrent
  close calls instead wait for the same finalization. A clean context exit
  outwaits even a producer that immediately reserves the handle again;
  cancellation while it waits still attempts abortive resource cleanup before
  propagating. If an exceptional context exit aborts an active read, write, or
  flush, that call raises instead of returning truncated data or reporting
  success for an unterminated member. Abort cleanup reports the handle closed
  only after its owned resource closes. Binary and text closes are both
  serialized through their complete finalization.
- Text reads now retain already-decoded buffered characters until every
  fallible refill needed by that call succeeds. A rejected overlap or transient
  source failure can therefore be retried without silently skipping text.
  Binary and text `readlines()` likewise roll back complete lines accumulated
  by a failed composite call, and sized text reads preserve the replay origin
  needed for exact `tell()`/`seek()` cookies across buffer compaction.
  A poisoned binary stream is no longer mistaken for clean EOF by the text
  wrapper, including final partial-line and trailing-CR cases.
  Closing through the public `buffer` accessor no longer makes text `close()`
  skip incremental-encoder finalization or leaves text reads usable; any
  resulting closed-buffer error is surfaced to the caller.
- `tell()` on a constructed but unopened binary or text file now raises the
  same `ValueError` as the other unopened I/O surfaces instead of returning an
  apparent position of zero.

### Changed

- `AsyncGzipBinaryFile.mtime` and `AsyncGzipTextFile.mtime` now follow the most
  recently completed valid member header. On concatenated streams, read-ahead
  can therefore advance `mtime` beyond the member containing the bytes returned
  by the current read. Rewind preserves the last observed value until another
  header is parsed; an invalid or incomplete later header does not invent a new
  timestamp.

### Performance

- Reduced semantics-preserving per-call overhead for small binary writes. The
  extreme 10-byte diagnostic improved over `2.0.0a2` but remains slower than
  `v1.11.0`; use `writelines()` or explicit bounded batches when individual
  per-record sink-failure boundaries are unnecessary.

## [2.0.0a2] - 2026-07-27

### Fixed

- Replaced the decoder's monolithic pending-input buffer with immutable spans
  and bounded 256 KiB engine windows. A large `feed()` no longer rebuilds and
  front-deletes the complete unconsumed suffix for every inflate step.
- Decoupled bounded internal inflate batches from public `output_chunk_size`.
  Batches adapt between 64 KiB and 256 KiB, so one-byte public output no longer
  causes one engine call per byte while ordinary 64 KiB consumers retain their
  previous bounded memory profile. A cursor drains each internal output block
  into bounded public chunks.
- Parsed fixed and optional gzip headers incrementally, including FEXTRA,
  FNAME, FCOMMENT, and FHCRC. Fragmented fields are consumed once and the
  128 MiB safety limit is checked before accepting an over-limit byte. A
  validated contiguous-header path and cleared parser/span reuse keep streams
  containing many ordinary members within the high-level performance budget.
- Added bounded cooperative checkpoints to long inline decoder drains,
  including valid DEFLATE sequences that consume input without producing
  output. Cancellation still waits for an active worker before cleanup.

### Added

- Public `CodecOperation`, the typed closeable iterator returned by
  `GzipEncoder` and `GzipDecoder` state changes.

### Changed

- `CodecOperation.close()` remains idempotent. Explicit codec `discard()` now
  invalidates a retained operation and promptly releases its captured input as
  well as codec-owned state.
- Decompression limits emit and account every allowed byte before a later
  advancement rejects the first probe byte. The probe byte is neither yielded
  nor included in `uncompressed_size` or CRC/ISIZE accounting.
- Decoder chunks may now be smaller than a requested `output_chunk_size` above
  256 KiB because internal inflate batches are capped at 256 KiB. The public
  setting remains a strict maximum rather than an exact chunk size.
- Async scheduling policy now lives outside the synchronous engine adapter.
  The codec remains free of event-loop and executor dependencies.
- Decoder first-step offload now starts at 1 MiB of accepted compressed input;
  smaller async-iterable source items checkpoint before processing more than
  16 MiB cumulatively. No-output inflate progress checkpoints after 128 KiB so
  adversarial zero-output runs remain cooperative below the offload threshold.
  This avoids executor dispatch for each 256–512 KiB item while retaining
  bounded event-loop fairness.

### Performance

- Final Framework Desktop measurements put the release-matrix
  `decompress_chunks()` 512/256 KiB case 21.5% below `v1.11.0` and 26.5%
  below `2.0.0a1` with stdlib; zlib-ng recorded improvements of 23.2% and
  38.1%. Direct 8-64 MiB one-feed decode scales linearly, and the 32 MiB
  one-item scheduler case recorded maximum event-loop gaps of 0.850 ms and
  0.696 ms.
- The 10-byte write diagnostic remains materially slower than `v1.11.0` but
  stays within the explicit +10% anti-regression guard against `2.0.0a1`.
  Buffering writes across API calls could reduce that overhead but would
  change sink-error timing, so it remains deferred rather than being
  described as fixed.

### Documentation

- The documentation site is now versioned with mike. Each minor line
  publishes to its own directory (`1.11`, `2.0`, ...); stable releases from
  `main` move the `latest` alias (the site default), pre-releases publish
  under the `dev` alias, and maintenance branches republish their own line
  without touching aliases. Deep links into the previous single-version site
  now resolve via the versioned paths.

## [2.0.0a1] - 2026-07-22

### Added

- Public synchronous `GzipEncoder` and `GzipDecoder` sans-I/O state machines
  for transport-independent, bounded gzip encoding and decoding. The classes
  support metadata, concatenated members, NUL padding, CRC/ISIZE validation,
  cumulative decompression limits, optional zlib-ng, and validated member
  metadata without performing I/O or executor offload.
- Deterministic lazy-operation ownership: every codec operation reserves its
  instance until exhausted, explicit partial close poisons the instance, and
  `discard()` irreversibly releases abandoned state without relying on garbage
  collection.
- A synchronous codec guide and architecture decision covering lifecycle,
  integrity timing, immutable input snapshots, constructor validation, thread
  safety, async-wrapper responsibilities, and the provisional alpha contract.
- Cross-surface property tests comparing codec, async iterable, inspection,
  verification, binary-file, and standard-library gzip behavior over
  randomized multi-member streams and input boundaries.

### Changed

- aiogzip 2.0 now requires Python 3.11 or newer. Python 3.8 through 3.10
  environments continue resolving the latest compatible 1.x release.
- Binary file reads and writes, async-iterable streaming, inspection, and
  verification now share the same codec-owned gzip framing, raw DEFLATE,
  member traversal, CRC/ISIZE accounting, metadata, and limit validation.
- Async wrappers now concentrate on transport, backpressure, executor policy,
  cancellation, and cleanup. Large codec steps may still be offloaded, and a
  cancelled wrapper waits for active worker work before discarding state.
- Public codec input accepts exact `bytes` without copying and snapshots a
  `bytes` subclass from its raw immutable buffer. Mutable/general buffers are
  rejected by the codec; the established binary file writer continues to
  accept and snapshot buffer-protocol inputs.

### Security

- Unified decompression keeps strict per-chunk output bounds and never emits a
  byte beyond `max_decompressed_size`. Full stream integrity is established
  only after decoder `finish()` or complete async-iterator exhaustion.

### Compatibility

- The `GzipEncoder` and `GzipDecoder` surface is provisional during the 2.0
  alpha series. Established high-level asyncio callers require no API changes.
- Raw DEFLATE, AnyIO/Trio abstractions, indexed seeking, and ISA-L remain out
  of scope for this alpha.

## [1.11.0] - 2026-07-19

### Documentation

- New "Migrating from `gzip.open`" page: the exactly-three differences
  (`async with`, `async for`, `await` on reads/writes) with a before/after
  pair.
- New "Error handling" page documenting the exception taxonomy:
  `gzip.BadGzipFile` for corrupt data (normalized across engines), `OSError`
  for I/O failures, and a plain `OSError` — deliberately not `BadGzipFile`,
  and thus distinguishable by type — with a stable message prefix when
  `max_decompressed_size` is exceeded.
- New ADR recording the ISA-L (python-isal) evaluation and why it was not
  adopted, with revisit criteria.
- New "Gzip over S3 / fsspec" recipe for streaming via async `fileobj`s; the
  JSONL batching recipes and performance guide now use `iter_batches()`; new
  "When stdlib gzip is fine" section in the performance guide.

### Added

- `AsyncGzipTextFile.iter_batches(hint)`: first-class batched line iteration —
  `async for batch in f.iter_batches():` yields non-empty lists of complete
  lines, ending naturally at EOF. Implemented as a thin wrapper over the same
  internal drain as `readlines(hint)` so the two can never diverge; batching
  amortizes the per-line `await` of `async for line in f` (roughly 2x on
  line-dense files in the repo harness). The default hint is 1 MiB, chosen by
  interleaved min-of-N benchmark: throughput was flat from 256 KiB to ~1 MiB
  and slightly worse above 2 MiB. `hint` must be a positive integer,
  validated eagerly at the call.

- Using `with` or `for` on `AsyncGzipBinaryFile`/`AsyncGzipTextFile` now
  raises a corrective `TypeError` (e.g. "must be used with 'async with', not
  'with'") instead of the generic protocol errors, via `__enter__`/`__exit__`
  and `__iter__` stubs.

- `python -m aiogzip {inspect,verify} FILE`: a minimal command-line interface
  over the existing `inspect()`/`verify()` APIs. Human-readable output by
  default, `--json` for machine use (bytes fields hex-encoded); exit code 0
  on success, 1 for invalid or unreadable streams, 2 for usage errors.

- `EngineInfo` gained a `crc32` field reporting which engine backs the crc32
  selection (`"zlib-ng"` except on macOS or under `AIOGZIP_ENGINE=stdlib`,
  where it is `"stdlib-zlib"`). The field is defaulted so existing
  two-argument `EngineInfo(...)` construction keeps working.

### Changed

- Switched the git-hook runner from `pre-commit` to `prek`, a Rust drop-in
  replacement that reads the same `.pre-commit-config.yaml`. The `[dev]`
  extra now installs `prek` instead of `pre-commit`; reinstall hooks once
  per clone with `uv run prek install`. The `ruff` hook id was updated to
  its current name `ruff-check`.

## [1.10.2] - 2026-07-16

### Documentation

- Refreshed the benchmark tables and README performance summary from
  2026-07-16 Linux x86-64 reference runs at commit `ec931cd`, covering the
  line-splitting, LF-detection, and crc32 optimizations. The README
  comparison bullets now lead with the concurrency and accelerated-read
  results.

### Changed

- `crc32` now uses zlib-ng's SIMD implementation when the `aiogzip[fast]`
  extra is installed, except on macOS where Apple's hardware-accelerated
  stdlib zlib measured ~4x faster than zlib-ng (zlib-ng measured ~3.4x
  faster than stdlib on x86-64 Linux). CRC-32 output is fully specified and
  bit-identical across engines, so this affects only speed; the write path,
  streaming encoder, and inspection/verification all share the selection,
  and `AIOGZIP_ENGINE=stdlib` still forces stdlib everywhere.

- Batched text line splitting now uses C-level `str.splitlines(keepends=True)`
  when a cheap membership probe confirms the region contains none of the extra
  break characters `splitlines` recognizes (`\v`, `\f`, `\x1c`-`\x1e`, `\x85`,
  U+2028, U+2029), falling back to the keepends regex otherwise. Differentially
  verified against the regex splitter; `readlines()` batches measured ~30%
  faster and direct line iteration ~10-15% faster on LF-only fixtures, with
  no regression for CRLF-content or mixed input.
- The LF-only universal-newline fast path now probes for CR with an early-exit
  membership scan instead of a full `str.count()` pass (~16x cheaper on
  CR-free chunks), bringing bulk text reads on LF-only files to near parity
  with synchronous `gzip` under the stdlib engine. Mixed-newline tracking,
  translation, and chunk-boundary behavior are unchanged.

## [1.10.1] - 2026-07-13

### Changed

- Text `readlines()` now drains the reader's existing bounded line batches
  directly instead of awaiting `readline()` once per line. Hinted calls retain
  complete-line and text-position semantics while substantially reducing
  coroutine overhead for batch-oriented processing.
- Universal-newline text reads now recognize LF-only decoded chunks with one
  CR scan, avoiding repeated full-string CRLF/LF/CR counts while preserving
  mixed-newline tracking, translation, and chunk-boundary behavior.
- Comparative benchmarks now use deterministic data, identical compressed
  fixtures for reads, explicit compression level 6 for both writers, separate
  read/write timings, realistic size-scaled line workloads, and median results.
- JSON Lines benchmarks now isolate read-and-parse performance instead of
  folding unequal-default compression into the reported speedup.

### Documentation

- Corrected performance claims that previously described combined text
  read/write and JSON Lines timings as read-speed improvements. The README and
  performance guide now distinguish synchronous single-file overhead, async
  concurrency, and optional zlib-ng acceleration.
- Added a required before/after benchmark workflow for performance-sensitive
  changes, including engine-controlled runs and result comparison commands.

## [1.10.0] - 2026-07-13

### Added

- Added `aiogzip.open()` as the recommended typed package-level entry point.
  The existing `AsyncGzipFile()` factory remains fully supported and has
  identical behavior.
- Added asynchronous `aiogzip.read()` and `aiogzip.write()` helpers for small
  binary payloads that fit in memory.
- Added the immutable `EngineInfo` result and `engine_info()` diagnostic API,
  which report the default compression and active decompression engines.
- Added `aiogzip.inspect()` and `aiogzip.verify()` for complete gzip integrity
  scans that discard decompressed payload data, plus immutable
  `GzipMemberInfo`, `GzipInfo`, and `VerificationResult` result types.
- Added shared bounded-memory incremental gzip decoding internals with
  concatenated-member, metadata, CRC-32, `ISIZE`, and size-limit validation.
- Added `aiogzip.decompress_chunks()` for pull-driven, bounded-output gzip
  decompression from asynchronous byte iterables, including cumulative output
  limits and complete-stream integrity validation.
- Added `aiogzip.compress_chunks()` for pull-driven, bounded-output creation of
  one gzip member from asynchronous byte iterables, with existing compression,
  metadata, reproducibility, strict-size, and optional zlib-ng controls.
- Added a shared private incremental gzip encoder alongside the incremental
  decoder so iterable streaming uses the same header, trailer, engine,
  executor-offload, CRC-32, and `ISIZE` rules as file operations.

### Documentation

- Reorganized the README around installation and immediate text/binary
  quickstarts, with detailed operational behavior moved later.
- Added a migration guide for users of standard-library `gzip` and a focused
  recipes page covering JSON Lines, untrusted input, reproducible output,
  append mode, seeking, cancellation, and external async file objects.
- Added an async-iterable streaming guide covering backpressure, validation
  timing, untrusted-input limits, reproducible compression, cancellation,
  incomplete-output handling, direct pipelines, and early exit.

### Security

- Complete-stream decompression APIs share cumulative decompressed-size limits
  that cap every inflate call to the remaining allowance plus one byte.
  Iterable compression and decompression retain bounded codec/parser state and
  do not introduce producer tasks or unbounded queues.

### Maintenance

- Dependabot now preserves compatible lower bounds for pip requirements and
  limits uv updates to `uv.lock`, preventing grouped updates from dropping
  supported Python versions or rewriting build metadata. Ruff remains a
  manual paired update with its pre-commit hook revision.

### Packaging

- Switched the build backend from setuptools to `flit_core` so source builds
  keep working on Python 3.8 while adopting modern PEP 639 metadata. The
  project now publishes an SPDX `MIT` license expression and explicit license
  file without deprecated license classifiers or build warnings.

## [1.9.1] - 2026-07-09

### Fixed

- `max_decompressed_size` now bounds each inflate call to the remaining
  allowance plus one byte instead of checking only after zlib returned its full
  output. Highly compressible untrusted input can no longer allocate its entire
  expansion before the decompression-bomb guard raises `OSError`.
- A failed write of `flush()` output now marks the compressor stream broken.
  Follow-up writes are rejected and `close()` does not append a misleading
  final block or trailer to an already torn gzip member.
- Text writers now keep one incremental encoder across `write()` calls and
  finalize it before closing the gzip member. Stateful encodings such as
  UTF-16 and ISO-2022-JP no longer emit repeated BOMs or reset sequences when a
  document is written in multiple calls.
- Cancelling a read while decompression is running in the executor now marks
  that reader unusable. The worker thread may still advance its zlib state, so
  subsequent reads and seeks raise `OSError` instead of risking skipped or
  corrupted output; close the handle and reopen the gzip file to continue.
- Short writes from external `fileobj` sinks are now retried until every gzip
  header, compressed block, flush block, and trailer byte has been accepted.
  Zero-progress and invalid write counts raise `OSError` instead of silently
  producing a truncated or malformed archive.
- `chunk_size`, `compresslevel`, `max_decompressed_size`, and
  `max_rewind_cache_size` now reject floats, strings, and booleans immediately
  with `TypeError` instead of failing later inside slicing, file I/O, or zlib.

### Performance

- Binary and text `writelines()` now combine small inputs into bounded batches
  before encoding/compression, reducing coroutine and compressor-call overhead
  while preserving streaming behavior for large inputs and failing iterators.

### Maintenance

- The fast text-line refill path now has a narrow first-line helper and asserts
  that general pending consumption already happened in the two intentionally
  inlined hot paths, removing redundant pending-state handling without adding a
  per-line function call.
- The benchmark runner now executes each category three times by default and
  reports median durations with metrics from the closest real sample. Use
  `--repeat` to tune stability versus runtime. Removed an unused mypy override
  that produced a configuration warning on every source-only type check.

### Documentation

- Clarified that `max_decompressed_size` bounds individual inflate output and
  documented continuous incremental encoding for text writers.
- Documented bounded `writelines()` batching and strict integer-only tuning
  parameters.

## [1.9.0] - 2026-07-02

### Announced

- The 1.x line is the last to support Python 3.8 and 3.9 (both past
  end-of-life; together ~0.35% of downloads over the last 180 days).
  aiogzip 2.0 will require Python 3.11+. Older interpreters keep resolving
  the latest 1.x release via the `requires-python` metadata.

### Fixed

- A task cancelled during `open()` (e.g. mid header write) left the instance
  wedged — the handle leaked and every retry raised "File is already open".
  The open-failure cleanup now runs for `BaseException`, so a cancelled open
  is retryable exactly like a failed one, in both classes.
- Operations before `open()` now say "File not opened. Call await open() or
  use async with." — the old message only mentioned the context manager.
- `readline(limit)` with a limit below -1 corrupted the read position: the binary fast path could move the buffer offset backwards and re-serve already-consumed bytes, and the text path drove the buffer offset negative so subsequent reads returned empty strings. Any negative limit now means "no limit", matching `io.IOBase`.
- Reading a zero-byte file raised `BadGzipFile` ("truncated") where `gzip.open()` returns empty output. Truncation is now reported only when a gzip member actually started. Files that end mid-member still raise.
- `seek()`, `tell()`, `rewind()`, `readinto()` and `readinto1()` on a closed file now raise `ValueError` like `read()`/`peek()`; previously `seek()` silently succeeded.
- `flush()` on a writer whose stream was broken by a prior write failure now raises `OSError` instead of silently returning as if the data were flushed.
- Cancelling a `write()` while it awaits the offloaded zlib compress now marks the stream broken — the executor thread may still consume the input, so continuing to write could silently produce a torn member.
- `fileno()` no longer leaks an un-awaited coroutine (RuntimeWarning) when the underlying file's `fileno` is async.

### Added

- `AsyncGzipTextFile` file-API parity with the binary class: `mtime`, `isatty()`, `detach()`, `truncate()`; `seekable()` now delegates to the binary layer instead of returning a constant `True`.

### Packaging

- PyPI metadata now carries the MIT license classifier, Documentation and
  Changelog URLs, and keywords; sdists have deterministic contents via
  MANIFEST.in and include CHANGELOG.md/SECURITY.md. Publishing is gated on
  a test run and a tag-vs-version check.

### Documentation

- Corrected the text `seek()`/`tell()` docs: plain-offset seeks replay only
  the forward delta when possible (not always "from the start"), and
  `tell()` returns a plain offset at clean boundaries, a cookie otherwise.

## [1.8.0] - 2026-06-10

### Added

- Public `open()` method on `AsyncGzipBinaryFile` and `AsyncGzipTextFile` for the explicit try/finally lifecycle; `__aenter__` now delegates to it. Calling `open()` on an already-open file raises `ValueError`, and a closed instance cannot be reopened (matching io objects). A failed `open()` (e.g. a transient write error on an external `fileobj`) leaves the instance retryable instead of half-open.
- `__repr__` on both file classes showing the name, mode, and closed state. The repr is safe even on partially-constructed instances, so debuggers and locals-capturing traceback formatters get a usable string instead of `AttributeError`.
- Typing overloads on the `AsyncGzipFile` factory so the return type narrows to `AsyncGzipBinaryFile` or `AsyncGzipTextFile` from the mode literal.

### Fixed

- Text-mode forward `seek()` no longer corrupts decoder state when bytes were consumed directly from the public `buffer` accessor: the fast path now tracks the decoder's byte frontier and falls back to a full replay when the binary position has moved past it (previously `UnicodeDecodeError`, or silent corruption with error-tolerant encodings).
- `readinto()`/`readinto1()` accept any writable buffer, including those with itemsize > 1 such as `array.array`, filling them and returning byte counts exactly like stdlib gzip.
- `readinto()` fills its internal buffer before consuming, so a decompression error mid-request leaves the stream position and already-decoded data intact for salvage, matching `read()`.
- `readinto1()` and `read1()` repeat fills until at least one byte decodes, so a `0`/`b""` result now means EOF (a single fill can consume compressed input, e.g. the gzip header, without producing output); `while await f.readinto1(buf): ...` loops are safe.
- `peek()` on a closed file raises `ValueError("I/O operation on closed file.")` like the other read methods, and `readinto1()`'s writable-buffer `TypeError` names the right method.

### Performance

- `readinto()`/`readinto1()` write decompressed data straight into the caller's buffer instead of allocating an intermediate `bytes` object.
- Forward plain-offset text seeks replay only the delta from the current position instead of restarting decompression from byte 0 — including when decoded read-ahead is buffered, since the buffer is discarded by the seek anyway.
- Universal-newline detection counts terminators with windowed `str.count` instead of `replace()`-based scans, eliminating two chunk-sized string allocations per chunk on CRLF streams.

### Documentation

- Documented that text `tell()` cookies are bound to the handle that minted them, and added the resumable-processing recipe: checkpoint plain decompressed-byte offsets at line boundaries via the binary layer, then resume by seeking in text mode. `docs/api.md` summarizes and links to the canonical recipe in `docs/index.md`.

### Testing

- Hypothesis property-based parity suite against stdlib gzip: randomized multi-member archives are read through both libraries in lockstep across access patterns, and single-byte corruption must be detected identically — aiogzip may be stricter than stdlib only for reserved FLG-bit flips, which zlib rejects and stdlib's header parser ignores.

## [1.7.0] - 2026-06-01

### Added

- Optional `aiogzip[fast]` extra that installs [`zlib-ng`](https://pypi.org/project/zlib-ng/). When present, **decompression** automatically uses zlib-ng, which is faster (~1.6–2x on typical data) and produces byte-identical output to stdlib `zlib`. Set the environment variable `AIOGZIP_ENGINE=stdlib` to force stdlib regardless of what is installed. When the extra is not installed, aiogzip remains pure-Python and behaves exactly as before.
- `fast_compress=True` option on `AsyncGzipBinaryFile`, `AsyncGzipTextFile`, and the `AsyncGzipFile` factory to opt into zlib-ng for **compression** (~1.2–1.4x). Compression stays on stdlib `zlib` by default because zlib-ng's compressed output is not byte-identical — installing the extra alone does not change produced `.gz` bytes. If `fast_compress=True` is requested without zlib-ng installed, it warns once and falls back to stdlib. zlib-ng output remains valid gzip readable by any decompressor.

### Performance

- Line iteration in `AsyncGzipTextFile` (`async for` / `readline()`) is faster for the single-character newline modes (`None`, `"\n"`, `"\r"`): each decoded chunk's complete lines are bulk-split in one pass and served from a batch instead of scanned one at a time. ~1.3x for `async for` and ~1.16x for `readline()` loops; the batch is capped per refill so a large `chunk_size` does not increase peak memory unboundedly.

## [1.6.0] - 2026-05-28

### Changed

- The default `chunk_size` for `AsyncGzipBinaryFile` and `AsyncGzipTextFile` is now **256 KiB** (was 64 KiB). This improves bulk-read throughput (~1.3–1.6x) and lets CPU-bound `zlib` work offload to a thread by default, at the cost of more buffer memory per open file. Pass `chunk_size=64*1024` to restore the previous footprint.
- CI now runs on Windows and macOS in addition to Linux, and enforces a coverage floor. Fixed the mypy configuration for newer mypy releases.

### Performance

- Bulk `read(-1)` no longer copies decompressed output through an intermediate buffer, speeding up full-file reads (notably for compressible data).
- Text `read(size)` and long-line `readline()`/iteration are now O(n) instead of O(n^2) for large reads.

### Documentation

- Documented that an open file is not safe for concurrent use by multiple tasks (use one file object per task).
- Refreshed the performance guide for the new 256 KiB default and current benchmark numbers.

## [1.5.0] - 2026-04-23

### Added

- Add `max_rewind_cache_size` to `AsyncGzipBinaryFile` and `AsyncGzipTextFile`. Non-seekable read streams now retain at most 128 MiB of compressed input by default for backward-seek replay; pass a byte limit to tune the cap or `None` to preserve the previous unbounded cache behavior.

### Fixed

- Ensure `AsyncGzipTextFile.close()` does not finalize partially read decoder state. Closing after a partial multibyte read no longer raises `UnicodeDecodeError` or skips closing the underlying binary stream.
- Ensure `AsyncGzipBinaryFile.close()` still closes owned or `closefd=True` file objects when final compressor flush or trailer writes fail.
- Reject embedded NUL bytes in `original_filename`, which previously produced malformed gzip headers and unreadable archives.
- Reset `max_decompressed_size` accounting when a reader rewinds, so re-reading an otherwise under-cap archive after `seek(0)` no longer trips the cap.
- Treat file objects that report `seekable() == False` as non-seekable even if they expose a `seek()` method, using replay caching instead of calling a failing seek.

### Changed

- Keep underscore-prefixed implementation helpers out of the top-level `aiogzip.__all__`; import internals from `aiogzip._common`, `aiogzip._binary`, or `aiogzip._text` only for unsupported internal testing/debugging.
- Broaden `fileobj` constructor type annotations to accept read-only objects in read mode and write-only objects in write mode.
- Use `asyncio.get_running_loop()` for executor dispatch in zlib offload paths.

### Documentation

- Document bounded rewind-cache behavior for non-seekable streams and clarify the 128 MiB `chunk_size` cap.

### Tooling

- Run the Python 3.8 syntax-compatibility guard in CI, not just pre-commit.
- Run `twine check dist/*` in the publish workflow before uploading artifacts.

## [1.4.0] - 2026-04-16

### Added

- New `max_decompressed_size` keyword on `AsyncGzipBinaryFile` and `AsyncGzipTextFile`: when set, reads abort with `OSError` once the cumulative decompressed output exceeds the cap. Intended as a decompression-bomb guard for untrusted input.
- New `strict_size` keyword on `AsyncGzipBinaryFile` and `AsyncGzipTextFile`: when true, writes that would push the uncompressed member size past the gzip `ISIZE` field's 4 GiB limit raise `OSError` instead of producing a trailer with a silently-truncated size. Default remains false so spec-compliant wrapping (matching `gzip.open()`) is preserved.

### Fixed

- Detect truncated gzip streams. A member that ended before the decompressor consumed its trailer previously caused `read()` and `seek(0, SEEK_END)` to silently return the partial bytes already emitted. Both paths now raise `gzip.BadGzipFile`. **Behavior change:** callers that were (often unknowingly) relying on silent truncation will now see an exception — this is a data-integrity fix.
- Keep write accounting consistent after a failed underlying `write()`. `_crc`, `_input_size`, and `_position` now update only after the compressed bytes are durably handed to the file object, and the CRC accumulator is explicitly masked to 32 bits. A mid-write `OSError` marks the stream broken so follow-up writes refuse rather than silently producing a torn gzip member, and `close()` skips emitting a trailer that would lie about bytes never written.
- `_cleanup_failed_enter` now nulls `_file` in a `finally` block, so a raising close during setup-failure cleanup no longer leaves a reachable handle on the instance.
- Add an upper bound (128 MiB) to `_validate_chunk_size` and to `AsyncGzipBinaryFile.peek(size=…)`, so a caller passing an unsanitized integer cannot accidentally allocate gigabytes of buffer.

### Performance

- Offload `zlib` compress/decompress calls to the default executor when the input is ≥ 256 KiB. `zlib` releases the GIL internally, so multiple gzip streams on the same event loop now run their CPU work in parallel. The repo's concurrent-I/O benchmark improves ~4x; single-stream latency is unchanged within noise.

### Documentation

- README now describes append-mode multi-member semantics, backward-seek cost, the 4 GiB `ISIZE` caveat (and `strict_size`), and `max_decompressed_size` as a decompression-bomb guard.

### Tooling

- Add a `scripts/check_py38_compat.py` pre-commit hook that rejects PEP 585 generic subscripts (`tuple[...]`, `list[...]`, `PathLike[...]`, ...) and PEP 604 union operators in `src/`. `mypy` ≥ 1.15 no longer accepts `python_version = "3.8"`, so this grep-based check guards the library's declared Python 3.8+ support.
- `/release-prep` skill now refuses to run when the current branch has commits ahead of `origin/main` that are not yet merged, preventing silent exclusion of feature work from the release.

## [1.3.3] - 2026-04-14

### Added

- Add `/release-prep` and `/release-tag` Claude Code skills to streamline the release process.

## [1.3.2] - 2026-04-14

### Documentation

- Add JSONL performance tips to README, examples guide, and performance guide.
- Recommend `newline="\n"` and larger `chunk_size` for efficient gzipped JSONL reads.

## [1.3.1] - 2026-04-01

### Performance

- Replace character-by-character Python loop in text newline decoding with C-speed string operations (`str.find`, `in`, `str.replace`), with a fast path that skips translation entirely when no `\r` is present.
- Eliminate per-line string slice copies in `readline()` and `async for` iteration by searching directly in the text buffer with an offset instead of creating a slice copy.
- Track already-scanned buffer positions in `readline()` / `__anext__()` to avoid O(n²) re-scanning when lines span multiple chunks.
- Dedicated `read(-1)` fast path that bypasses per-chunk buffer append/consume overhead, performing a single binary read and decode instead.
- Use `memoryview` for zero-copy buffer slicing in binary `read()`, `read1()`, and `readline()`, eliminating an intermediate `bytearray` allocation per call.
- Add binary `readline()` fast path for the common case where the line fits in the current buffer, avoiding list allocation and `b"".join()`.
- Add binary `read(size)` early exit when the buffer already satisfies the request.
- Make text `_capture_buffer_origin()` synchronous by accessing binary position directly, eliminating coroutine creation overhead per chunk.
- Inline small helper methods (`_buffered_text_len`, `_capture_buffer_origin`, `_finalize_pending_newline_state`, `_at_stream_eof`) in hot paths to eliminate method call overhead.
- Pre-compute `_universal_newlines` flag at init to replace per-chunk set membership tests.
- Defer text buffer compaction until dead space exceeds a threshold, matching the binary layer's strategy.
- Inline `isinstance` check in binary `write()` for the common `bytes` input case, skipping static method dispatch.
- Cache class-attribute and instance-attribute lookups as locals in tight loops.

## [1.3.0] - 2026-03-09

### Fixed

- Make `AsyncGzipTextFile.tell()` cookies unique per call to avoid collisions that could restore the wrong text position when using `seek(cookie)`.
- Align binary `read1()` and `readinto1()` with `gzip.GzipFile`, including zero-length requests that must not trigger underlying reads.
- Add read-mode binary `seek(..., SEEK_END)` support to match `gzip.GzipFile`.
- Support backward seeks on non-seekable binary `fileobj` inputs by replaying cached compressed input when a rewind is needed.
- Clean up internally opened resources when `AsyncGzipBinaryFile.__aenter__()` or `AsyncGzipTextFile.__aenter__()` fails partway through setup.
- Validate that gzip header `mtime` values fit in the 32-bit field before opening the stream.
- Make text-mode newline tracking match stdlib behavior by reporting observed newline types and preserving that state across `seek(tell())` round trips.
- Rework text `seek()` / `tell()` handling to use self-contained cookies plus stdlib-compatible plain positions, fixing multibyte, translated-newline, and exact-EOF edge cases without retaining per-cookie cache state indefinitely.
- Fall back to `fileobj.name` for `.name` when no explicit filename was provided, matching `gzip.GzipFile`.

### Documentation

- Clarify that text `tell()` values are opaque cookies intended only for `seek(cookie)` on the same open stream.

### Changed

- Narrow GitHub Actions write permissions so only the coverage-comment job gets elevated access.
- Ignore local `mise.toml` tool configuration files in git status.

### Refactor

- Split the test suite into focused modules for factory, binary, text, file-object, lifecycle, interop, regression, and performance coverage.
- Add contributor guidance to run `uv run pre-commit run --all-files` before committing so formatting and type-check issues are caught locally.

## [1.2.2] - 2026-02-11

### Added

- Add Python 3.14 support metadata: include the `Programming Language :: Python :: 3.14` classifier and expand the documented support badge to `3.8-3.14`.

### Changed

- Expand CI test matrix to include Python 3.14.
- Bump `aiogzip.__version__` to `1.2.2` to align source version metadata with the new release tag.

## [1.2.1] - 2026-02-11

### Fixed

- Restore `project.license` to table form (`{ text = "MIT" }`) for compatibility with older setuptools used in Python 3.8 editable-install CI jobs.

## [1.2.0] - 2026-02-10

### Fixed

- Reject invalid `newline` values in `AsyncGzipTextFile` (e.g., `newline="bad"`) with `ValueError`, matching stdlib behavior.
- Align `fileobj` close semantics with `gzip.GzipFile`: default `closefd=False` for caller-provided `fileobj`, while preserving close-on-exit for internally opened filenames.
- Validate `AsyncGzipFile(mode=...)` type early and raise a consistent `TypeError` for non-string modes.
- In binary factory modes, reject text-only kwargs (`encoding`, `errors`, `newline`) when non-`None`, and ignore them when explicitly `None`.
- Accept `encoding=None` and `errors=None` in text mode and normalize to defaults (`utf-8`, `strict`).
- Ignore `compresslevel` validation in read modes, matching `gzip.open`.
- Allow `compresslevel=-1` (zlib default) in write modes; keep validation for values outside `[-1, 9]`.
- Support text `seek(0, SEEK_CUR)` and `seek(0, SEEK_END)`, while rejecting nonzero relative text seeks with `io.UnsupportedOperation` like stdlib.
- Prevent silent data corruption when seeking to evicted text cookies by raising `OSError` for uncached nonzero cookies.
- Make `peek(0)` behave as a real peek and fix a bug where `peek()` could incorrectly return empty bytes before EOF.
- Raise `gzip.BadGzipFile` (instead of generic `OSError`) for gzip decompression/finalization errors.
- Ignore trailing zero padding between/after gzip members while continuing to read valid member payloads.

### Added

- Regression tests for all compatibility and correctness fixes listed above, including:
  - text newline validation
  - binary/text `fileobj` default close behavior
  - factory mode-type validation
  - binary factory text-kwarg handling (`None` and non-`None`)
  - text-mode `encoding=None` / `errors=None`
  - read/write `compresslevel` semantics
  - text `seek` CUR/END support and nonzero relative seek errors
  - uncached text-cookie seek failure behavior
  - `peek(0)` and non-empty pre-EOF `peek()` behavior
  - `BadGzipFile` exception type for corrupted streams
- Added `ty` as an additional static type checker in development tooling and CI, alongside existing `mypy` checks.
- Binary parity additions:
  - `closed` and `mtime` properties on `AsyncGzipBinaryFile`
  - `readline`, `readlines`, and `writelines` for binary streams
  - `isatty`, `detach`, and `truncate` methods for binary compatibility
  - async line iteration support for binary reads (`__aiter__` / `__anext__`)
- Text parity additions:
  - `encoding`, `errors`, `newlines`, and `buffer` properties on `AsyncGzipTextFile`
- New compatibility smoke tests for top-level exports and `__all__` stability.
- New micro-benchmark case for binary long-line `readline` under tiny chunk sizes.

### Changed

- Optimized binary `readline` internals to avoid repeated full-buffer copies in long-line/small-chunk scenarios.

### Refactor

- Split the core implementation into focused internal modules:
  - `aiogzip._common` (shared constants/helpers/protocols)
  - `aiogzip._binary` (`AsyncGzipBinaryFile`)
  - `aiogzip._text` (`AsyncGzipTextFile`)
- Kept `aiogzip.__init__` as the public API facade and explicit re-export surface.
- Removed unused internal text state and stale constants no longer used by the implementation.
- Added explicit internal export list (`__all__`) for `aiogzip._common`.

### Documentation

- Updated contributor docs with the new internal module layout and public API facade guidance.
- Clarified public-vs-internal module boundaries in the API reference docs.

## [1.1.0] - 2025-11-25

### Added

- `readlines()` method for `AsyncGzipTextFile` for efficient bulk line reading.
- `writelines()` method for `AsyncGzipTextFile` for efficient bulk line writing.
- `name` property on both `AsyncGzipBinaryFile` and `AsyncGzipTextFile` returning the underlying filename.
- `BUFFER_COMPACTION_THRESHOLD` class constant for configurable buffer management.
- `MAX_COOKIE_CACHE_SIZE` class constant with automatic eviction to prevent unbounded memory growth.
- Made `AsyncGzipBinaryFileProtocol` and `AsyncGzipTextFileProtocol` `@runtime_checkable` for duck-typing support.
- 15 new tests in `TestAdditionalCoverage` class covering edge cases and new features.

### Changed

- Added `__slots__` to `AsyncGzipBinaryFile` and `AsyncGzipTextFile` for improved memory efficiency.
- Refactored `readline()` control flow for improved clarity and maintainability.
- Switched CI coverage reporting to py-cov-action/python-coverage-comment-action.
- Test count increased from 209 to 253 tests.
- Coverage improved from 85.13% to 87.92%.

## [1.0.0] - 2025-11-19

### Added

- Comprehensive test coverage for error conditions and edge cases in `tests/test_edge_cases_and_errors.py`.
- `pre-commit` configuration with `ruff` and `mypy` for code quality enforcement.
- Initial MkDocs documentation structure and configuration.
- Ability to set gzip header `mtime` and original filename metadata for deterministic archives.
- Async wrappers for `seek`, `tell`, `peek`, `readinto`, and `fileno` to improve drop-in compatibility with `gzip.GzipFile`.

### Changed

- Updated `pyproject.toml` with development dependencies and tooling configurations.

### Fixed

- Resolved import sorting and formatting issues across the project with Ruff v0.14.5.

### Refactor

- Modernized `AsyncGzipTextFile` to use `codecs.getincrementaldecoder` for improved memory efficiency and simplified text decoding logic.
- Removed obsolete manual buffering (`_pending_bytes`, `_text_data`, `_line_buffer`) in `AsyncGzipTextFile`, in favor of a unified `_text_buffer`.
- Simplified `read`, `readline`, and iteration logic in `AsyncGzipTextFile`.
- Cleaned up `tests/test_aiogzip.py` by removing assertions for obsolete internal state attributes.

### Performance

- Optimized `AsyncGzipBinaryFile` buffer handling by replacing `bytearray` deletion with an offset pointer to avoid excessive data movement during read operations.

## [0.4] - 2025-11-14

### Fixed

- Support gzip-compatible mode strings (e.g., `xb`, `rb+`, `xt`, `rt+`) while rejecting only invalid binary/text combinations
- Treat `newline=''` the same as CPython by keeping CRLF pairs intact when they cross chunk boundaries
- Allow arbitrary codec error handlers (e.g., `surrogatepass`, user-registered handlers) in text mode instead of rejecting unknown values
- Accept `bytes`/`Path` filenames in `AsyncGzipTextFile` by avoiding accidental stringification and add regression tests
- Restore `readline(limit)` parity with `gzip.open` by supporting the optional limit argument and buffering leftovers correctly
- Allow `AsyncGzipBinaryFile.write()` to consume any bytes-like object (bytearray/memoryview/etc.) and emit clearer `TypeError`s for unsupported inputs
- Fix `read(0)` to return empty string without draining internal buffer, conforming to TextIOBase contract
- Fix CRLF sequences split across chunk boundaries causing duplicate newlines (was converting `\r\n` to `\n\n`)
- Fix line iteration (`__anext__`) to respect newline mode parameter (`\r`, `\n`, `\r\n`, universal)
- Fix `readline()` to respect newline mode parameter, ensuring consistent behavior with iteration
- Fix Python 3.8 compatibility by using `Tuple` instead of `tuple` in type hints (PEP 585 syntax not supported in 3.8)

### Added

- Tests for exclusive-create and read/write-plus modes, newline='' boundary handling, and custom error handlers
- Tests for bytes-path support, buffer-protocol writes, and `readline(limit)` semantics
- Comprehensive test coverage improvements: 113 → 162 tests (+49 tests)
- Test coverage increased from 84.13% to 88.47%
- Tests for exception handling edge cases (unexpected errors in compression/decompression/flush)
- Tests for Unicode boundary detection (multibyte character splits across chunks)
- Tests for multi-member gzip archives (empty members, many members, partial reads)
- Tests for async flush/close on custom file objects
- Tests for unusual encodings (shift_jis, iso-8859-1, cp1252, UTF-16/32)
- Tests for closed file operations and iteration edge cases
- Tests documenting and verifying newline handling fixes

### Changed

- Refresh README developer instructions to highlight `uv sync` / `uv run pytest` workflow and correct import examples

## [0.3] - 2025-10-21

- Fix handling of negative `size` values so reads return the full remaining payload in both binary and text modes.
- Make `AsyncGzipTextFile.write()` report the number of characters written instead of encoded byte counts.
- Normalize iteration errors from `AsyncGzipBinaryFile` to `TypeError`, matching the standard file API.
- Declare project metadata dynamically via `aiogzip.__version__`, add explicit license info, and tidy packaging configuration.

[Unreleased]: https://github.com/geoff-davis/aiogzip/compare/v2.1.0...HEAD
[2.1.0]: https://github.com/geoff-davis/aiogzip/compare/v2.1.0rc1...v2.1.0
[2.1.0rc1]: https://github.com/geoff-davis/aiogzip/compare/v2.0.3...v2.1.0rc1
[2.0.0]: https://github.com/geoff-davis/aiogzip/compare/v2.0.0rc2...v2.0.0
[2.0.0rc2]: https://github.com/geoff-davis/aiogzip/compare/v2.0.0rc1...v2.0.0rc2
[2.0.0rc1]: https://github.com/geoff-davis/aiogzip/compare/v2.0.0b2...v2.0.0rc1
[2.0.0b2]: https://github.com/geoff-davis/aiogzip/compare/v2.0.0b1...v2.0.0b2
[2.0.0b1]: https://github.com/geoff-davis/aiogzip/compare/v2.0.0a4...v2.0.0b1
[2.0.0a4]: https://github.com/geoff-davis/aiogzip/compare/v2.0.0a3...v2.0.0a4
[2.0.0a3]: https://github.com/geoff-davis/aiogzip/compare/v2.0.0a2...v2.0.0a3
[2.0.0a2]: https://github.com/geoff-davis/aiogzip/compare/v2.0.0a1...v2.0.0a2
[2.0.0a1]: https://github.com/geoff-davis/aiogzip/compare/v1.11.0...v2.0.0a1
