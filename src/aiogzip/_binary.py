"""Binary gzip stream implementation."""

import asyncio
import gzip
import io
import operator
import os
import warnings
from enum import Enum, auto
from pathlib import Path
from typing import (
    Any,
    AsyncIterator,
    Awaitable,
    Callable,
    Generator,
    Iterable,
    List,
    NoReturn,
    Optional,
    Self,
    Tuple,
    Union,
    cast,
)

import aiofiles

from . import _engine
from ._codec_async import (
    _DECODE_OFFLOAD_THRESHOLD,
    _INLINE_READ_BYTES_CHECKPOINT,
    _INLINE_READ_CHUNKS_CHECKPOINT,
    _INLINE_WRITE_BYTES_CHECKPOINT,
    _INLINE_WRITES_CHECKPOINT,
    _ZLIB_OFFLOAD_THRESHOLD,
    _cooperative_checkpoint,
    _drive_operation,
    _settle_before_cancel,
    _WriteBudget,
)
from ._common import (
    _DEFAULT_BATCH_HINT,
    _MAX_CHUNK_SIZE,
    WithAsyncRead,
    WithAsyncReadWrite,
    WithAsyncWrite,
    _check_can_open,
    _closes_handle,
    _explain_sync_result,
    _Filename,
    _format_file_repr,
    _normalize_mtime,
    _note_source,
    _parse_mode_tokens,
    _sync_result_message,
    _type_name,
    _validate_bool,
    _validate_chunk_size,
    _validate_compresslevel,
    _validate_filename,
    _validate_optional_bool,
    _validate_optional_positive_int,
    _validate_original_filename,
    _WithAsyncBinaryWrite,
)
from ._opening import (
    _acquire_path,
    _initial_call,
    _initial_seekable,
    _submit_native,
    _write_initial_header,
)
from ._source_io import _is_native_source, _NativeSourceCall, _source_position
from .codec import GzipDecoder, GzipEncoder, _AsyncDrivableOperation


def _decompression_error_message(error: gzip.BadGzipFile) -> str:
    """Preserve the file API's error prefix around richer codec context."""
    detail = str(error)
    if detail.startswith("CRC check failed"):
        detail = f"incorrect data check ({detail})"
    elif detail.startswith("ISIZE check failed"):
        detail = f"incorrect length check ({detail})"
    elif "ended before" in detail and "truncated" not in detail:
        detail = f"truncated or incomplete stream ({detail})"
    return f"Error decompressing gzip data: {detail}"


def _observer_failure_outcome(
    primary: BaseException, observer_error: BaseException
) -> BaseException:
    """Choose what to raise when cleanup failed and a text observer also failed.

    The observer never reorders cleanup errors: it becomes a note on the error
    cleanup selected, unless it is an interrupt or cancellation and that error
    is ordinary.
    """
    if isinstance(primary, Exception) and not isinstance(observer_error, Exception):
        return observer_error
    primary.add_note(f"A text observer also failed: {observer_error!r}")
    return primary


class _ReadHealth(Enum):
    """Binary reader health, orthogonal to EOF, closure and active calls.

    VALIDATION_SALVAGE follows a reported integrity failure: decoded bytes
    remain readable as recovery data, then reads fail terminally. BROKEN is
    terminal until a successful rewind or reopen.
    """

    HEALTHY = auto()
    VALIDATION_SALVAGE = auto()
    BROKEN = auto()


# Module aliases keep hot read guards to one identity check on a global.
_HEALTHY = _ReadHealth.HEALTHY
_VALIDATION_SALVAGE = _ReadHealth.VALIDATION_SALVAGE
_BROKEN = _ReadHealth.BROKEN


class ConcurrentOperationError(OSError):
    """Raised when overlapping operations use one file handle concurrently.

    Await the operation that already owns the handle before retrying the
    rejected call. One file handle is intentionally single-task-owned.
    """


class _BinaryReadReservation:
    """Pair one binary read reservation structurally across every exit path."""

    __slots__ = ("_file", "_recover_broken")

    def __init__(
        self,
        file: "AsyncGzipBinaryFile",
        *,
        recover_broken: bool,
    ) -> None:
        self._file = file
        self._recover_broken = recover_broken

    def __enter__(self) -> None:
        file = self._file
        file._check_read_call_available()
        if not self._recover_broken:
            file._check_read_usable(allow_buffered=True)
        file._read_call_active = True

    def __exit__(self, *exc_info: object) -> None:
        self._file._finish_read_call()


class _BinaryWriteReservation:
    """Pair one binary write reservation structurally across every exit path."""

    __slots__ = ("_file",)

    def __init__(self, file: "AsyncGzipBinaryFile") -> None:
        self._file = file

    def __enter__(self) -> GzipEncoder:
        file = self._file
        file._check_write_call_available()
        encoder = file._encoder
        if encoder is None:
            raise RuntimeError("gzip writer encoder is not initialized")
        file._write_call_active = True
        return encoder

    def __exit__(self, *exc_info: object) -> None:
        file = self._file
        encoder = file._encoder
        if encoder is not None:
            file._finish_write_call(encoder)
            return
        # Defensive lifecycle corruption must still release ownership; the old
        # encoder-None branch silently wedged every later writer operation.
        file._write_call_active = False
        if file._active_call_waiter is not None:
            file._notify_active_call_finished()


class AsyncGzipBinaryFile:
    """
    An asynchronous gzip file reader/writer for binary data.

    This class provides async gzip compression/decompression for binary data.
    Its API is modeled after gzip.open() in binary mode, but it is not a
    drop-in replacement: methods that perform I/O are coroutines and must be
    awaited.

    Features:

    - Full compatibility with gzip.open() file format
    - Binary mode only (no text encoding/decoding)
    - Async context manager support
    - Configurable chunk size for performance tuning

    Basic usage:

    ```python
    # Write binary data
    async with AsyncGzipBinaryFile("data.gz", "wb") as f:
        await f.write(b"Hello, World!")

    # Read binary data
    async with AsyncGzipBinaryFile("data.gz", "rb") as f:
        data = await f.read()  # Returns bytes

    # Imperative lifecycle when `async with` is impractical
    f = AsyncGzipBinaryFile("data.gz", "rb")
    await f.open()
    try:
        data = await f.read()
    finally:
        await f.close()
    ```

    Interoperability with gzip.open():

    ```python
    # Files created by AsyncGzipBinaryFile can be read by gzip.open()
    async with AsyncGzipBinaryFile("data.gz", "wb") as f:
        await f.write(b"data")

    with gzip.open("data.gz", "rb") as f:
        data = f.read()
    ```

    Constructing a handle checks its arguments and opens nothing; the file
    is opened by ``async with`` or ``await f.open()``. Pass every argument
    after ``mode`` by keyword. Each parameter is described in full under
    "Parameters" in the API reference.

    Args:
        filename: Path of the gzip file, as ``str``, ``bytes`` or
            ``os.PathLike``, or ``None`` when ``fileobj`` is given. With a
            ``fileobj`` the path is not opened; it supplies ``name`` and, on
            a writer, the name stored in the gzip header. Raises
            ``ValueError`` if it is the empty string or if it and
            ``fileobj`` are both ``None``, and ``TypeError`` for any other
            type.
        mode: One of ``r``, ``w``, ``x`` or ``a``, with an optional ``b``.
            The default is ``"rb"``. A ``t`` raises ``ValueError``; use
            ``open()`` or ``AsyncGzipTextFile`` for text. A ``+`` is
            accepted but does not make the handle both readable and
            writable. Raises ``TypeError`` if it is not a string and
            ``ValueError`` if it is not a valid mode.
        chunk_size: Reading: the number of compressed bytes requested from
            the file or ``fileobj`` in each read. Writing: the batch size of
            ``writelines()``. From 1 to 134217728 (128 MiB); the default is
            262144 (256 KiB). It is not a memory limit. Raises ``TypeError``
            if it is not an ``int`` and ``ValueError`` if it is out of
            range.
        compresslevel: Writing only. The compression level, from ``-1`` to
            ``9``; the default is ``6``. Raises ``TypeError`` if it is not
            an ``int`` and ``ValueError`` if it is out of range. A reader
            checks it when the handle is constructed, then ignores it.
        mtime: Writing only. The timestamp stored in the gzip header, in
            seconds since the epoch, from ``0`` to ``4294967295``. A
            ``float`` is truncated to an integer before the range check.
            The default, ``None``, stores the current time when the handle
            is opened. Raises ``TypeError`` if it is not an ``int`` or
            ``float`` and ``ValueError`` if it is negative, infinite, NaN or
            too large.
        original_filename: Writing only. The name stored in the gzip header,
            as ``str`` or ``bytes``. The default, ``None``, takes the name
            from ``filename``; ``""`` stores no name. Only the final path
            component is stored, with a trailing ``.gz`` removed. Raises
            ``TypeError`` if it is not ``str`` or ``bytes`` and
            ``ValueError`` if it contains a NUL.
        fileobj: An already-open asynchronous file object to use in place
            of a path. A reader needs ``async read(size)`` and a writer
            needs ``async write(data)``. The default is ``None``.
        closefd: Whether closing the handle also closes ``fileobj``.
            ``True`` closes it; ``None`` (the default) and ``False`` leave
            it open. It has no effect on a file that the handle opened from
            a path, which is always closed with the handle. Raises
            ``TypeError`` for any value other than ``True``, ``False`` or
            ``None``.
        max_decompressed_size: Reading only. The largest number of
            decompressed bytes the reader will produce in one pass through
            the stream; crossing it raises ``OSError`` from the read. A
            positive integer; the default, ``None``, sets no limit. Raises
            ``TypeError`` if it is not an ``int`` or ``None`` and
            ``ValueError`` if it is below 1.
        max_rewind_cache_size: Reading only, when the source cannot seek.
            The largest number of compressed bytes kept so that the reader
            can ``seek()`` backward. A positive integer; the default is
            134217728 (128 MiB), and ``None`` sets no limit. Past the limit
            the cache is discarded and a backward ``seek()`` raises
            ``OSError``. Raises ``TypeError`` if it is not an ``int`` or
            ``None`` and ``ValueError`` if it is below 1.
        strict_size: Writing only. With ``True``, a write that would take
            the gzip member past 4294967295 bytes raises ``OSError``. With
            ``False`` (the default), the size stored in the trailer wraps.
            Raises ``TypeError`` for any value other than ``True`` or
            ``False``.
        fast_compress: Writing only. With ``True``, the writer compresses
            with zlib-ng if the ``aiogzip[fast]`` extra is installed and
            ``AIOGZIP_ENGINE=stdlib`` has not disabled it; otherwise it warns
            (``UserWarning``) and uses zlib. The default is ``False``. Raises ``TypeError`` for any value other than
            ``True`` or ``False``.
        max_members: Reading only. The largest number of gzip members the
            reader will accept in one pass through the stream; input that
            continues after that many raises ``OSError`` from the read. A
            positive integer; the default, ``None``, sets no limit. Raises
            ``TypeError`` if it is not an ``int`` or ``None`` and
            ``ValueError`` if it is below 1.
    """

    __slots__ = (
        "_filename",
        "_mode",
        "_leak_owner",
        "_leak_label",
        "_inline_read_in_mark",
        "_inline_read_out_mark",
        "_inline_read_chunks",
        "_mode_op",
        "_mode_plus",
        "_writing_mode",
        "_chunk_size",
        "_compresslevel",
        "_header_mtime",
        "_header_filename_override",
        "_external_file",
        "_closefd",
        "_file_mode",
        "_file",
        "_encoder",
        "_decoder",
        "_buffer",
        "_buffer_offset",
        "_is_closed",
        "_opening",
        "_eof",
        "_owns_file",
        "_position",
        "_mtime",
        "_decoder_header_generation",
        "_compressed_cache",
        "_source_work",
        "_source_native_call",
        "_source_owner",
        "_source_abort_requested",
        "_read_aborts",
        "_pending_compressed_chunk",
        "_replay_offset",
        "_cache_rewindable_reads",
        "_underlying_seekable",
        "_max_rewind_cache_size",
        "_write_broken",
        "_write_call_active",
        "_read_call_active",
        "_salvage_read_call",
        "_recovery_read_call",
        "_write_call",
        "_active_call_waiter",
        "_close_lock",
        "_closed_observer",
        "_read_poison_observer",
        "_read_health",
        "_max_decompressed_size",
        "_max_members",
        "_strict_size",
        "_fast_compress",
    )

    # 256 KiB balances bulk-read throughput against per-file memory. Below it
    # (e.g. the former 64 KiB) read-all throughput drops ~35-60% on large
    # files from per-chunk overhead. Larger sizes give little extra while
    # costing proportionally more memory per open file. File reads already
    # yield during asynchronous I/O, so decoder executor offload is reserved
    # for larger accepted inputs. Callers can still pass any chunk_size
    # explicitly.
    DEFAULT_CHUNK_SIZE = 256 * 1024  # 256 KiB
    # When the read buffer's head offset crosses this, drop the consumed
    # prefix so the bytearray does not grow unbounded while reads march
    # forward. Matches DEFAULT_CHUNK_SIZE so a full typical chunk fits.
    BUFFER_COMPACTION_THRESHOLD = 256 * 1024
    # Reusable zero-chunk size for write-mode forward seek() filler.
    _SEEK_ZERO_CHUNK_SIZE = 1024
    # Default bytes-per-batch for iter_batches(); shared with the text handle,
    # which counts characters.
    DEFAULT_BATCH_HINT = _DEFAULT_BATCH_HINT

    def __init__(
        self,
        filename: _Filename,
        mode: str = "rb",
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        compresslevel: int = 6,
        mtime: Optional[Union[int, float]] = None,
        original_filename: Optional[Union[str, bytes]] = None,
        fileobj: Optional[
            Union[
                WithAsyncRead,
                WithAsyncWrite,
                WithAsyncReadWrite,
                _WithAsyncBinaryWrite,
            ]
        ] = None,
        closefd: Optional[bool] = None,
        max_decompressed_size: Optional[int] = None,
        max_rewind_cache_size: Optional[int] = _MAX_CHUNK_SIZE,
        strict_size: bool = False,
        fast_compress: bool = False,
        max_members: Optional[int] = None,
    ) -> None:
        validated_closefd = _validate_optional_bool(closefd, "closefd")
        validated_strict_size = _validate_bool(strict_size, "strict_size")
        validated_fast_compress = _validate_bool(fast_compress, "fast_compress")

        # Validate inputs using shared validation functions
        _validate_filename(filename, fileobj)
        _validate_chunk_size(chunk_size)
        _validate_optional_positive_int(max_decompressed_size, "max_decompressed_size")
        _validate_optional_positive_int(max_rewind_cache_size, "max_rewind_cache_size")
        _validate_optional_positive_int(max_members, "max_members")

        # Validate mode and derive file characteristics
        mode_op, saw_b, saw_t, plus = _parse_mode_tokens(mode)
        if saw_t:
            raise ValueError("Binary mode cannot include text ('t')")
        # _parse_mode_tokens guarantees mode_op is one of r/w/a/x here.

        self._filename = filename
        # What __del__ reports, as plain strings built when the file opens: the
        # class name and mode (a text handle puts its own here), and the file.
        self._leak_owner: Tuple[str, str] = ("", "")
        self._leak_label = ""
        # Where the decoder's totals stood when a read last yielded for
        # fairness, and the chunks taken since from a source that may not yield.
        self._inline_read_in_mark = 0
        self._inline_read_out_mark = 0
        self._inline_read_chunks = 0
        # The normalized form, whatever order or defaults the caller used.
        self._mode = f"{mode_op}b{'+' if plus else ''}"
        self._mode_op = mode_op
        self._mode_plus = plus
        self._writing_mode = mode_op in {"w", "a", "x"}
        _validate_compresslevel(compresslevel)
        self._fast_compress = validated_fast_compress
        if (
            self._writing_mode
            and self._fast_compress
            and not _engine.have_fast_engine()
        ):
            _engine.warn_fast_compress_fallback()
        self._chunk_size = chunk_size
        self._compresslevel = compresslevel
        self._header_mtime = _normalize_mtime(mtime)
        self._header_filename_override = _validate_original_filename(original_filename)
        self._external_file = fileobj
        self._closefd = (
            validated_closefd if validated_closefd is not None else fileobj is None
        )

        # Determine the underlying file mode based on gzip mode
        file_mode_suffix = "b"
        self._file_mode = f"{mode_op}{file_mode_suffix}"
        if plus:
            self._file_mode += "+"

        self._file: Any = None
        self._encoder: Optional[GzipEncoder] = None
        self._decoder: Optional[GzipDecoder] = None
        self._buffer = bytearray()  # Use bytearray for efficient buffer growth
        self._buffer_offset: int = 0  # Offset to the start of valid data in _buffer
        self._opening = False
        self._is_closed: bool = False
        self._eof: bool = False
        self._owns_file: bool = False
        self._position: int = 0
        self._mtime: Optional[int] = None
        self._decoder_header_generation: int = 0
        self._compressed_cache = bytearray()
        self._source_work: Optional[asyncio.Future[Any]] = None
        self._source_native_call: Optional[_NativeSourceCall] = None
        self._source_owner: Optional[asyncio.Task[Any]] = None
        self._source_abort_requested = False
        self._read_aborts = 0
        self._pending_compressed_chunk: Optional[bytes] = None
        self._replay_offset: Optional[int] = None
        self._cache_rewindable_reads: bool = False
        self._underlying_seekable: bool = True
        self._max_rewind_cache_size: Optional[int] = max_rewind_cache_size
        self._write_broken: bool = False
        self._write_call_active: bool = False
        self._read_call_active: bool = False
        self._salvage_read_call = _BinaryReadReservation(
            self,
            recover_broken=False,
        )
        self._recovery_read_call = _BinaryReadReservation(
            self,
            recover_broken=True,
        )
        self._write_call = _BinaryWriteReservation(self)
        self._active_call_waiter: Optional[asyncio.Future[None]] = None
        self._close_lock = asyncio.Lock()
        self._closed_observer: Optional[Callable[[], None]] = None
        self._read_poison_observer: Optional[Callable[[bool], None]] = None
        self._read_health: _ReadHealth
        self._reset_read_health()
        self._max_decompressed_size: Optional[int] = max_decompressed_size
        self._max_members: Optional[int] = max_members
        self._strict_size = validated_strict_size

    async def open(self) -> "AsyncGzipBinaryFile":
        """Open the file for I/O and return ``self``.

        This performs the same initialization as entering the async context
        manager, for callers who prefer an explicit try/finally over ``async
        with``::

            f = AsyncGzipBinaryFile("data.gz", "rb")
            await f.open()
            try:
                data = await f.read()
            finally:
                await f.close()

        Raises:
            ValueError: if the file is already open, or has already been closed
                (a closed instance cannot be reopened, matching io objects).
        """
        if self._opening:
            raise ConcurrentOperationError("open() is already in progress")
        _check_can_open(self._is_closed, self._file is not None)
        self._opening = True
        resource = None
        owns_file = False
        encoder = None
        decoder = None
        try:
            if self._external_file is not None:
                resource = cast(Any, self._external_file)
                owns_file = False
            else:
                # __init__'s _validate_filename guarantees a filename exists
                # whenever no fileobj was given; assert keeps the narrowing.
                assert self._filename is not None
                resource = await _acquire_path(
                    self._filename, self._file_mode, aiofiles.open
                )
                owns_file = True

            # Initialize compression/decompression engine based on mode
            if self._writing_mode:
                header_filename = self._header_filename_override
                if header_filename is None and self._filename is not None:
                    header_filename = os.fspath(self._filename)

                # __init__ has already warned if fast compression was asked
                # for and zlib-ng is unavailable. The encoder would warn
                # again, so in that case it is asked for what the fallback
                # gives anyway: stdlib zlib. Nothing ambient silences the
                # warning (see _engine.warn_fast_compress_fallback).
                encoder = GzipEncoder(
                    compresslevel=self._compresslevel,
                    mtime=self._header_mtime,
                    original_filename=header_filename,
                    fast_compress=(self._fast_compress and _engine.have_fast_engine()),
                    strict_size=self._strict_size,
                    output_chunk_size=max(self._chunk_size, self.DEFAULT_CHUNK_SIZE),
                )
                for header_chunk in encoder.start():
                    await _write_initial_header(resource, header_chunk)
            else:  # read mode
                decoder = GzipDecoder(
                    # ``chunk_size`` governs transport reads and write
                    # batching. Preserve the codec's tuned bounded-output
                    # floor so tiny compatibility-test read sizes do not turn
                    # a large inflate result into thousands of Python
                    # operations.
                    output_chunk_size=max(self._chunk_size, self.DEFAULT_CHUNK_SIZE),
                    max_decompressed_size=self._max_decompressed_size,
                    max_members=self._max_members,
                )
                self._eof = False
                self._read_call_active = False
                self._reset_read_health()
                self._position = 0
                self._mtime = None
                self._decoder_header_generation = 0
                self._compressed_cache.clear()
                self._pending_compressed_chunk = None
                self._replay_offset = None
                self._underlying_seekable = await _initial_seekable(resource)
                self._cache_rewindable_reads = not self._underlying_seekable

            leak_label = self._describe_for_leak()
            # Publication has no suspension: only fully initialized resources
            # become reachable through the live handle.
            self._leak_owner = (_type_name(self), self._mode)
            self._leak_label = leak_label
            self._file = resource
            self._owns_file = owns_file
            self._encoder = encoder
            self._decoder = decoder
            return self
        except BaseException as failure:
            try:
                await self._cleanup_failed_enter(resource, owns_file, encoder, decoder)
            except BaseException as cleanup:
                # Outside cancellation/interrupts outrank an ordinary failure.
                if isinstance(failure, Exception) and not isinstance(
                    cleanup, Exception
                ):
                    if cleanup.__context__ is None:
                        cleanup.__context__ = failure
                    raise
                failure.add_note(f"Opening cleanup also failed: {cleanup!r}")
            raise
        finally:
            self._opening = False

    def __await__(self) -> Generator[Any, None, Self]:
        """Open the file and return it: ``f = await aiogzip.open(path)``.

        Equivalent to ``await f.open()``, including the errors it raises.
        """
        yield from self.open().__await__()
        return self

    async def __aenter__(self) -> "AsyncGzipBinaryFile":
        """Enter the async context manager, opening the file if needed.

        A handle that is already open is entered as it is, so ``async with
        await aiogzip.open(path) as f:`` works.
        """
        if self._file is not None and not self._opening and not self._is_closed:
            return self
        return await self.open()

    async def __aexit__(
        self,
        exc_type: Optional[type],
        exc_val: Optional[BaseException],
        exc_tb: Optional[Any],
    ) -> None:
        """Exit the context manager, flushing and closing the file."""
        await self._close_on_context_exit(self.close, exc_val)

    # Sync-protocol stubs. Without these, ``with`` / ``for`` fail with generic
    # "does not support the context manager protocol" / "is not iterable"
    # TypeErrors; these raise the same type but tell the caller the fix.
    def __enter__(self) -> NoReturn:
        raise TypeError(
            "AsyncGzipBinaryFile must be used with 'async with', not 'with' "
            "(e.g. \"async with aiogzip.open(path, 'rb') as f:\")"
        )

    def __exit__(
        self,
        exc_type: Optional[type],
        exc_val: Optional[BaseException],
        exc_tb: Optional[Any],
    ) -> NoReturn:
        # Unreachable via ``with`` because __enter__ always raises; kept so the
        # class satisfies context-manager introspection with a curated error.
        raise TypeError(
            "AsyncGzipBinaryFile must be used with 'async with', not 'with' "
            "(e.g. \"async with aiogzip.open(path, 'rb') as f:\")"
        )

    def __iter__(self) -> NoReturn:
        raise TypeError(
            "AsyncGzipBinaryFile must be iterated with 'async for', not 'for' "
            '(e.g. "async for chunk in f:")'
        )

    def __repr__(self) -> str:
        return _format_file_repr(self)

    def _describe_for_leak(self) -> str:
        """Return ``name='...'``, or the type of a ``fileobj``, for ``__del__``.

        A caller's path or file object may run any code for its ``repr()`` or
        ``name``. The path is read here, while the file is being opened, and
        the file object is not asked at all.
        """
        filename = self._filename
        if filename is None:
            return f"fileobj=<{_type_name(self._external_file)}>"
        try:
            return f"name={os.fspath(filename)!r}"
        except Exception:
            return f"name=<{_type_name(filename)}>"

    def __del__(self, _warn: Callable[..., None] = warnings.warn) -> None:
        """Warn about a handle that was opened and dropped without ``close()``.

        This only reports. It cannot flush or close: the event loop may be
        gone, and nothing here depends on finalizers. ``_warn`` is bound early
        because module globals may be gone at interpreter shutdown, and the
        attributes are read with defaults because ``__init__`` may have failed.
        """
        if getattr(self, "_file", None) is None or self._is_closed:
            return
        owner = self._leak_owner
        message = f"unclosed {owner[0]} {self._leak_label} mode={owner[1]!r}"
        if self._writing_mode:
            message += (
                "; the gzip member was never finalized and the output is incomplete"
            )
        _warn(message, ResourceWarning, stacklevel=2, source=self)

    # File API compatibility helpers
    async def tell(self) -> int:
        """Return the current uncompressed file position."""
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        return self._position

    async def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        """Move to a new file position, mirroring gzip.GzipFile semantics."""
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        # A float offset would otherwise become the position and break every
        # later read; reject it before any state changes.
        offset = operator.index(offset)
        if self._writing_mode:
            if self._write_broken:
                self._raise_write_broken()
            if whence == os.SEEK_CUR:
                target = self._position + offset
            elif whence == os.SEEK_SET:
                target = offset
            else:
                raise ValueError("Seek from end not supported in write mode")
            if target < self._position:
                raise OSError("Negative seek in write mode")
            count = target - self._position
            if count > 0:
                zero_chunk = b"\x00" * min(self._SEEK_ZERO_CHUNK_SIZE, count)
                remaining = count
                # Every fill chunk is one inline write of the same size, so
                # the composite budget reduces to a count of writes. Keeping
                # that count here spares each 1 KiB write a second coroutine.
                writes_per_checkpoint = max(
                    1,
                    min(
                        _INLINE_WRITES_CHECKPOINT,
                        _INLINE_WRITE_BYTES_CHECKPOINT // len(zero_chunk),
                    ),
                )
                writes = 0
                with self._write_call as encoder:
                    while remaining > 0:
                        chunk = (
                            zero_chunk
                            if remaining >= len(zero_chunk)
                            else zero_chunk[:remaining]
                        )
                        if writes == writes_per_checkpoint:
                            await self._write_checkpoint_reserved(encoder)
                            writes = 0
                        await self._write_reserved(chunk, encoder)
                        writes += 1
                        remaining -= len(chunk)
            return self._position

        position_before = self._position
        rewound = False
        aborts = self._read_aborts
        with self._recovery_read_call:
            try:
                # A fresh decoder over the rewound source is the one supported
                # recovery path for a poisoned reader. Other seeks cannot safely
                # use state from the failed decoder, including relative seeks that
                # happen to target 0.
                if (
                    self._read_health is not _HEALTHY
                    and whence == os.SEEK_SET
                    and offset == 0
                ):
                    await self._rewind_reader()
                    rewound = True
                    self._check_read_call_not_aborted()
                    return 0

                self._check_read_usable()

                if whence == os.SEEK_SET:
                    target = offset
                elif whence == os.SEEK_CUR:
                    target = self._position + offset
                elif whence == os.SEEK_END:
                    # Count unread buffered output before checking EOF: a
                    # peek() can reach EOF while its output is still unread
                    # (BC12).
                    while True:
                        buffered = len(self._buffer) - self._buffer_offset
                        if buffered > 0:
                            self._position += buffered
                            del self._buffer[:]
                            self._buffer_offset = 0
                        if self._eof:
                            break
                        await self._fill_buffer()
                    if self._read_aborts != aborts:
                        # An exceptional context exit aborted this call while
                        # the drain was parked on codec work. The abort also
                        # sets EOF, so the loop ended; never rewind and
                        # revive the aborted reader (BC9).
                        self._raise_read_aborted()
                    target = self._position + offset
                    if target < 0:
                        target = 0
                    elif target > self._position:
                        target = self._position
                else:
                    raise ValueError("Invalid whence value")

                if target < 0:
                    raise OSError("Negative seek in read mode")

                if target < self._position:
                    await self._rewind_reader()
                    rewound = True

                await self._consume_bytes(target - self._position)
                self._check_read_call_not_aborted()
                return self._position
            except BaseException:
                if not rewound and (
                    self._is_closed or not self._can_restore_failed_read()
                ):
                    self._position = position_before
                raise

    def raw(self) -> Any:
        """Expose the underlying file object for advanced integrations."""
        return self._file

    @property
    def name(self) -> Union[str, bytes, Path, None]:
        """Return the name of the file.

        This property provides compatibility with the standard file API.
        Returns the filename passed to the constructor, or falls back to the
        underlying file object's ``name`` attribute when available.

        Returns:
            The filename as it was given (str, bytes, Path or another
            os.PathLike object), or None if no name is available.
        """
        if self._filename is not None:
            # A non-Path os.PathLike is returned as given. The annotation
            # stays as released so existing typed callers keep checking.
            return cast(Union[str, bytes, Path], self._filename)
        candidate = (
            self._external_file if self._external_file is not None else self._file
        )
        return getattr(candidate, "name", None)

    @property
    def mode(self) -> str:
        """Return the mode as a normalized string, such as ``"rb"``.

        The operation comes first, then ``"b"``, then ``"+"`` if it was given,
        so a file opened with ``"r"`` or ``"br"`` reports ``"rb"``.
        """
        return self._mode

    @property
    def closed(self) -> bool:
        """Return True when this file has been closed."""
        return self._is_closed

    @property
    def mtime(self) -> Optional[int]:
        """Return the timestamp from the most recently parsed member header.

        The value is ``None`` until the first complete valid header is read.
        Decoder read-ahead can advance it beyond the bytes returned by the
        current read call when concatenated members share one source chunk.
        """
        return self._mtime

    def fileno(self) -> int:
        """Return the underlying file descriptor number."""
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        fileno_method = getattr(self._file, "fileno", None)
        if fileno_method is None:
            raise io.UnsupportedOperation("fileno() not supported by underlying file")
        result = fileno_method()
        if hasattr(result, "__await__"):
            # Dispose of the never-awaited coroutine so it does not emit a
            # "coroutine was never awaited" RuntimeWarning.
            close_method = getattr(result, "close", None)
            if callable(close_method):
                close_method()
            raise io.UnsupportedOperation(
                "fileno() is not awaitable in underlying file"
            )
        return int(result)

    def isatty(self) -> bool:
        """Return True if the underlying stream is interactive."""
        if self._file is None:
            return False
        isatty_method = getattr(self._file, "isatty", None)
        if not callable(isatty_method):
            return False
        result = isatty_method()
        if hasattr(result, "__await__"):
            close_method = getattr(result, "close", None)
            if callable(close_method):
                close_method()
            return False
        return bool(result)

    def detach(self) -> Any:
        """Detach is unsupported to mirror gzip.GzipFile behavior."""
        raise io.UnsupportedOperation("detach")

    def truncate(self, size: Optional[int] = None) -> int:
        """Truncation is unsupported for gzip-compressed streams."""
        raise io.UnsupportedOperation("truncate")

    async def peek(self, size: int = -1) -> bytes:
        """Return up to size bytes without advancing the read position."""
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._read_call_active or self._read_health is not _HEALTHY:
            self._check_read_call_usable(True)
        if size is not None and size > _MAX_CHUNK_SIZE:
            raise ValueError(
                f"peek size must be <= {_MAX_CHUNK_SIZE} bytes "
                f"({_MAX_CHUNK_SIZE // (1024 * 1024)} MiB)"
            )
        available = len(self._buffer) - self._buffer_offset
        target = size
        if target is None or target <= 0:
            target = available if available > 0 else 1
        if available < target and not self._eof:
            with self._salvage_read_call:
                while available < target and not self._eof:
                    await self._fill_buffer()
                    available = len(self._buffer) - self._buffer_offset
                    if available == 0 and self._eof:
                        break
                self._check_read_call_not_aborted()
        end = self._buffer_offset + min(target, available)
        return bytes(self._buffer[self._buffer_offset : end])

    def _copy_into_view(self, view: memoryview, written: int) -> int:
        """Copy as much of the current buffer span as fits into ``view[written:]``.

        Returns the number of bytes copied (0 when the buffer is empty). Applies
        the same advance/clear-when-drained bookkeeping as the ``read()`` path,
        but writes straight into the caller's view instead of allocating a
        ``bytes`` object.
        """
        buf = self._buffer
        offset = self._buffer_offset
        available = len(buf) - offset
        if available <= 0:
            return 0
        n = len(view) - written
        if n > available:
            n = available
        view[written : written + n] = memoryview(buf)[offset : offset + n]
        new_offset = offset + n
        self._position += n
        if new_offset >= len(buf):
            del buf[:]
            self._buffer_offset = 0
        else:
            self._buffer_offset = new_offset
        return n

    async def _fill_until(self, size: int) -> int:
        """Refill until ``size`` unread bytes are buffered (or EOF).

        Compacts a large consumed prefix before each refill so a long run of
        partial reads cannot grow the buffer unbounded. Shared by the sized
        ``read()`` path and ``readinto()``. Returns the unread byte count,
        which may be short of ``size`` only at EOF.
        """
        available = len(self._buffer) - self._buffer_offset
        threshold = self.BUFFER_COMPACTION_THRESHOLD
        while available < size and not self._eof:
            if self._buffer_offset > threshold:
                del self._buffer[: self._buffer_offset]
                self._buffer_offset = 0
            await self._fill_buffer()
            available = len(self._buffer) - self._buffer_offset
        self._check_read_call_not_aborted()
        return available

    async def readinto(self, b: Union[bytearray, memoryview]) -> int:
        """Read bytes directly into a pre-allocated, writable buffer.

        Fills the caller's buffer straight from the decompression buffer,
        avoiding the intermediate ``bytes`` object that delegating to ``read()``
        would allocate. Returns the number of bytes written (0 at EOF).
        """
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._read_call_active or self._read_health is not _HEALTHY:
            self._check_read_call_usable(True)
        view = memoryview(b)
        if view.readonly:
            raise TypeError("readinto() argument must be writable")
        # Accept any writable buffer (e.g. array.array with itemsize > 1) by
        # viewing it as bytes, like the stdlib io machinery does.
        view = view.cast("B")

        total = len(view)
        if total == 0:
            return 0

        # Fill the internal buffer until it can satisfy the whole request (or
        # EOF), then copy once. Filling before consuming preserves read()'s
        # error semantics: if a refill raises mid-request, the stream position
        # and already-buffered data are left intact for the caller to salvage.
        with self._salvage_read_call:
            await self._fill_until(total)
        return self._copy_into_view(view, 0)

    async def read1(self, size: int = -1) -> bytes:
        """Read up to size bytes with at most one data-producing fill.

        A single compressed chunk can decode to nothing (e.g. while consuming
        the gzip header), so fills repeat until at least one byte is available;
        like stdlib gzip's ``read1()``, an empty result means EOF.
        """
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._read_call_active or self._read_health is not _HEALTHY:
            self._check_read_call_usable(True)

        if size is None:
            size = -1
        if size == 0:
            return b""

        available = len(self._buffer) - self._buffer_offset
        if available <= 0 and not self._eof:
            with self._salvage_read_call:
                available = await self._fill_until(1)

        if size is None or size < 0:
            actual_read_size = available
        else:
            actual_read_size = min(size, available)

        data_to_return = bytes(
            memoryview(self._buffer)[
                self._buffer_offset : self._buffer_offset + actual_read_size
            ]
        )
        self._buffer_offset += actual_read_size
        self._position += actual_read_size

        if self._buffer_offset >= len(self._buffer):
            del self._buffer[:]
            self._buffer_offset = 0

        return data_to_return

    async def readinto1(self, b: Union[bytearray, memoryview]) -> int:
        """Read directly into the buffer with at most one data-producing fill.

        Like ``read1()`` but writes straight into the caller's buffer, avoiding
        the intermediate ``bytes`` object. A single compressed chunk can decode
        to nothing (e.g. while consuming the gzip header), so fills repeat
        until at least one byte is available; the result is still capped at one
        buffer's worth of decoded data. Returns the number of bytes written
        (0 only at EOF), so ``while await f.readinto1(buf): ...`` is safe.
        """
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._read_call_active or self._read_health is not _HEALTHY:
            self._check_read_call_usable(True)
        view = memoryview(b)
        if view.readonly:
            raise TypeError("readinto1() argument must be writable")
        view = view.cast("B")

        total = len(view)
        if total == 0:
            return 0

        available = len(self._buffer) - self._buffer_offset
        if available <= 0 and not self._eof:
            with self._salvage_read_call:
                await self._fill_until(1)
        return self._copy_into_view(view, 0)

    async def readline(self, limit: int = -1) -> bytes:
        """Read and return one line from the binary stream."""
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._read_call_active or self._read_health is not _HEALTHY:
            self._check_read_call_usable(True)
        if limit is None or limit < 0:
            # Any negative limit means "no limit", matching io.IOBase. Values
            # below -1 must not reach the arithmetic below, where they would
            # move the buffer offset backwards.
            limit = -1
        if limit == 0:
            return b""

        # The common short-line path publishes directly from the existing
        # buffer. Compaction belongs to the refill-only path below: even its
        # per-call threshold check measurably costs line throughput.
        buf = self._buffer
        start = self._buffer_offset
        buf_len = len(buf)
        newline_index = buf.find(b"\n", start)
        if newline_index != -1:
            end = newline_index + 1
            if limit != -1:
                end = min(end, start + limit)
        elif limit != -1 and buf_len - start >= limit:
            end = start + limit
        elif self._eof:
            if self._read_health is not _HEALTHY:
                self._check_read_usable()
            end = buf_len
        else:
            with self._salvage_read_call:
                return await self._readline_reserved(limit)

        result = bytes(memoryview(buf)[start:end])
        self._buffer_offset = end
        self._position += end - start
        if end >= len(buf):
            del buf[:]
            self._buffer_offset = 0
        return result

    async def _readline_reserved(self, limit: int) -> bytes:
        """Read one line while the caller owns the binary read reservation."""
        # Keep the full candidate line in the shared buffer until a newline,
        # explicit limit, or clean EOF makes the result publishable. A refill
        # failure therefore leaves both the bytes and tell() untouched.
        buf = self._buffer
        start = self._buffer_offset
        search_from = start
        compacted = False
        while True:
            buf_len = len(buf)
            newline_index = buf.find(b"\n", search_from)
            if newline_index != -1:
                end = newline_index + 1
                if limit != -1:
                    end = min(end, start + limit)
            elif limit != -1 and buf_len - start >= limit:
                end = start + limit
            elif self._eof:
                # A poisoned, unterminated remainder is not a clean final line.
                if self._read_health is not _HEALTHY:
                    self._check_read_usable()
                end = buf_len
            else:
                search_from = buf_len
                if not compacted and start > self.BUFFER_COMPACTION_THRESHOLD:
                    del buf[:start]
                    self._buffer_offset = 0
                    start = 0
                    search_from = len(buf)
                    compacted = True
                await self._fill_buffer()
                continue

            self._check_read_call_not_aborted()
            result = bytes(memoryview(buf)[start:end])
            self._buffer_offset = end
            self._position += end - start
            if end >= len(buf):
                del buf[:]
                self._buffer_offset = 0
            return result

    async def readlines(self, hint: int = -1) -> List[bytes]:
        """
        Read and return a list of lines from the binary stream.

        Args:
            hint: Optional size hint. If given and greater than 0, reading
                stops once the lines returned so far total at least hint
                bytes (the line that crosses the hint is still returned
                whole). If hint is -1, None or not given, all remaining lines
                are read. The standard library reads one more line when the
                total exactly equals hint.
        """
        if hint is None:
            hint = -1
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._read_call_active or self._read_health is not _HEALTHY:
            self._check_read_call_usable(True)

        lines: List[bytes] = []
        total = 0
        position_before = self._position
        with self._salvage_read_call:
            try:
                while True:
                    line = await self._readline_reserved(-1)
                    if not line:
                        break
                    lines.append(line)
                    total += len(line)
                    if hint > 0 and total >= hint:
                        break
                    if (
                        self._read_health is not _HEALTHY
                        and self._validation_line_salvage_complete()
                    ):
                        # Publish every complete recovery line exactly once.
                        # A trailing unterminated span stays buffered so the
                        # next line call reports the terminal validation error.
                        break
            except BaseException:
                # A composite call publishes nothing when it fails. Put complete
                # lines consumed by earlier loop iterations back ahead of the
                # current unread span for retry or validation-failure salvage.
                # This handler is deliberately inside the reservation: a rejected
                # overlapping call must never rewrite state owned by its winner.
                if self._can_restore_failed_read():
                    unread = self._buffer[self._buffer_offset :]
                    restored = bytearray().join((*lines, unread))
                    self._buffer = restored
                    self._buffer_offset = 0
                    self._position = position_before
                raise
        return lines

    def iter_batches(
        self, hint: int = DEFAULT_BATCH_HINT
    ) -> AsyncIterator[List[bytes]]:
        """
        Iterate over the file in batches of complete lines.

        Equivalent to calling ``readlines(hint)`` in a loop until it returns an
        empty list, but as an async iterator::

            async with aiogzip.open("file.gz", "rb") as f:
                async for batch in f.iter_batches():
                    for line in batch:
                        process(line)

        Each yielded batch is a non-empty list of lines, each ending in
        ``b"\\n"`` except possibly the last line of the file; iteration ends at
        EOF. Batching amortizes the per-line ``await`` of ``async for line in
        f``. ``hint`` is the threshold that ends a batch, not a hard bound: a
        batch can approach ``hint`` plus the length of its longest line, since
        that line is returned whole. ``tell()`` between batches is the exact
        decompressed offset of the next line.

        Args:
            hint: Positive batch size hint in bytes. A batch is complete once
                the lines collected so far total at least ``hint`` bytes (the
                line that crosses the hint is returned whole).

        Returns:
            AsyncIterator[List[bytes]]: An async iterator of line batches.

        Raises:
            TypeError: If hint is not an integer.
            ValueError: If hint is not positive.
        """
        # Validate at the call, not at the first __anext__ of the generator.
        if not isinstance(hint, int) or isinstance(hint, bool):
            raise TypeError("iter_batches hint must be a positive integer")
        if hint <= 0:
            raise ValueError("iter_batches hint must be a positive integer")
        return self._iter_batches(hint)

    async def _iter_batches(self, hint: int) -> AsyncIterator[List[bytes]]:
        """Async-generator body of iter_batches: a loop over readlines(hint)."""
        while True:
            batch = await self.readlines(hint)
            if not batch:
                return
            yield batch

    def iter_chunks(self, size: int) -> AsyncIterator[bytes]:
        """
        Iterate over the decompressed data in chunks of at most ``size`` bytes.

        Equivalent to ``while chunk := await f.read(size)``, but as an async
        iterator::

            async with aiogzip.open("file.gz", "rb") as f:
                async for chunk in f.iter_chunks(1 << 20):
                    await sink.write(chunk)

        Each yielded chunk is non-empty and no longer than ``size``; every
        chunk but the last is exactly ``size`` bytes, as ``read(size)``
        returns. Chunk boundaries ignore lines and character encodings. Iteration ends at EOF. ``tell()`` between chunks is the exact
        decompressed offset of the next chunk.

        Args:
            size: Positive maximum chunk size in bytes.

        Returns:
            AsyncIterator[bytes]: An async iterator of decompressed chunks.

        Raises:
            TypeError: If size is not an integer.
            ValueError: If size is not positive.
        """
        if not isinstance(size, int) or isinstance(size, bool):
            raise TypeError("iter_chunks size must be a positive integer")
        if size <= 0:
            raise ValueError("iter_chunks size must be a positive integer")
        return self._iter_chunks(size)

    async def _iter_chunks(self, size: int) -> AsyncIterator[bytes]:
        """Async-generator body of iter_chunks: a loop over read(size)."""
        while True:
            chunk = await self.read(size)
            if not chunk:
                return
            yield chunk

    async def writelines(self, lines: Iterable[bytes]) -> None:
        """Write bytes-like lines in bounded batches without adding separators."""
        if not self._writing_mode:
            raise OSError("File not open for writing")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._write_broken:
            self._raise_write_broken()

        pending = bytearray()
        iterator = iter(lines)
        budget = _WriteBudget()
        with self._write_call as encoder:
            while True:
                try:
                    line = next(iterator)
                except StopIteration:
                    break
                except BaseException:
                    # The flush ahead of a propagating failure does not
                    # checkpoint: a cancellation there would replace it.
                    if pending:
                        await self._write_reserved(bytes(pending), encoder)
                    raise

                try:
                    data = self._coerce_byteslike(line)
                except BaseException:
                    if pending:
                        await self._write_reserved(bytes(pending), encoder)
                    raise

                length = len(data)
                if length >= self._chunk_size:
                    if pending:
                        await self._write_composite_reserved(
                            bytes(pending), encoder, budget
                        )
                        pending.clear()
                    await self._write_composite_reserved(data, encoder, budget)
                else:
                    if pending and len(pending) + length > self._chunk_size:
                        await self._write_composite_reserved(
                            bytes(pending), encoder, budget
                        )
                        pending.clear()
                    pending.extend(data)

            if pending:
                await self._write_composite_reserved(bytes(pending), encoder, budget)

    def readable(self) -> bool:
        return self._mode_op == "r"

    def writable(self) -> bool:
        return self._writing_mode

    def seekable(self) -> bool:
        if self._file is None or self._writing_mode:
            return True
        return self._underlying_seekable or self._cache_rewindable_reads

    async def rewind(self) -> None:
        if self._mode_op != "r":
            raise OSError("Can't rewind in write mode")
        await self.seek(0)

    async def write(self, data: Union[bytes, bytearray, memoryview]) -> int:
        """
        Compresses and writes binary data to the file.

        Args:
            data: Bytes to write

        Examples:
            async with AsyncGzipBinaryFile("file.gz", "wb") as f:
                await f.write(b"Hello, World!")  # Bytes input
        """
        if not self._writing_mode:
            raise OSError("File not open for writing")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._write_broken:
            self._raise_write_broken()

        # Exact bytes already satisfy the immutable-snapshot contract. Keep
        # the overwhelmingly common path here so each small write does not
        # pay a second Python method call merely to repeat the type check.
        payload = data if type(data) is bytes else self._coerce_byteslike(data)
        encoder = self._encoder
        if encoder is None:
            raise RuntimeError("gzip writer encoder is not initialized")

        # Reserve inline so the primitive path avoids the measured context-
        # manager cost; the codec/sink work itself is shared with composites.
        # Parity: tests/test_parity_binary_write.py
        self._check_write_call_available()
        self._write_call_active = True
        try:
            return await self._write_reserved(payload, encoder)
        finally:
            self._finish_write_call(encoder)

    async def _write_reserved(self, payload: bytes, encoder: GzipEncoder) -> int:
        """Write one immutable payload while a caller owns the reservation."""
        length = len(payload)
        # The writer already owns an exact snapshot. The private feed entry
        # preserves call-time validation without normalizing it a second time.
        operation = encoder._feed_snapshot(payload)
        try:
            if length >= _ZLIB_OFFLOAD_THRESHOLD:
                async for compressed in _drive_operation(
                    operation,
                    workload=payload,
                ):
                    await self._write_all(compressed)
            else:
                # Small writes bound the inline work by the caller's payload;
                # a similarly small compressed read could expand enormously
                # and must use the checkpointing async driver instead.
                for compressed in operation:
                    await self._write_all(compressed)
        except BaseException:
            self._write_broken = True
            encoder.discard()
            raise

        # Exceptional context exit settles the sink call this task is
        # suspended in, then closes it. A sink write that completed before
        # that settlement must not make this torn member look written.
        if self._is_closed or self._write_broken:
            self._raise_write_call_aborted("write")

        # The codec owns uncompressed-byte accounting. Expose its authoritative
        # ledger only after every emitted byte reached the sink.
        self._position = encoder.input_size

        return length

    async def _write_composite_reserved(
        self, payload: bytes, encoder: GzipEncoder, budget: _WriteBudget
    ) -> None:
        """Write one payload of a composite call, yielding once its budget is spent.

        The checkpoint comes before a write and never after the last one, so
        a composite that stays within its budget runs as it always did.
        """
        if budget.spent():
            await self._write_checkpoint_reserved(encoder)
            budget.reset()
        await self._write_reserved(payload, encoder)
        budget.add(len(payload))

    async def _write_checkpoint_reserved(self, encoder: GzipEncoder) -> None:
        """Yield between two writes of a composite call that owns the reservation.

        The checkpoint belongs to the member being written. A cancellation
        delivered here, or an exceptional context exit that closes the file
        meanwhile, leaves what the same event leaves during a suspended sink
        write: the writer is broken, the position counts the writes that
        completed, and the rest of the composite is not written.
        """
        try:
            await _cooperative_checkpoint()
            if self._is_closed or self._write_broken:
                self._raise_write_call_aborted("write")
        except BaseException:
            self._write_broken = True
            encoder.discard()
            raise

    async def _composite_write_checkpoint(self) -> None:
        """Checkpoint for the text layer, between ``writelines()`` batches.

        Text holds its own reservation and no binary one between batches, so
        this reserves the binary writer: context exit and overlapping calls
        see an active binary write, as at every other suspension of a text
        writer.
        """
        with self._write_call as encoder:
            await self._write_checkpoint_reserved(encoder)

    @staticmethod
    def _coerce_byteslike(data: Any) -> bytes:
        """Return an exact immutable snapshot of any valid buffer input."""
        if type(data) is bytes:
            return data
        if isinstance(data, bytes):
            # The unbound slice copies a subclass's raw storage. It cannot
            # invoke hostile __bytes__, __len__, indexing or __buffer__
            # overrides; memoryview() would call the last one (PEP 688).
            return bytes.__getitem__(data, slice(None))
        try:
            # tobytes() flattens non-contiguous and multi-byte views into the
            # exact bytes type required by the public codec.
            return memoryview(data).tobytes()
        except TypeError as exc:
            raise TypeError(
                f"write() argument must be a bytes-like object, not {type(data).__name__}"
            ) from exc

    async def _write_all(self, data: bytes, call: str = "write") -> None:
        """Write every byte to the underlying sink or raise on no progress."""
        sink = self._file
        if sink is None:
            raise ValueError("File not opened. Call await open() or use async with.")

        native = _is_native_source(sink, "write")
        offset = 0
        length = len(data)
        while offset < length:
            if self._write_broken:
                # Exceptional context exit aborted this call between sink
                # writes and may already have closed the sink.
                self._raise_write_call_aborted(call)
            chunk = data if offset == 0 else data[offset:]
            if native:
                written = await self._call_native_sink("write", chunk)
            else:
                written = await self._call_custom_sink(call, "write", chunk)
            if not isinstance(written, int) or isinstance(written, bool):
                raise OSError(
                    "underlying file write() returned an invalid byte count "
                    f"({written!r})"
                )
            remaining = length - offset
            if written <= 0:
                raise OSError("underlying file write() made no progress")
            if written > remaining:
                raise OSError(
                    "underlying file write() returned more bytes than requested "
                    f"({written} > {remaining})"
                )
            offset += written

    async def read(self, size: int = -1) -> bytes:
        """
        Reads and decompresses binary data from the file.

        Args:
            size: Number of bytes to read (-1 for all remaining data)

        Returns:
            bytes

        Examples:
            async with AsyncGzipBinaryFile("file.gz", "rb") as f:
                data = await f.read()  # Returns bytes
                partial = await f.read(100)  # Returns first 100 bytes
        """
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._read_call_active or self._read_health is not _HEALTHY:
            self._check_read_call_usable(True)

        if size is None:
            size = -1
        if size < 0:
            size = -1

        # If size is -1, read all data in chunks to avoid memory issues
        if size == -1:
            # Return buffered data + read remaining (no recursion)
            # Use list + b"".join() — it pre-computes total size and does
            # one allocation, which beats bytearray.extend() reallocation.
            chunks = []
            total_read = 0
            buf = self._buffer
            offset = self._buffer_offset
            if offset < len(buf):
                chunk = bytes(memoryview(buf)[offset:])
                chunks.append(chunk)
                total_read += len(chunk)
            # Release the bytearray's allocation before decoding the remainder.
            # The immutable prefix above is the sole successful-read copy; it is
            # restored only if the failure contract makes those bytes reachable.
            del buf[:]
            self._buffer_offset = 0

            # Append decompressor output directly to the join list. Each piece
            # is already a distinct bytes object, so this avoids copying every
            # byte through self._buffer (extend + bytes()) only to copy again
            # in the final join — the dominant cost for large read-all calls.
            if not self._eof:
                with self._salvage_read_call:
                    try:
                        while not self._eof:
                            for piece in await self._decompress_next():
                                chunks.append(piece)
                                total_read += len(piece)
                        self._check_read_call_not_aborted()
                    except BaseException:
                        # Validation failures expose decoded bytes for explicit
                        # salvage; transient source errors remain retryable. A
                        # terminal non-validation poison cannot expose them, so
                        # avoid copying an arbitrarily large failed read back.
                        if self._can_restore_failed_read():
                            # A failing feed can already have deposited its own
                            # pre-trailer pieces in ``buf``. Restore earlier
                            # successful output ahead of them, preserving stream
                            # order across the read-all transactional boundary.
                            failed_feed = bytes(buf)
                            del buf[:]
                            for piece in chunks:
                                buf.extend(piece)
                            buf.extend(failed_feed)
                        raise

            self._position += total_read
            return b"".join(chunks)
        else:
            buf = self._buffer
            offset = self._buffer_offset
            available = len(buf) - offset

            # Fast path: buffer already has enough data
            if available >= size:
                end = offset + size
                data_to_return = bytes(memoryview(buf)[offset:end])
                self._buffer_offset = end
                self._position += size
                if end >= len(buf):
                    del buf[:]
                    self._buffer_offset = 0
                return data_to_return

            # Fill until we have enough. Keep the guard through publication so
            # another task cannot consume the newly filled buffer first.
            with self._salvage_read_call:
                available = await self._fill_until(size)

                # Return what we have
                actual_read_size = min(size, available)
                offset = self._buffer_offset
                data_to_return = bytes(
                    memoryview(self._buffer)[offset : offset + actual_read_size]
                )
                self._buffer_offset += actual_read_size
                self._position += actual_read_size

                if self._buffer_offset >= len(self._buffer):
                    del self._buffer[:]
                    self._buffer_offset = 0

                return data_to_return

    async def _decompress_next(self) -> List[bytes]:
        """Read the next compressed chunk and return its decompressed pieces.

        This is the shared file/codec bridge. It advances EOF state, retains
        the most recently completed header notification from the shared
        decoder, and delegates member traversal, finalization, validation, and
        output limits to that decoder.

        Each decompressor call already returns a fresh ``bytes`` object, so the
        pieces are handed back as-is: ``read(-1)`` appends them straight to its
        join list (avoiding a round-trip through ``self._buffer``), while
        ``_fill_buffer`` extends the buffer with them for the partial-read
        paths. Returns an empty list at or after EOF.
        """
        if self._eof or self._file is None:
            return []

        compressed_chunk = await self._read_compressed_chunk()
        decoder = self._decoder
        if decoder is None:
            raise RuntimeError("gzip reader decoder is not initialized")

        if not compressed_chunk:
            # Underlying EOF is the one point at which the decoder can prove
            # that all accepted members and trailers were complete.
            self._eof = True
            pieces: List[bytes] = []
            # finish() is driven synchronously: nothing between try and the
            # loop's end can suspend, so task cancellation cannot land here.
            # The live cancellation boundaries are the source read above
            # (_read_compressed_chunk) and the feed path's driver below.
            try:
                try:
                    for piece in decoder.finish():
                        pieces.append(piece)
                finally:
                    self._sync_decoder_mtime(decoder)
                return pieces
            except gzip.BadGzipFile as error:
                self._retain_validation_pieces(pieces)
                self._poison_read(decoder, validation_failed=True)
                raise self._bad_gzip(_decompression_error_message(error)) from error
            except _engine.ZLIB_ERRORS as error:
                self._retain_validation_pieces(pieces)
                self._poison_read(decoder, validation_failed=True)
                raise self._bad_gzip(
                    f"Error finalizing gzip decompression: {error}"
                ) from error
            except OSError:
                self._poison_read(decoder)
                raise
            except Exception as error:
                self._poison_read(decoder)
                raise OSError(
                    f"Unexpected error during decompression finalization: {error}"
                ) from error

        feed_pieces: List[bytes] = []
        try:
            operation = decoder.feed(compressed_chunk)
            try:
                async for piece in _drive_operation(
                    cast(_AsyncDrivableOperation, operation),
                    workload=compressed_chunk,
                    offload_threshold=_DECODE_OFFLOAD_THRESHOLD,
                ):
                    feed_pieces.append(piece)
                return feed_pieces
            finally:
                self._sync_decoder_mtime(decoder)
        except asyncio.CancelledError:
            # The driver waits for the executor worker to finish before it
            # closes the operation. Only then is it safe to discard the shared
            # decoder and expose cancellation to a caller that may reopen.
            self._poison_read(decoder)
            raise
        except gzip.BadGzipFile as error:
            # Decoder operations can publish valid DEFLATE output before a
            # trailer in the same compressed chunk rejects CRC/ISIZE. Retain
            # those pieces for the explicit validation-salvage call sequence.
            self._retain_validation_pieces(feed_pieces)
            self._poison_read(decoder, validation_failed=True)
            raise self._bad_gzip(_decompression_error_message(error)) from error
        except OSError:
            self._poison_read(decoder)
            raise
        except Exception as error:
            self._poison_read(decoder)
            raise OSError(f"Unexpected error during decompression: {error}") from error

    def _bad_gzip(self, message: str) -> gzip.BadGzipFile:
        """Build a corrupt-data error that names this file in a note."""
        error = gzip.BadGzipFile(message)
        try:
            name = self.name
        except Exception:
            name = None
        _note_source(error, name)
        return error

    def _sync_decoder_mtime(self, decoder: GzipDecoder) -> None:
        """Observe the most recently completed header from ``decoder``."""
        if decoder._header_generation != self._decoder_header_generation:
            self._decoder_header_generation = decoder._header_generation
            self._mtime = decoder._last_header_mtime

    def _retain_validation_pieces(self, pieces: List[bytes]) -> None:
        """Append output produced before a same-operation integrity failure."""
        for piece in pieces:
            self._buffer.extend(piece)

    def _check_read_call_available(self) -> None:
        """Reject overlapping calls before they can reserve reader state."""
        if self._read_call_active:
            raise ConcurrentOperationError(
                "gzip reader already has an active read call"
            )

    def _check_read_call_usable(self, allow_buffered: bool = False) -> None:
        """Reject overlap or a terminal reader before reserving decoder state."""
        self._check_read_call_available()
        self._check_read_usable(allow_buffered=allow_buffered)

    # Private wrapper support. AsyncGzipTextFile uses these operations, plus a
    # reviewed allowlist of other private names (tests/test_text_bridge.py);
    # binary health stays the single authority and text keeps no copy of it.

    def _attach_text_observers(
        self,
        *,
        closed: Callable[[], None],
        poisoned: Callable[[bool], None],
        owner: Optional[Tuple[str, str]] = None,
    ) -> None:
        """Attach the owning text wrapper's callbacks; never replace another's.

        ``poisoned(validation_failed)`` runs after health is committed, at least
        once per poisoning event: an abort and a later failure of the active
        call can both deliver it, so handlers must be idempotent. ``closed()``
        runs once, after closure is latched and both callbacks are detached.
        ``owner`` is the wrapper's class name and mode, for ``__del__``.
        """
        if self._closed_observer is not None or self._read_poison_observer is not None:
            raise RuntimeError("gzip binary file already has text observers attached")
        self._closed_observer = closed
        self._read_poison_observer = poisoned
        if owner is not None:
            self._leak_owner = owner

    def _detach_text_observers(self) -> None:
        """Drop both callbacks; idempotent, and never closes any resource."""
        self._closed_observer = None
        self._read_poison_observer = None

    def _read_is_healthy(self) -> bool:
        """Return whether the reader has no terminal or salvage failure."""
        return self._read_health is _HEALTHY

    def _has_validation_failure(self) -> bool:
        """Return whether integrity validation poisoned the current reader."""
        return self._read_health is _VALIDATION_SALVAGE

    def _can_restore_failed_read(self) -> bool:
        """Return whether failed-call bytes remain reachable by retry or salvage."""
        return self._read_health is not _BROKEN

    def _read_buffer_exhausted(self) -> bool:
        """Return whether no decoded binary bytes remain buffered."""
        return len(self._buffer) == self._buffer_offset

    def _validation_salvage_exhausted(self) -> bool:
        """Return whether validation salvage has no binary bytes left to serve."""
        return self._has_validation_failure() and self._read_buffer_exhausted()

    def _check_read_usable(self, *, allow_buffered: bool = False) -> None:
        """Reject unsafe access, optionally allowing pre-failure decoded bytes."""
        if self._read_health is _HEALTHY:
            return
        if self._has_validation_failure() and allow_buffered:
            if len(self._buffer) - self._buffer_offset > 0:
                return
        if self.seekable():
            recovery = "seek to 0 to recover, or close and reopen the gzip file"
        else:
            recovery = "close and reopen the gzip file"
        raise OSError(
            f"read stream is broken after failed or cancelled decompression; {recovery}"
        )

    async def _close_on_context_exit(
        self,
        close_call: Callable[[], Awaitable[None]],
        body_error: Optional[BaseException],
    ) -> None:
        """Apply the shared normal/exceptional context-exit close protocol."""
        if body_error is None:
            # A producer can reserve the handle again before this task resumes
            # from its completion future. Keep retrying until normal close owns
            # a genuinely idle handle; an infinite producer naturally keeps the
            # clean exit pending rather than leaking the resource.
            try:
                while True:
                    try:
                        await close_call()
                        return
                    except ConcurrentOperationError:
                        if not await self._wait_for_active_call():
                            raise
            except asyncio.CancelledError as cancellation:
                # Cancellation can land while the clean exit is waiting for an
                # active call. Abort that call's handle before preserving the
                # cancellation so timeout/TaskGroup exit cannot leak it.
                try:
                    await self._abort_active_call_on_exit()
                except asyncio.CancelledError as repeated:
                    # A repeated cancellation is not a cleanup failure, but
                    # settlement may raise it from one (a failed native close).
                    failure = repeated.__cause__
                    if failure is not None and not isinstance(
                        failure, asyncio.CancelledError
                    ):
                        cancellation.add_note(
                            f"Context-exit cleanup also failed: {failure!r}"
                        )
                except BaseException as cleanup:
                    # The cancellation keeps precedence; record what failed.
                    cancellation.add_note(
                        f"Context-exit cleanup also failed: {cleanup!r}"
                    )
                raise

        try:
            await close_call()
            return
        except ConcurrentOperationError:
            # A task spawned from the body may still own the codec. Preserve
            # the body's exception and close resources without discarding the
            # live operation underneath that task. Abort outside this handler,
            # so a cancellation keeps the body's exception as its context.
            pass
        try:
            await self._abort_active_call_on_exit()
        except asyncio.CancelledError:
            # Cancellation delivered during cleanup is the current task's
            # control flow (timeout/TaskGroup), not a secondary close error.
            raise
        except Exception as cleanup:
            # As in close()'s failed-write path, the primary exception wins
            # after the underlying close has at least been attempted; the
            # cleanup failure is kept as a note on it.
            if body_error is not None:
                body_error.add_note(f"Context-exit cleanup also failed: {cleanup!r}")

    def _check_write_call_available(self) -> None:
        """Reject overlapping writer calls before they mutate codec state."""
        if self._write_call_active:
            raise ConcurrentOperationError(
                "gzip writer already has an active write or flush call"
            )

    # End of private wrapper support.

    def _validation_line_salvage_complete(self) -> bool:
        """Return whether no complete recovery line remains buffered."""
        return (
            self._has_validation_failure()
            and self._buffer.find(b"\n", self._buffer_offset) == -1
        )

    def _raise_read_aborted(self) -> NoReturn:
        raise OSError(
            "read aborted because the gzip file was closed while the call was active"
        )

    def _check_read_call_not_aborted(self) -> None:
        """Prevent a context-aborted read from publishing partial success."""
        if self._is_closed or not self._can_restore_failed_read():
            self._raise_read_aborted()

    def _finish_read_call(self) -> None:
        """Release a read reservation, discarding only after an abortive exit."""
        self._read_call_active = False
        if self._active_call_waiter is not None:
            self._notify_active_call_finished()
        if self._is_closed and self._decoder is not None:
            self._decoder.discard()

    async def _wait_for_active_call(self) -> bool:
        """Wait for a reservation and report whether one was observed."""
        if not (self._read_call_active or self._write_call_active):
            return False
        waiter = self._active_call_waiter
        if waiter is None or waiter.done():
            waiter = asyncio.get_running_loop().create_future()
            self._active_call_waiter = waiter
        await asyncio.shield(waiter)
        return True

    def _notify_active_call_finished(self) -> None:
        """Wake a context exit waiting to perform normal finalization."""
        waiter = self._active_call_waiter
        if waiter is None:
            return
        self._active_call_waiter = None
        if not waiter.done():
            waiter.set_result(None)

    def _poison_read(
        self,
        decoder: GzipDecoder,
        *,
        validation_failed: bool = False,
    ) -> None:
        """Make a failed decoder terminal while retaining pre-failure output.

        Health and EOF are committed before the text observer runs; an observer
        error still propagates but can no longer skip the decoder discard.
        """
        self._read_health = _VALIDATION_SALVAGE if validation_failed else _BROKEN
        self._eof = True
        try:
            observer = self._read_poison_observer
            if observer is not None:
                observer(validation_failed)
        finally:
            decoder.discard()

    def _reset_read_health(self) -> None:
        """Mark the reader healthy: at construction, open and successful rewind."""
        self._read_health = _HEALTHY

    def _break_read_on_abort(self) -> None:
        """Make the reader terminal when an exceptional context exit aborts it.

        Health and EOF are committed before the text observer runs, so an
        observer error cannot roll them back.
        """
        self._read_health = _BROKEN
        self._eof = True
        self._read_aborts += 1
        observer = self._read_poison_observer
        if observer is not None:
            observer(False)

    def _read_cursor(self) -> tuple[int, Optional[GzipDecoder]]:
        """Return what a text handle's state is anchored to: position and decoder.

        A rewind replaces the decoder, so an unchanged cursor means no bytes
        were consumed and no rewind happened.
        """
        return self._position, self._decoder

    def _break_read_after_failed_text_seek(self) -> None:
        """Make the reader terminal after a text seek moved the read cursor.

        The owning text handle's position is unknown, so neither layer may
        read on until a rewind, which also ends validation salvage. Text
        suspends only inside binary calls, so no read call is active when its
        seek fails; the decoder is discarded unless one somehow is. Health and
        EOF are committed before the text observer runs.
        """
        self._read_health = _BROKEN
        self._eof = True
        try:
            observer = self._read_poison_observer
            if observer is not None:
                observer(False)
        finally:
            if not self._read_call_active and self._decoder is not None:
                self._decoder.discard()

    @staticmethod
    def _raise_write_call_aborted(call: str) -> NoReturn:
        """Raise the error for a write or flush aborted by context exit."""
        raise OSError(
            f"{call} aborted because the gzip file was closed while the call was active"
        )

    def _check_write_usable(self) -> None:
        """Refuse any write surface once the member is torn."""
        if self._write_broken:
            self._raise_write_broken()

    @staticmethod
    def _raise_write_broken() -> NoReturn:
        """Raise the shared terminal writer error from any write surface."""
        raise OSError(
            "write stream is broken after a prior write failure; "
            "the gzip member is unusable"
        )

    def _finish_write_call(self, encoder: GzipEncoder) -> None:
        """Release a write reservation, discarding after an abortive exit."""
        self._write_call_active = False
        if self._active_call_waiter is not None:
            self._notify_active_call_finished()
        if self._is_closed and self._write_broken:
            encoder.discard()

    def _mark_closed(self) -> None:
        """Latch closure and synchronously notify an owning text wrapper."""
        self._is_closed = True
        self._pending_compressed_chunk = None
        observer = self._closed_observer
        self._detach_text_observers()
        if observer is not None:
            observer()

    async def _fill_buffer(self) -> None:
        """Decompress the next compressed chunk into the read buffer.

        Thin wrapper over :meth:`_decompress_next` used by the partial-read
        paths (``read(size)``, ``readline``, ``peek``, ``seek``) that need the
        decoded bytes accumulated in ``self._buffer``.
        """
        for piece in await self._decompress_next():
            self._buffer.extend(piece)

    async def _consume_bytes(self, amount: int) -> None:
        """Advance the read position by consuming bytes without returning them."""
        remaining = amount
        while remaining > 0:
            available = len(self._buffer) - self._buffer_offset
            if available <= 0:
                if self._eof:
                    break
                await self._fill_buffer()
                available = len(self._buffer) - self._buffer_offset
                if available <= 0 and self._eof:
                    break
            take = min(remaining, available)
            self._buffer_offset += take
            self._position += take
            remaining -= take
            if self._buffer_offset >= len(self._buffer):
                del self._buffer[:]
                self._buffer_offset = 0

    async def _rewind_reader(self) -> None:
        """Rewind the underlying file and reset decompression state."""
        if self._file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        seek_method = getattr(self._file, "seek", None)
        if self._underlying_seekable and callable(seek_method):
            aborts = self._read_aborts
            if _is_native_source(self._file, "seek"):
                await self._call_native_source("seek", 0, os.SEEK_SET)
            else:
                await self._call_custom_source("seek", 0, os.SEEK_SET)
            if self._read_aborts != aborts:
                # Context exit aborted the reader while the seek settled. A
                # native seek is awaited rather than cancelled, so it returns
                # normally; never revive the aborted reader with a new decoder.
                self._raise_read_aborted()
        elif self._cache_rewindable_reads:
            self._replay_offset = 0
        else:
            raise OSError("Underlying file is not seekable")
        # A physical rewind replaces retained input. Cache replay must consume
        # its prefix before the still-pending physical read result.
        if self._underlying_seekable:
            self._pending_compressed_chunk = None
        if self._decoder is not None:
            # The new decoder counts from zero; keep what was not yielded for.
            self._inline_read_in_mark -= self._decoder._compressed_size
            self._inline_read_out_mark -= self._decoder._uncompressed_size
            self._decoder.discard()
        self._decoder = GzipDecoder(
            output_chunk_size=max(self._chunk_size, self.DEFAULT_CHUNK_SIZE),
            max_decompressed_size=self._max_decompressed_size,
            max_members=self._max_members,
        )
        self._decoder_header_generation = 0
        self._reset_read_health()
        del self._buffer[:]
        self._buffer_offset = 0
        self._eof = False
        self._position = 0

    async def _read_compressed_chunk(self) -> bytes:
        """Read the next compressed chunk from cache replay or the underlying file."""
        if self._file is None:
            return b""

        if self._replay_offset is not None and self._replay_offset >= len(
            self._compressed_cache
        ):
            self._replay_offset = None
        if self._replay_offset is not None:
            await self._checkpoint_inline_reads()
            end = min(
                self._replay_offset + self._chunk_size, len(self._compressed_cache)
            )
            chunk = bytes(self._compressed_cache[self._replay_offset : end])
            self._replay_offset = end
            if self._replay_offset >= len(self._compressed_cache):
                self._replay_offset = None
            return chunk

        try:
            if self._pending_compressed_chunk is not None:
                chunk = self._pending_compressed_chunk
                self._pending_compressed_chunk = None
            elif _is_native_source(self._file, "read"):
                chunk = cast(
                    bytes, await self._call_native_source("read", self._chunk_size)
                )
            else:
                await self._checkpoint_inline_reads()
                chunk = cast(
                    bytes, await self._call_custom_source("read", self._chunk_size)
                )
            # Every route: an aiofiles wrapper around a custom raw reader
            # takes the native branch, and a retained result is used later.
            if type(chunk) is not bytes:
                if isinstance(chunk, bytes):
                    # A subclass is read once from its raw storage, so its
                    # overrides cannot make the cache, the EOF test and the
                    # codec disagree.
                    chunk = bytes.__getitem__(chunk, slice(None))
                elif isinstance(chunk, (bytearray, memoryview)):
                    # The codec takes only bytes; a source may return another
                    # buffer type, as it could in 1.x.
                    chunk = bytes(chunk)
        except OSError:
            raise
        except Exception as e:
            sync_message = _sync_result_message(e)
            raise OSError(sync_message or f"Error reading from file: {e}") from e

        # Cache before the abort check: the source has consumed this chunk, so
        # a reader left open by a failed abort close must replay it on rewind.
        if chunk and self._cache_rewindable_reads:
            cap = self._max_rewind_cache_size
            if cap is not None and len(self._compressed_cache) + len(chunk) > cap:
                self._compressed_cache.clear()
                self._cache_rewindable_reads = False
            else:
                self._compressed_cache.extend(chunk)
        self._check_read_call_not_aborted()
        return chunk

    async def _checkpoint_inline_reads(self) -> None:
        """Yield once if enough was decoded inline since a read last yielded.

        Called before a chunk is taken from the source or the replay cache, so
        a cancellation here has no effect on either and the reader stays
        usable. A context exit can abort the call while it is suspended.
        """
        decoder = cast(GzipDecoder, self._decoder)
        taken, decoded = decoder._compressed_size, decoder._uncompressed_size
        if (
            decoded - self._inline_read_out_mark >= _INLINE_READ_BYTES_CHECKPOINT
            or taken - self._inline_read_in_mark >= _INLINE_READ_BYTES_CHECKPOINT
            or self._inline_read_chunks >= _INLINE_READ_CHUNKS_CHECKPOINT
        ):
            self._inline_read_in_mark = taken
            self._inline_read_out_mark = decoded
            self._inline_read_chunks = 0
            await _cooperative_checkpoint()
            self._check_read_call_not_aborted()
        self._inline_read_chunks += 1

    def _poison_source(self) -> None:
        """Reject uncertain consumption, including replay across missing input."""
        self._pending_compressed_chunk = None
        self._compressed_cache.clear()
        self._replay_offset = None
        self._cache_rewindable_reads = False
        if self._decoder is not None:
            self._poison_read(self._decoder)

    async def _call_custom_source(self, method: str, *args: Any) -> Any:
        """Track a cooperative async call and classify uncertain consumption."""
        source = self._file
        before = _source_position(source)
        self._source_owner = asyncio.current_task()
        self._source_abort_requested = False
        try:
            result = getattr(source, method)(*args)
            if method == "read" or hasattr(result, "__await__"):
                try:
                    result = await result
                except TypeError as error:
                    # ``result`` is still what the source returned.
                    _explain_sync_result(error, result, method)
                    raise
            return result
        except BaseException:
            if before is None or _source_position(source) != before:
                self._poison_source()
            if self._source_abort_requested:
                self._check_read_call_not_aborted()
            raise
        finally:
            if self._source_abort_requested:
                # Context exit requested exactly one cancellation of this task
                # (converted above to "read aborted"). Consume that request
                # however the call ended, even if the source swallowed the
                # cancellation, so asyncio.timeout() and TaskGroup still
                # classify correctly; outside counts remain with the caller.
                owner = self._source_owner
                if owner is not None:
                    owner.uncancel()
            self._source_owner = None
            # Allocate a completion notification only when exceptional context
            # exit actually needs one; ordinary custom reads need no Future.
            waiter = self._source_work
            self._source_work = None
            if waiter is not None and not waiter.done():
                waiter.set_result(None)

    async def _call_native_source(self, method: str, *args: Any) -> Any:
        """Retain native completion and input independently of executor cancellation."""
        source = self._file
        loop = asyncio.get_running_loop()
        if source._loop is not loop:
            raise RuntimeError("aiofiles source belongs to a different event loop")
        call = _NativeSourceCall(source._file, method, args, loop)
        # Preserve aiofiles' loop/executor policy. The worker-owned call record,
        # rather than this cancellable notification, proves native completion.
        work = loop.run_in_executor(source._executor, call)
        self._source_native_call = call
        try:
            return await work
        except asyncio.CancelledError as cancellation:
            try:
                await _settle_before_cancel(call.completion(cancel_pending=True))
            except asyncio.CancelledError:
                # Repeated cancellation cannot replace the first outcome or
                # interrupt settlement; _settle_before_cancel has finished it.
                pass
            if call.prevented:
                raise cancellation
            try:
                result = call.result()
            except BaseException as failure:
                if not call.no_effect:
                    self._poison_source()
                raise cancellation from failure
            else:
                if method == "read":
                    # Keep consumed input whatever the read health: an abort
                    # whose close fails leaves the reader open for recovery.
                    # Closing clears it.
                    if not self._is_closed:
                        self._pending_compressed_chunk = result
                else:
                    # A cancelled rewind cannot leave old codec state aligned
                    # with a new physical cursor, even if the seek succeeded.
                    self._poison_source()
            raise cancellation
        except BaseException:
            if not call.no_effect:
                self._poison_source()
            raise
        finally:
            self._source_native_call = None

    async def _call_custom_sink(self, call: str, method: str, *args: Any) -> Any:
        """Track a cooperative sink call so context exit can settle it.

        Mirrors :meth:`_call_custom_source`: exceptional context exit cancels
        the owning task and waits for this call's ``finally`` boundary before
        closing the sink, so the sink is never touched after it is closed.
        """
        sink = self._file
        self._source_owner = asyncio.current_task()
        self._source_abort_requested = False
        try:
            result = getattr(sink, method)(*args)
            if method == "write" or hasattr(result, "__await__"):
                result = await result
            return result
        except BaseException:
            if self._source_abort_requested:
                self._raise_write_call_aborted(call)
            raise
        finally:
            if self._source_abort_requested:
                # Context exit requested exactly one cancellation; consume it
                # however the call ended (see _call_custom_source).
                owner = self._source_owner
                if owner is not None:
                    owner.uncancel()
            self._source_owner = None
            waiter = self._source_work
            self._source_work = None
            if waiter is not None and not waiter.done():
                waiter.set_result(None)

    async def _call_native_sink(self, method: str, *args: Any) -> Any:
        """Retain native sink completion independently of executor cancellation.

        Cancellation and context exit both wait for a started native call to
        finish its last file access; a queued call that has not started is
        prevented, so the file is never touched after close.
        """
        sink = self._file
        loop = asyncio.get_running_loop()
        if sink._loop is not loop:
            raise RuntimeError("aiofiles sink belongs to a different event loop")
        call = _NativeSourceCall(sink._file, method, args, loop, track_position=False)
        work = loop.run_in_executor(sink._executor, call)
        self._source_native_call = call
        try:
            return await work
        except asyncio.CancelledError as cancellation:
            try:
                await _settle_before_cancel(call.completion(cancel_pending=True))
            except asyncio.CancelledError:
                # Repeated cancellation cannot interrupt settlement.
                pass
            raise cancellation
        finally:
            self._source_native_call = None

    async def _cleanup_failed_enter(
        self,
        file: Any,
        owns_file: bool,
        encoder: Optional[GzipEncoder],
        decoder: Optional[GzipDecoder],
    ) -> None:
        """Dispose unpublished codecs and the resource owned by this opener."""
        if encoder is not None:
            encoder.discard()
        if decoder is not None:
            decoder.discard()
        if file is not None and owns_file and callable(getattr(file, "close", None)):
            await _initial_call(file, "close")

    async def flush(self) -> None:
        """
        Flush any buffered compressed data to the file.

        In write/append mode, this forces any buffered compressed data to be
        written to the underlying file. Note that this does NOT write the gzip
        trailer - use close() for that.

        In read mode, and on a handle that has not been opened yet, this is a
        no-op.

        Examples:
            async with AsyncGzipBinaryFile("file.gz", "wb") as f:
                await f.write(b"Hello")
                await f.flush()  # Ensure data is written
                await f.write(b" World")
        """
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")

        if not self._writing_mode:
            if self._read_call_active:
                self._check_read_call_usable()
            return

        if self._write_broken:
            # Pretending the flush succeeded would tell the caller their
            # bytes are safely on disk when the member is already torn.
            self._raise_write_broken()

        if self._file is not None:
            with self._write_call as encoder:
                await self._flush_writer(encoder)

    async def _flush_writer(self, encoder: GzipEncoder) -> None:
        """Drive one reserved encoder flush and normalize its failures."""
        operation = encoder.flush()
        try:
            for flushed_data in operation:
                await self._write_all(flushed_data, "flush")

            # Also flush the underlying file if it has a flush method.
            sink = self._file
            if self._write_broken:
                self._raise_write_call_aborted("flush")
            if _is_native_source(sink, "flush"):
                await self._call_native_sink("flush")
            elif callable(getattr(sink, "flush", None)):
                await self._call_custom_sink("flush", "flush")

            # See write(): exceptional context exit can close the sink while
            # this reserved call is awaiting it. Never report that as a
            # successful durability boundary for an unterminated member.
            if self._is_closed or self._write_broken:
                self._raise_write_call_aborted("flush")
        except asyncio.CancelledError:
            self._write_broken = True
            encoder.discard()
            raise
        except OSError as error:
            self._write_broken = True
            encoder.discard()
            if str(error).startswith("Unexpected error during compression flush:"):
                detail = error.__cause__ if error.__cause__ is not None else error
                raise OSError(f"Unexpected error during flush: {detail}") from error
            raise
        except Exception as error:
            self._write_broken = True
            encoder.discard()
            raise OSError(f"Unexpected error during flush: {error}") from error
        except BaseException:
            self._write_broken = True
            encoder.discard()
            raise

    async def close(self) -> None:
        """Flushes any remaining compressed data and closes the file."""
        async with self._close_lock:
            if self._opening:
                raise ConcurrentOperationError(
                    "close() called while open() is in progress"
                )
            await self._close_locked()

    @_closes_handle
    async def aclose(self) -> None:
        """Alias of :meth:`close`, so ``contextlib.aclosing()`` works."""
        await self.close()

    async def _close_locked(self) -> None:
        """Finalize and close while the binary close lock is held."""
        if self._is_closed:
            return
        if self._read_call_active:
            self._check_read_call_usable()
        if self._writing_mode:
            self._check_write_call_available()

        # Mark as closed immediately to prevent concurrent close attempts. A
        # failing closed observer must not skip finalization or cleanup.
        observer_error: Optional[BaseException] = None
        try:
            self._mark_closed()
        except BaseException as error:
            observer_error = error
        try:
            await self._finish_close()
        except BaseException as primary:
            if observer_error is None:
                raise
            selected = _observer_failure_outcome(primary, observer_error)
            if selected is primary:
                raise
            # An interrupt from the observer outranks the ordinary cleanup
            # error, which stays attached as its context (not its cause).
            raise selected  # noqa: B904
        if observer_error is not None:
            raise observer_error

    async def _finish_close(self) -> None:
        """Finalize the codec and close owned resources after closure is latched."""
        close_file = (
            self._file
            if self._file is not None and (self._owns_file or self._closefd)
            else None
        )
        write_failed = False
        try:
            if self._writing_mode and self._file is not None and not self._write_broken:
                encoder = self._encoder
                if encoder is None:
                    raise RuntimeError("gzip writer encoder is not initialized")
                for final_data in encoder.finish():
                    await self._write_all(final_data)
        except BaseException:
            write_failed = True
            self._write_broken = True
            if self._encoder is not None:
                self._encoder.discard()
            raise
        finally:
            if self._writing_mode and self._write_broken and self._encoder is not None:
                # A torn member must never receive a seemingly valid trailer.
                self._encoder.discard()
            if not self._writing_mode and self._decoder is not None:
                self._decoder.discard()
            if close_file is not None:
                # Close only if we own it or closefd=True. Preserve a prior
                # final-write exception if close() also fails.
                try:
                    await self._close_underlying(close_file)
                except asyncio.CancelledError:
                    raise
                except BaseException:
                    if not write_failed:
                        raise

    async def _abort_active_call_on_exit(self) -> None:
        """Close resources without touching a codec operation owned elsewhere."""
        async with self._close_lock:
            if self._opening:
                raise ConcurrentOperationError(
                    "context exit called while open() is in progress"
                )
            if self._is_closed:
                return
            observer_error: Optional[BaseException] = None
            if self._writing_mode:
                self._write_broken = True
            else:
                try:
                    self._break_read_on_abort()
                except BaseException as error:
                    observer_error = error
            try:
                await self._finish_abort()
            except BaseException as primary:
                if observer_error is None:
                    raise
                selected = _observer_failure_outcome(primary, observer_error)
                if selected is primary:
                    raise
                # An interrupt from the observer outranks the ordinary cleanup
                # error, which stays attached as its context (not its cause).
                raise selected  # noqa: B904
            if observer_error is not None:
                raise observer_error

    async def _finish_abort(self) -> None:
        """Settle active work and close resources after an abort is committed.

        Runs under the close lock taken by ``_abort_active_call_on_exit``.
        """
        work = self._source_work
        owner = self._source_owner
        if owner is not None:
            # Supported custom sources and sinks finish all activity before
            # read/seek/write/flush returns or raises. Cancel that call and
            # wait for its finally boundary before invoking close on the file.
            self._source_abort_requested = True
            if work is None:
                work = asyncio.get_running_loop().create_future()
                self._source_work = work
            owner.cancel()
        elif self._source_native_call is not None:
            work = self._source_native_call.completion()
        pending: Optional[asyncio.CancelledError] = None
        if work is not None:
            try:
                await _settle_before_cancel(work)
            except asyncio.CancelledError as cancellation:
                # Settlement has finished the active call, so the file can
                # still be released before the cancellation propagates.
                pending = cancellation
            except Exception:
                # The read/seek owner observes the native failure. Its
                # settlement still permits this context to release the file.
                pass
        close_file = (
            self._file
            if self._file is not None and (self._owns_file or self._closefd)
            else None
        )
        cancelled_after_close: Optional[asyncio.CancelledError] = None
        if close_file is not None:
            # Do not latch closed until resource cleanup actually succeeds.
            # A failure, or a cancellation not proven to follow a successful
            # close, leaves the broken handle reportably open so an explicit
            # close() can retry the underlying close.
            try:
                if _is_native_source(close_file, "close"):
                    work = _submit_native(close_file, "close")
                    try:
                        await _settle_before_cancel(work)
                    except asyncio.CancelledError as cancellation:
                        # The native close has settled. Latch closure only on
                        # proof that it returned normally, then propagate
                        # (BC13).
                        if work.cancelled() or work.exception() is not None:
                            raise
                        cancelled_after_close = cancellation
                else:
                    await self._close_underlying(close_file)
            except Exception as failure:
                if pending is None:
                    raise
                # The cancellation keeps precedence, caused by the failed
                # close, which leaves the handle open for a retry (BC13).
                raise pending from failure
        if cancelled_after_close is None:
            cancelled_after_close = pending
        try:
            self._mark_closed()
        except BaseException as observer_error:
            if cancelled_after_close is None:
                raise
            raise _observer_failure_outcome(cancelled_after_close, observer_error)  # noqa: B904
        finally:
            # A reservation released before closure saw an open handle and
            # kept the decoder; one still active discards it on release.
            # Either way a closed reader never keeps its codec state.
            if (
                not self._writing_mode
                and not self._read_call_active
                and self._decoder is not None
            ):
                self._decoder.discard()
        if cancelled_after_close is not None:
            raise cancelled_after_close

    @staticmethod
    async def _close_underlying(file: Any) -> None:
        """Close an owned underlying object, awaiting async close methods."""
        if _is_native_source(file, "close"):
            # aiofiles' close() is a cancellable executor job: cancelling it
            # while queued meant the file was never closed. Settle the native
            # close before cancellation propagates (BC13).
            await _settle_before_cancel(_submit_native(file, "close"))
            return
        close_method = getattr(file, "close", None)
        if callable(close_method):
            result = close_method()
            if hasattr(result, "__await__"):
                await result

    def __aiter__(self) -> "AsyncGzipBinaryFile":
        """Make AsyncGzipBinaryFile iterable over newline-delimited chunks."""
        return self

    async def __anext__(self) -> bytes:
        """Return the next line from the binary stream."""
        if self._is_closed:
            raise StopAsyncIteration
        line = await self.readline()
        if line == b"":
            raise StopAsyncIteration
        return line
