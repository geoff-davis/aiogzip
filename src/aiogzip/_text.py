"""Text gzip stream implementation."""

import asyncio
import codecs
import io
import operator
import os
import re
import secrets
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Any,
    AsyncIterator,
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

from . import _engine
from ._binary import AsyncGzipBinaryFile, ConcurrentOperationError
from ._codec_async import _WriteBudget
from ._common import (
    _DEFAULT_BATCH_HINT,
    _MAX_CHUNK_SIZE,
    WithAsyncRead,
    WithAsyncReadWrite,
    WithAsyncWrite,
    _check_can_open,
    _closes_handle,
    _Filename,
    _format_file_repr,
    _normalize_mtime,
    _parse_mode_tokens,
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

# Keepends line splitters for the single-character terminator modes. Each match
# consumes a run of non-terminator characters up to and including one terminator,
# so ``"".join(pattern.findall(region)) == region`` whenever ``region`` ends on a
# terminator. NOTE: this deliberately does NOT use ``str.splitlines()``, which
# also breaks on \v, \f, \x1c-\x1e, \x85, U+2028, and U+2029 -- characters a
# text-file readline must treat as ordinary content, not line breaks.
_LINE_RE_LF = re.compile(r"[^\n]*\n")
_LINE_RE_CR = re.compile(r"[^\r]*\r")

# Characters str.splitlines() breaks on that are ordinary content for the
# single-character terminator modes. When none of them appear in a region
# that ends on the terminator, C-level str.splitlines(keepends=True) produces
# exactly the same list as the keepends regex, ~1.4x faster. Each membership
# test is a C-speed scan, so the guard costs far less than the regex pass.
_SPLITLINES_UNSAFE_LF = "\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"
_SPLITLINES_UNSAFE_CR = "\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"


@dataclass(slots=True)
class _TextBufferOrigin:
    """Replay checkpoint for the buffered text: where it began and what to skip.

    The handle's live origin is updated in place; an unpublished-read origin is
    an independent object, and rollback keeps an immutable field tuple. decoder_state follows the codecs
    getstate() contract, an immutable (bytes, int), so copies may share it.
    """

    byte_offset: int
    decoder_state: Tuple[Any, int]
    trailing_cr: bool
    seen_newline_types: int
    chars_to_skip: int

    def restore(self, saved: "_OriginFields") -> None:
        (
            self.byte_offset,
            self.decoder_state,
            self.trailing_cr,
            self.seen_newline_types,
            self.chars_to_skip,
        ) = saved


# A rollback copy of the origin's fields, in declaration order. An immutable
# tuple cannot alias the live origin, and building one inline costs less than
# constructing an object on every readlines() call.
_OriginFields = Tuple[int, Tuple[Any, int], bool, int, int]

# A failed seek's rollback copy of the text read state: poison latch, decoder
# state, decoder byte position, trailing CR, newline flags, buffer, buffer
# offset, pending lines, pending index and origin fields.
_SeekState = Tuple[
    bool, Tuple[Any, int], int, bool, int, str, int, List[str], int, _OriginFields
]


class _TextReadReservation:
    """Pair one text-state read reservation across every exit path.

    This wrapper deliberately has no second waiter. Every suspension while it
    is held occurs inside a binary read, whose reservation is visible to the
    binary context-exit waiter; text decoding and publication are synchronous
    after that await returns. Keep that invariant when adding text read awaits.
    """

    __slots__ = ("_file",)

    def __init__(self, file: "AsyncGzipTextFile") -> None:
        self._file = file

    def __enter__(self) -> None:
        file = self._file
        if file._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        file._check_text_read_call_available()
        file._read_call_active = True

    def __exit__(self, *exc_info: object) -> None:
        self._file._read_call_active = False
        self._file._pending_read_origin = None


class _TextWriteReservation:
    """Pair one text-state write reservation across every exit path.

    As on the read side, every suspension while held is a binary writer call,
    so clean context exit waits through the binary reservation rather than a
    duplicate text-layer waiter.
    """

    __slots__ = ("_file",)

    def __init__(self, file: "AsyncGzipTextFile") -> None:
        self._file = file

    def __enter__(self) -> None:
        file = self._file
        file._check_text_write_call_available()
        file._write_call_active = True

    def __exit__(self, *exc_info: object) -> None:
        self._file._write_call_active = False


class AsyncGzipTextFile:
    """
    An asynchronous gzip file reader/writer for text data.

    This class wraps AsyncGzipBinaryFile and provides text mode operations
    with proper UTF-8 handling for multi-byte characters.

    Features:

    - Full compatibility with gzip.open() file format
    - Text mode with automatic encoding/decoding
    - Proper handling of multi-byte UTF-8 characters
    - Line-by-line iteration support
    - Async context manager support

    Basic usage:

    ```python
    # Write text data
    async with AsyncGzipTextFile("data.gz", "wt") as f:
        await f.write("Hello, World!")  # String input

    # Read text data
    async with AsyncGzipTextFile("data.gz", "rt") as f:
        text = await f.read()  # Returns string

    # Line-by-line iteration
    async with AsyncGzipTextFile("data.gz", "rt") as f:
        async for line in f:
            print(line.strip())

    # Imperative lifecycle when `async with` is impractical
    f = AsyncGzipTextFile("data.gz", "rt")
    await f.open()
    try:
        text = await f.read()
    finally:
        await f.close()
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
        mode: One of ``r``, ``w``, ``x`` or ``a``, with an optional ``t``.
            The default is ``"rt"``. A ``b`` raises ``ValueError``; use
            ``open()`` or ``AsyncGzipBinaryFile`` for binary. A ``+`` is
            accepted but does not make the handle both readable and
            writable. Raises ``TypeError`` if it is not a string and
            ``ValueError`` if it is not a valid mode.
        chunk_size: Reading: the number of compressed bytes requested from
            the file or ``fileobj`` in each read. Writing: the batch size of
            ``writelines()``, in characters. From 1 to 134217728 (128 MiB);
            the default is 262144 (256 KiB). It is not a memory limit.
            Raises ``TypeError`` if it is not an ``int`` and ``ValueError``
            if it is out of range.
        encoding: The name of the text encoding. The default is
            ``"utf-8"``, and ``None`` means the default. Raises
            ``ValueError`` for the empty string and ``LookupError`` for an
            unknown encoding.
        errors: The name of the codec error handler, such as ``"strict"``,
            ``"replace"`` or ``"ignore"``, used for decoding on a reader
            and encoding on a writer. The default is ``"strict"``, and
            ``None`` means the default. Raises ``TypeError`` if it is
            neither a ``str`` nor ``None``. The name itself is not checked
            here: an unknown name raises ``LookupError`` from the first
            read or write that meets an encoding or decoding error.
        newline: One of ``None``, ``""``, ``"\\n"``, ``"\\r"`` or
            ``"\\r\\n"``, with the same meaning as in ``io.TextIOWrapper``.
            With the default, ``None``, a reader returns ``\\r\\n`` and
            ``\\r`` as ``\\n`` and a writer writes ``\\n`` as
            ``os.linesep``. Pass ``""`` or ``"\\n"`` to write text
            unchanged on every platform. Raises ``ValueError`` for any
            other string.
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
            decompressed bytes (not characters) the reader will produce in
            one pass through the stream; crossing it raises ``OSError``
            from the read. A positive integer; the default, ``None``, sets
            no limit. Raises ``TypeError`` if it is not an ``int`` or
            ``None`` and ``ValueError`` if it is below 1.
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
            ``AIOGZIP_ENGINE=stdlib`` has not disabled it;
            otherwise it warns (``UserWarning``) when the handle is
            constructed and uses zlib. The default is ``False``. Raises ``TypeError``
            for any value other than ``True`` or ``False``.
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
        "_mode_op",
        "_mode_plus",
        "_writing_mode",
        "_chunk_size",
        "_encoding",
        "_errors",
        "_newline",
        "_compresslevel",
        "_header_mtime",
        "_header_filename_override",
        "_external_file",
        "_closefd",
        "_binary_mode",
        "_binary_file",
        "_is_closed",
        "_opening",
        "_close_complete",
        "_close_lock",
        "_read_call_active",
        "_pending_read_origin",
        "_read_poison_seen",
        "_write_call_active",
        "_read_call",
        "_write_call",
        "_decoder",
        "_encoder",
        "_encoder_used",
        "_text_buffer",
        "_text_buffer_offset",
        "_trailing_cr",
        "_seen_newline_types",
        "_decoder_byte_position",
        "_cookie_nonce",
        "_buffer_origin",
        "_universal_newlines",
        "_max_decompressed_size",
        "_max_members",
        "_max_rewind_cache_size",
        "_strict_size",
        "_fast_compress",
        "_line_term",
        "_line_split_re",
        "_splitlines_unsafe",
        "_pending_lines",
        "_pending_idx",
    )

    # Bit flags tracking which newline *styles* the stream has emitted so
    # far, mirroring the tuple reported by TextIOWrapper.newlines.
    # Combined with `7 & ~seen` to ask "which styles are still missing?"
    # when deciding whether a pending \r can be treated as standalone.
    _SEEN_CR = 1
    _SEEN_LF = 2
    _SEEN_CRLF = 4
    _COOKIE_VERSION = 2
    # The decoder flag follows the header as a length-prefixed signed integer:
    # CJK decoders report states wider than 32 bits (ISO-2022-KR, for one).
    _COOKIE_HEADER = struct.Struct(">BQQQBBBI")
    # When the decoded-text head offset crosses this, drop the consumed
    # prefix so the Python str buffer does not grow unbounded. Smaller
    # than the binary buffer because each char can cost 1-4 bytes of
    # internal storage.
    _TEXT_COMPACTION_THRESHOLD = 16384
    # Upper bound on how many characters of complete lines are bulk-split into
    # _pending_lines per refill. Without it, a large chunk_size (up to the
    # 128 MiB max) full of tiny lines would materialize millions of line
    # strings at once. 256 KiB matches the default chunk_size, so the common
    # case still splits a whole chunk in a single pass.
    _LINE_BATCH_CHARS = 256 * 1024
    # Default characters-per-batch for iter_batches(); shared with the binary
    # handle, which counts bytes.
    DEFAULT_BATCH_HINT = _DEFAULT_BATCH_HINT

    def __init__(
        self,
        filename: _Filename,
        mode: str = "rt",
        chunk_size: int = AsyncGzipBinaryFile.DEFAULT_CHUNK_SIZE,
        encoding: Optional[str] = "utf-8",
        errors: Optional[str] = "strict",
        newline: Union[str, None] = None,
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

        # Validate text-specific parameters
        if encoding is None:
            encoding = "utf-8"
        if not encoding:
            raise ValueError("Encoding cannot be empty")
        if errors is None:
            errors = "strict"
        elif not isinstance(errors, str):
            raise TypeError(f"errors must be str or None, not {type(errors).__name__}")
        if newline not in {None, "", "\n", "\r", "\r\n"}:
            raise ValueError(f"illegal newline value: {newline}")

        mode_op, saw_b, saw_t, plus = _parse_mode_tokens(mode)
        if saw_b:
            raise ValueError("Text mode cannot include binary ('b')")
        # _parse_mode_tokens guarantees mode_op is one of r/w/a/x here.

        self._filename = filename
        # The normalized form, whatever order or defaults the caller used.
        self._mode = f"{mode_op}t{'+' if plus else ''}"
        self._mode_op = mode_op
        self._mode_plus = plus
        self._writing_mode = mode_op in {"w", "a", "x"}
        _validate_compresslevel(compresslevel)
        self._chunk_size = chunk_size
        self._encoding = encoding
        self._errors = errors
        self._newline = newline
        self._compresslevel = compresslevel
        self._header_mtime = _normalize_mtime(mtime)
        self._header_filename_override = _validate_original_filename(original_filename)
        self._external_file = fileobj
        self._closefd = (
            validated_closefd if validated_closefd is not None else fileobj is None
        )

        # Determine the underlying binary file mode
        self._binary_mode = f"{mode_op}b"
        if plus:
            self._binary_mode += "+"

        self._binary_file: Optional[AsyncGzipBinaryFile] = None
        self._opening = False
        self._is_closed: bool = False
        self._close_complete: bool = False
        self._close_lock = asyncio.Lock()
        self._read_call_active: bool = False
        self._pending_read_origin: Optional[_TextBufferOrigin] = None
        # One-way hint, not a health copy: set when binary reports poison and
        # cleared only when text rewinds. It lets a healthy hot-path call skip
        # the binary query; every decision it gates asks binary's authority.
        self._read_poison_seen: bool = False
        self._write_call_active: bool = False
        self._read_call = _TextReadReservation(self)
        self._write_call = _TextWriteReservation(self)

        # Decoder and buffer state. Constructed eagerly so an invalid
        # `encoding` raises LookupError at call site, matching stdlib
        # io.TextIOWrapper and codecs.getincrementaldecoder semantics.
        self._decoder = codecs.getincrementaldecoder(self._encoding)(
            errors=self._errors
        )
        self._encoder = (
            codecs.getincrementalencoder(self._encoding)(errors=self._errors)
            if self._writing_mode
            else None
        )
        self._encoder_used: bool = False
        self._text_buffer: str = ""  # Backing store for buffered decoded text
        self._text_buffer_offset: int = 0  # Start of unread text within _text_buffer
        self._trailing_cr: bool = False  # Track if last decoded chunk ended with \r
        self._seen_newline_types: int = 0
        # Binary-layer offset of the last byte fed to the incremental decoder.
        # Reads made directly on the public `buffer` accessor advance the
        # binary position without going through the decoder, so this frontier
        # is what plain-position bookkeeping must compare against.
        self._decoder_byte_position: int = 0
        self._cookie_nonce: int = secrets.randbits(64)
        self._buffer_origin = _TextBufferOrigin(
            0, self._decoder.getstate(), False, 0, 0
        )
        self._universal_newlines: bool = newline in {None, ""}
        self._max_decompressed_size: Optional[int] = max_decompressed_size
        self._max_members: Optional[int] = max_members
        self._max_rewind_cache_size: Optional[int] = max_rewind_cache_size
        self._strict_size = validated_strict_size
        self._fast_compress = validated_fast_compress
        if (
            self._writing_mode
            and self._fast_compress
            and not _engine.have_fast_engine()
        ):
            # Warn here, as the binary handle does, so the warning names the
            # code that asked for fast compression. open() silences the
            # binary file's own warning.
            _engine.warn_fast_compress_fallback()

        # Batched line iteration: for the single-character terminator modes we
        # bulk-split a decoded chunk into whole lines once (C-speed) and serve
        # them from _pending_lines, advancing _text_buffer_offset per line so
        # tell()/seek() bookkeeping stays identical to consuming one at a time.
        # `_line_term` is None for the modes that need cross-boundary handling
        # ('' look-ahead, '\r\n'), which keep the per-line buffer-scan path.
        if newline in self._FAST_READLINE_NEWLINES:
            self._line_term: Optional[str] = "\r" if newline == "\r" else "\n"
            # Keep this annotation unsubscripted because the compiled-pattern
            # type is an implementation detail and gains nothing from a more
            # specific runtime annotation here.
            self._line_split_re: Optional[re.Pattern] = (
                _LINE_RE_CR if newline == "\r" else _LINE_RE_LF
            )
            self._splitlines_unsafe: Optional[str] = (
                _SPLITLINES_UNSAFE_CR if newline == "\r" else _SPLITLINES_UNSAFE_LF
            )
        else:
            self._line_term = None
            self._line_split_re = None
            self._splitlines_unsafe = None
        self._pending_lines: List[str] = []
        self._pending_idx: int = 0

    async def open(self) -> "AsyncGzipTextFile":
        """Open the file for I/O and return ``self``.

        This performs the same initialization as entering the async context
        manager, for callers who prefer an explicit try/finally over ``async
        with``::

            f = AsyncGzipTextFile("data.txt.gz", "rt")
            await f.open()
            try:
                text = await f.read()
            finally:
                await f.close()

        Raises:
            ValueError: if the file is already open, or has already been closed
                (a closed instance cannot be reopened, matching io objects).
        """
        if self._opening:
            raise ConcurrentOperationError("open() is already in progress")
        _check_can_open(self._is_closed, self._binary_file is not None)
        self._opening = True
        try:
            filename = os.fspath(self._filename) if self._filename is not None else None
            # __init__ has already warned if fast compression was asked for
            # and zlib-ng is unavailable. The binary file would warn again,
            # so in that case it is asked for what the fallback gives anyway:
            # stdlib zlib.
            binary_file = AsyncGzipBinaryFile(
                filename=filename,
                mode=self._binary_mode,
                chunk_size=self._chunk_size,
                compresslevel=self._compresslevel,
                mtime=self._header_mtime,
                original_filename=self._header_filename_override,
                fileobj=self._external_file,
                closefd=self._closefd,
                max_decompressed_size=self._max_decompressed_size,
                max_rewind_cache_size=self._max_rewind_cache_size,
                strict_size=self._strict_size,
                fast_compress=(self._fast_compress and _engine.have_fast_engine()),
                max_members=self._max_members,
            )
            try:
                await binary_file.open()
            except BaseException as failure:
                try:
                    await binary_file.close()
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
            binary_file._attach_text_observers(
                closed=self._mark_binary_closed,
                poisoned=self._mark_binary_read_poisoned,
                owner=(_type_name(self), self._mode),
            )
            self._binary_file = binary_file
            return self
        finally:
            self._opening = False

    def __await__(self) -> Generator[Any, None, Self]:
        """Open the file and return it: ``f = await aiogzip.open(path)``.

        Equivalent to ``await f.open()``, including the errors it raises.
        """
        yield from self.open().__await__()
        return self

    async def __aenter__(self) -> "AsyncGzipTextFile":
        """Enter the async context manager, opening the file if needed.

        A handle that is already open is entered as it is, so ``async with
        await aiogzip.open(path) as f:`` works.
        """
        if self._binary_file is not None and not self._opening and not self._is_closed:
            return self
        return await self.open()

    async def __aexit__(
        self,
        exc_type: Optional[type],
        exc_val: Optional[BaseException],
        exc_tb: Optional[Any],
    ) -> None:
        """Exit the context manager, flushing and closing the file."""
        binary_file = self._binary_file
        if binary_file is None:
            if self._opening and exc_val is not None:
                # Match binary exceptional exit: preserve the body's failure.
                # The concurrent opener still owns its unpublished resource;
                # this exit neither releases it nor reports it closed.
                return
            await self.close()
            return
        try:
            await binary_file._close_on_context_exit(self.close, exc_val)
        finally:
            self._sync_closed_from_binary()

    # Sync-protocol stubs. Without these, ``with`` / ``for`` fail with generic
    # "does not support the context manager protocol" / "is not iterable"
    # TypeErrors; these raise the same type but tell the caller the fix.
    def __enter__(self) -> NoReturn:
        raise TypeError(
            "AsyncGzipTextFile must be used with 'async with', not 'with' "
            "(e.g. \"async with aiogzip.open(path, 'rt') as f:\")"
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
            "AsyncGzipTextFile must be used with 'async with', not 'with' "
            "(e.g. \"async with aiogzip.open(path, 'rt') as f:\")"
        )

    def __iter__(self) -> NoReturn:
        raise TypeError(
            "AsyncGzipTextFile must be iterated with 'async for', not 'for' "
            '(e.g. "async for line in f:")'
        )

    def __repr__(self) -> str:
        return _format_file_repr(self)

    # File API compatibility helpers
    async def tell(self) -> int:
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._writing_mode:
            # A writer never feeds the decoder, whose initial state is
            # non-zero for BOM and stateful encodings; it says nothing about
            # the position.
            return self._binary_file._position
        origin = self._pending_read_origin
        if origin is not None:
            # Local fragments have advanced the decoder, but have not yet
            # published text. Replay their origin plus any consumed prefix.
            if (
                origin.decoder_state == (b"", 0)
                and not origin.trailing_cr
                and not origin.chars_to_skip
            ):
                return origin.byte_offset
            return self._encode_cookie(
                origin_offset=origin.byte_offset,
                decoder_state=origin.decoder_state,
                trailing_cr=origin.trailing_cr,
                seen_newlines=origin.seen_newline_types,
                chars_to_skip=origin.chars_to_skip,
            )
        decoder_state = self._decoder.getstate()
        if self._can_use_plain_position(decoder_state):
            return self._binary_file._position

        if self._buffered_text_len() > 0:
            live = self._buffer_origin
            origin_offset = live.byte_offset
            decoder_state = live.decoder_state
            trailing_cr = live.trailing_cr
            seen_newlines = live.seen_newline_types
            chars_to_skip = live.chars_to_skip + self._text_buffer_offset
        else:
            origin_offset = self._binary_file._position
            decoder_state = self._decoder.getstate()
            trailing_cr = self._trailing_cr
            seen_newlines = self._seen_newline_types
            chars_to_skip = 0

        return self._encode_cookie(
            origin_offset=origin_offset,
            decoder_state=decoder_state,
            trailing_cr=trailing_cr,
            seen_newlines=seen_newlines,
            chars_to_skip=chars_to_skip,
        )

    async def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        offset = operator.index(offset)
        if self._read_call_active:
            self._check_text_read_call_available()
        if whence == os.SEEK_CUR:
            if offset != 0:
                raise io.UnsupportedOperation("can't do nonzero cur-relative seeks")
            return await self.tell()
        if whence == os.SEEK_END:
            if offset != 0:
                raise io.UnsupportedOperation("can't do nonzero end-relative seeks")
            if self._mode_op != "r":
                # A writer is always at its end.
                return await self.tell()
            await self.read()
            return await self.tell()
        if whence != os.SEEK_SET:
            raise ValueError("Invalid whence value")
        if self._mode_op != "r":
            # A text writer cannot be repositioned. Only the seek that moves
            # nowhere succeeds, as it does for io.TextIOWrapper.
            position = await self.tell()
            if offset == position:
                return position
            raise io.UnsupportedOperation(
                "text seek in write mode supports only the current position"
            )

        binary_file = self._binary_file
        with self._read_call:
            if offset < 0:
                (
                    origin_offset,
                    decoder_state,
                    trailing_cr,
                    seen_newlines,
                    chars_to_skip,
                ) = self._decode_cookie(offset)
            # A failed seek never leaves text over a moved cursor (BC11).
            # With the binary read cursor in place no input was consumed, so
            # text state is restored if binary health still allows it, as
            # after a no-effect source failure (BC2); a failure that poisoned
            # the binary reader keeps that policy. A moved cursor leaves text
            # at an unknown position.
            cursor = binary_file._read_cursor()
            saved = self._seek_rollback_state()
            try:
                if offset > 0:
                    await self._seek_to_plain_position(offset)
                elif offset < 0:
                    await binary_file.seek(origin_offset)
                    self._read_poison_seen = False
                    self._decoder.setstate(decoder_state)
                    self._decoder_byte_position = origin_offset
                    self._trailing_cr = trailing_cr
                    self._seen_newline_types = seen_newlines
                    self._set_buffer("")
                    self._set_buffer_origin(
                        origin_offset=origin_offset,
                        decoder_state=decoder_state,
                        trailing_cr=trailing_cr,
                        seen_newlines=seen_newlines,
                    )
                    await self._replay_characters(chars_to_skip, strict=True)
                else:
                    await self._reset_to_start()
            except BaseException:
                if binary_file._read_cursor() != cursor:
                    self._invalidate_failed_seek()
                elif binary_file._can_restore_failed_read():
                    self._restore_seek_rollback_state(saved)
                raise
            return offset

    def _seek_rollback_state(self) -> _SeekState:
        """Capture the text read state a seek may replace before it consumes input."""
        origin = self._buffer_origin
        return (
            self._read_poison_seen,
            self._decoder.getstate(),
            self._decoder_byte_position,
            self._trailing_cr,
            self._seen_newline_types,
            self._text_buffer,
            self._text_buffer_offset,
            list(self._pending_lines),
            self._pending_idx,
            (
                origin.byte_offset,
                origin.decoder_state,
                origin.trailing_cr,
                origin.seen_newline_types,
                origin.chars_to_skip,
            ),
        )

    def _restore_seek_rollback_state(self, state: _SeekState) -> None:
        """Undo a failed seek that consumed no input; keep any poison latch."""
        (
            poison_seen,
            decoder_state,
            self._decoder_byte_position,
            self._trailing_cr,
            self._seen_newline_types,
            self._text_buffer,
            self._text_buffer_offset,
            self._pending_lines,
            self._pending_idx,
            origin_fields,
        ) = state
        self._read_poison_seen = poison_seen or self._read_poison_seen
        self._decoder.setstate(decoder_state)
        self._buffer_origin.restore(origin_fields)

    def _invalidate_failed_seek(self) -> None:
        """Refuse reads after a seek that failed part way (BC11).

        The buffered text, decoder and binary position no longer agree, and
        the target was not reached, so no read may continue until ``seek(0)``
        rewinds. Binary health records that; its observer latches this
        handle's poison flag and drops the buffered text.
        """
        self._set_buffer("")
        binary_file = self._binary_file
        if binary_file is not None and not binary_file.closed:
            binary_file._break_read_after_failed_text_seek()

    def fileno(self) -> int:
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        return self._binary_file.fileno()

    def isatty(self) -> bool:
        """Return True if the underlying stream is interactive."""
        if self._binary_file is None:
            return False
        return self._binary_file.isatty()

    def detach(self) -> Any:
        """Detach is unsupported to mirror gzip.GzipFile behavior."""
        raise io.UnsupportedOperation("detach")

    def truncate(self, size: Optional[int] = None) -> int:
        """Truncation is unsupported for gzip-compressed streams."""
        raise io.UnsupportedOperation("truncate")

    def raw(self) -> Any:
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        return self._binary_file.raw()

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
        if self._external_file is not None:
            return getattr(self._external_file, "name", None)
        if self._binary_file is None:
            return None
        return self._binary_file.name

    @property
    def mode(self) -> str:
        """Return the mode as a normalized string, such as ``"rt"``.

        The operation comes first, then ``"t"``, then ``"+"`` if it was given,
        so a file opened with ``"r"`` or ``"tr"`` reports ``"rt"``.
        """
        return self._mode

    @property
    def closed(self) -> bool:
        """Return True when this file has been closed."""
        if self._binary_file is not None:
            return self._binary_file.closed
        return self._is_closed

    def _sync_closed_from_binary(self) -> None:
        """Refresh the hot-path closed flag at a cold lifecycle boundary."""
        if self._binary_file is not None:
            self._is_closed = self._binary_file.closed

    def _mark_binary_closed(self) -> None:
        """Synchronize closure initiated through the exposed binary buffer."""
        self._is_closed = True

    def _mark_binary_read_poisoned(self, validation_failed: bool) -> None:
        """Latch that poison reached this handle; drop text a terminal error strands.

        Idempotent: binary may deliver one poisoning more than once.
        """
        self._read_poison_seen = True
        if not validation_failed:
            self._set_buffer("")

    def _check_text_read_call_available(self) -> None:
        """Reject an operation that could mutate active text decoder state."""
        if self._read_call_active:
            raise ConcurrentOperationError(
                "gzip text reader already has an active read call"
            )

    def _check_text_read_call_usable(self) -> None:
        """Reject overlapping text reads or terminal binary poison."""
        self._check_text_read_call_available()
        if self._read_poison_seen:
            self._check_text_read_usable()

    def _check_text_read_usable(self) -> None:
        """Reject terminal poison while allowing explicit validation salvage."""
        binary_file = self._binary_file
        if binary_file is None or binary_file._read_is_healthy():
            return
        if binary_file._has_validation_failure() and self._buffered_text_len() > 0:
            return
        binary_file._check_read_usable(allow_buffered=True)

    def _check_text_write_call_available(self) -> None:
        """Reject an operation that could mutate active text encoder state."""
        if self._write_call_active:
            raise ConcurrentOperationError(
                "gzip text writer already has an active write or flush call"
            )

    @property
    def encoding(self) -> str:
        """Return the configured text encoding."""
        return self._encoding

    @property
    def errors(self) -> str:
        """Return the configured text error handler."""
        return self._errors

    @property
    def newlines(self) -> Optional[Union[str, Tuple[str, ...]]]:
        """Return newline types observed while reading, like TextIOWrapper."""
        if self._seen_newline_types == 0:
            return None

        seen = []
        if self._seen_newline_types & self._SEEN_CR:
            seen.append("\r")
        if self._seen_newline_types & self._SEEN_LF:
            seen.append("\n")
        if self._seen_newline_types & self._SEEN_CRLF:
            seen.append("\r\n")

        if len(seen) == 1:
            return seen[0]
        return tuple(seen)

    @property
    def buffer(self) -> AsyncGzipBinaryFile:
        """Expose the underlying binary gzip stream."""
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        return self._binary_file

    @property
    def mtime(self) -> Optional[int]:
        """Return the latest parsed member timestamp from the binary layer."""
        if self._binary_file is None:
            return None
        return self._binary_file.mtime

    def readable(self) -> bool:
        return self._mode_op == "r"

    def writable(self) -> bool:
        return self._writing_mode

    def seekable(self) -> bool:
        if self._binary_file is None:
            return True
        return self._binary_file.seekable()

    async def write(self, data: str) -> int:
        """
        Encodes and writes text data to the file.

        Args:
            data: String to write

        Examples:
            async with AsyncGzipTextFile("file.gz", "wt") as f:
                await f.write("Hello, World!")  # String input
        """
        if not self._writing_mode:
            raise OSError("File not open for writing")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")

        if not isinstance(data, str):
            raise TypeError(f"write() argument must be str, not {type(data).__name__}")

        # Translate newlines according to Python's text I/O semantics
        text_to_encode = data
        if self._newline is None:
            # Translate \n to os.linesep on write
            text_to_encode = text_to_encode.replace("\n", os.linesep)
        elif self._newline in ("\n", "\r", "\r\n"):
            text_to_encode = text_to_encode.replace("\n", self._newline)
        else:
            # newline == '' means no translation; any other value treat as no translation
            pass

        # Keep the primitive encoder/sink body inline: both the reservation
        # context manager and a direct helper call exceeded the 5% small-write
        # threshold in pinned release measurements.
        # Parity: tests/test_parity_text_inline.py (T1)
        self._check_text_write_call_available()
        self._write_call_active = True
        try:
            encoder = self._encoder
            assert encoder is not None
            encoder_state = encoder.getstate()
            encoder_was_used = self._encoder_used
            self._encoder_used = True
            try:
                encoded_data = encoder.encode(text_to_encode, final=False)
                binary_file = self._binary_file
                assert binary_file is not None
                await binary_file.write(encoded_data)
            except BaseException:
                encoder.setstate(encoder_state)
                self._encoder_used = encoder_was_used
                raise
            return len(data)
        finally:
            self._write_call_active = False

    async def _write_reserved(self, data: str, text_to_encode: str) -> int:
        """Encode and write text while the caller owns text encoder state."""
        # Keep one encoder for the lifetime of the stream. Stateless str.encode()
        # would emit a fresh BOM or reset sequence on every write for encodings
        # such as UTF-16 and ISO-2022-JP.
        encoder = self._encoder
        assert encoder is not None
        encoder_state = encoder.getstate()
        encoder_was_used = self._encoder_used
        self._encoder_used = True
        try:
            encoded_data = encoder.encode(text_to_encode, final=False)
            binary_file = self._binary_file
            assert binary_file is not None
            await binary_file.write(encoded_data)
        except BaseException:
            # Preserve retryability when the binary layer rejected the write
            # before consuming it (for example strict_size validation).
            encoder.setstate(encoder_state)
            self._encoder_used = encoder_was_used
            raise
        return len(data)

    async def _write_batch_reserved(self, data: Any) -> int:
        """Validate and translate one composite-write batch under reservation."""
        if not isinstance(data, str):
            raise TypeError(f"write() argument must be str, not {type(data).__name__}")
        text_to_encode = data
        if self._newline is None:
            text_to_encode = text_to_encode.replace("\n", os.linesep)
        elif self._newline in ("\n", "\r", "\r\n"):
            text_to_encode = text_to_encode.replace("\n", self._newline)
        return await self._write_reserved(data, text_to_encode)

    async def _write_batch_budgeted(self, data: str, budget: _WriteBudget) -> None:
        """Write one ``writelines()`` batch, yielding first if the budget is spent.

        The binary layer owns the checkpoint and its cancellation outcome.
        The budget counts the encoded bytes that the binary writer accepted.
        """
        binary_file = self._binary_file
        assert binary_file is not None
        if budget.spent():
            await binary_file._composite_write_checkpoint()
            budget.reset()
        position_before = binary_file._position
        await self._write_batch_reserved(data)
        budget.add(binary_file._position - position_before)

    async def _write_lines_reserved(
        self, lines: List[str], budget: _WriteBudget
    ) -> None:
        """Write one ``writelines()`` batch, keeping the lines before a bad one."""
        try:
            await self._write_batch_budgeted("".join(lines), budget)
        except UnicodeEncodeError:
            binary_file = self._binary_file
            assert binary_file is not None
            try:
                binary_file._check_write_usable()
            except OSError:
                sink_failed = True
            else:
                sink_failed = False
            if sink_failed:
                # The error came from the sink, after the encoder.
                raise
            # The batch failed in the encoder, which wrote nothing and was
            # restored. Write line by line so that everything before the
            # offending line is kept and the error describes that line, as
            # separate write() calls would.
            for line in lines:
                await self._write_batch_budgeted(line, budget)

    def _buffered_text_len(self) -> int:
        """Return the number of unread characters in the decoded text buffer."""
        return len(self._text_buffer) - self._text_buffer_offset

    def _set_buffer(self, text: str) -> None:
        """Replace the unread decoded text buffer."""
        self._text_buffer = text
        self._text_buffer_offset = 0
        # Any pre-split lines were views into the old buffer/offset; drop them
        # so a later iteration step re-splits from the new buffer state.
        if self._pending_lines:
            self._pending_lines = []
            self._pending_idx = 0

    def _append_buffer(self, text: str) -> None:
        """Append decoded text, compacting consumed prefix when it grows large."""
        if not text:
            return
        self._text_buffer += text
        if self._text_buffer_offset > self._TEXT_COMPACTION_THRESHOLD:
            # Keep the original decoder state and accumulate the characters a
            # cookie must replay before reaching the compacted unread suffix.
            self._buffer_origin.chars_to_skip += self._text_buffer_offset
            self._text_buffer = self._text_buffer[self._text_buffer_offset :]
            self._text_buffer_offset = 0

    def _consume_buffer(self, size: int) -> str:
        """Consume and return up to ``size`` characters from the decoded buffer."""
        buf = self._text_buffer
        start = self._text_buffer_offset
        end = start + size
        if end >= len(buf):
            # Consuming everything — return without slice when possible
            self._buffer_origin.chars_to_skip += len(buf)
            self._text_buffer = ""
            self._text_buffer_offset = 0
            return buf if start == 0 else buf[start:]
        result = buf[start:end]
        self._text_buffer_offset = end
        return result

    def _can_use_plain_position(self, decoder_state: Tuple[Any, int]) -> bool:
        """Return True when the current state is representable as a plain position."""
        decoder_bytes, decoder_flag = decoder_state
        return (
            self._buffered_text_len() == 0
            and decoder_bytes == b""
            and decoder_flag == 0
            and not self._trailing_cr
        )

    async def _reset_to_start(self) -> None:
        """Reset the text stream to its initial read state."""
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        await self._binary_file.seek(0)
        self._read_poison_seen = False
        self._decoder.reset()
        self._decoder_byte_position = 0
        self._set_buffer("")
        self._trailing_cr = False
        self._seen_newline_types = 0
        self._set_buffer_origin(
            origin_offset=0,
            decoder_state=self._decoder.getstate(),
            trailing_cr=False,
            seen_newlines=0,
        )

    def _set_buffer_origin(
        self,
        *,
        origin_offset: int,
        decoder_state: Tuple[Any, int],
        trailing_cr: bool,
        seen_newlines: int,
    ) -> None:
        """Record the decoder state from which the current buffered text can be replayed."""
        origin = self._buffer_origin
        origin.byte_offset = origin_offset
        origin.decoder_state = decoder_state
        origin.trailing_cr = trailing_cr
        origin.seen_newline_types = seen_newlines
        origin.chars_to_skip = 0

    def _capture_buffer_origin(self) -> None:
        """Snapshot the current decoder state before decoding fresh unread text."""
        bf = self._binary_file
        assert bf is not None
        if len(self._text_buffer) == self._text_buffer_offset:
            self._text_buffer = ""
            self._text_buffer_offset = 0
        self._set_buffer_origin(
            origin_offset=bf._position,
            decoder_state=self._decoder.getstate(),
            trailing_cr=self._trailing_cr,
            seen_newlines=self._seen_newline_types,
        )

    async def _seek_to_plain_position(self, offset: int) -> None:
        """Restore a plain text position by replaying decoded bytes forward.

        Fast path: when the live decoder state corresponds to a clean byte
        boundary at or behind the target (and not at EOF), replay only the
        bytes between the current binary position and ``offset`` instead of
        restarting from the beginning. The incremental decoder and the newline
        tracker compose, so feeding the delta onto the live state reaches the
        same decoder/newline state a full replay-from-zero would. Unlike
        tell()'s plain-position check, buffered read-ahead text does not
        disqualify the fast path: the buffer is discarded either way, and the
        live state already reflects every byte up to the decoder frontier.
        Otherwise reset and replay from the start.
        """
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")

        decoder_bytes, decoder_flag = self._decoder.getstate()
        if (
            not self._binary_file._eof
            and offset >= self._binary_file._position
            # Bytes consumed directly via the public `buffer` accessor bypass
            # the decoder; the live state is only reusable when the decoder
            # has seen everything up to the current binary position.
            and self._binary_file._position == self._decoder_byte_position
            and decoder_bytes == b""
            and decoder_flag == 0
            and not self._trailing_cr
        ):
            # Already a plain position at/behind the target: replay only the
            # forward delta, keeping the live decoder and newline state.
            remaining = offset - self._binary_file._position
        else:
            await self._reset_to_start()
            remaining = offset

        while remaining > 0:
            raw_chunk = await self._binary_file.read(min(self._chunk_size, remaining))
            self._decoder_byte_position = self._binary_file._position
            if not raw_chunk:
                break
            remaining -= len(raw_chunk)
            decoded_chunk = self._decoder.decode(raw_chunk, final=False)
            if decoded_chunk:
                self._apply_newline_decoding(decoded_chunk)

        if remaining == 0 and not self._binary_file._eof:
            await self._binary_file.peek(1)

        if remaining == 0 and self._binary_file._eof:
            final_decoded = self._decoder.decode(b"", final=True)
            if final_decoded:
                self._apply_newline_decoding(final_decoded)
            self._finalize_pending_newline_state()

        self._set_buffer("")
        self._set_buffer_origin(
            origin_offset=offset,
            decoder_state=self._decoder.getstate(),
            trailing_cr=self._trailing_cr,
            seen_newlines=self._seen_newline_types,
        )

    def _encode_cookie(
        self,
        *,
        origin_offset: int,
        decoder_state: Tuple[Any, int],
        trailing_cr: bool,
        seen_newlines: int,
        chars_to_skip: int,
    ) -> int:
        """Serialize the current text state into an opaque int cookie."""
        decoder_bytes, decoder_flag = decoder_state
        flag_bytes = decoder_flag.to_bytes(
            decoder_flag.bit_length() // 8 + 1, "big", signed=True
        )
        payload = self._COOKIE_HEADER.pack(
            self._COOKIE_VERSION,
            self._cookie_nonce,
            origin_offset,
            chars_to_skip,
            len(flag_bytes),
            int(trailing_cr),
            seen_newlines,
            len(decoder_bytes),
        )
        payload += flag_bytes + decoder_bytes
        return -(int.from_bytes(payload, "big") + 1)

    def _decode_cookie(
        self, cookie: int
    ) -> Tuple[int, Tuple[bytes, int], bool, int, int]:
        """Decode and validate an opaque cookie for this open text stream."""
        if not isinstance(cookie, int) or cookie >= 0:
            raise OSError("Cannot seek to invalid text cookie for this stream")

        payload_int = (-cookie) - 1
        raw = payload_int.to_bytes((payload_int.bit_length() + 7) // 8, "big")
        if len(raw) < self._COOKIE_HEADER.size:
            raise OSError("Cannot seek to invalid text cookie for this stream")

        (
            version,
            nonce,
            origin_offset,
            chars_to_skip,
            flag_len,
            trailing_cr,
            seen_newlines,
            decoder_len,
        ) = self._COOKIE_HEADER.unpack(raw[: self._COOKIE_HEADER.size])
        flag_end = self._COOKIE_HEADER.size + flag_len
        decoder_bytes = raw[flag_end:]

        if (
            version != self._COOKIE_VERSION
            or nonce != self._cookie_nonce
            or flag_len == 0
            or len(raw) < flag_end
            or len(decoder_bytes) != decoder_len
        ):
            raise OSError("Cannot seek to invalid text cookie for this stream")
        decoder_flag = int.from_bytes(
            raw[self._COOKIE_HEADER.size : flag_end], "big", signed=True
        )

        return (
            origin_offset,
            (decoder_bytes, decoder_flag),
            bool(trailing_cr),
            seen_newlines,
            chars_to_skip,
        )

    async def _replay_characters(self, chars_to_skip: int, *, strict: bool) -> None:
        """Replay decoded text forward from a cookie origin to the target position."""
        remaining = chars_to_skip
        while remaining > 0:
            while self._buffered_text_len() == 0:
                has_more = await self._read_chunk_and_decode()
                if not has_more:
                    if strict:
                        raise OSError(
                            "Cannot seek to invalid text cookie for this stream"
                        )
                    break
            if self._buffered_text_len() == 0:
                break

            take = min(remaining, self._buffered_text_len())
            self._consume_buffer(take)
            remaining -= take

    async def _read_chunk_and_decode(self) -> bool:
        """Read a chunk of binary data, decode it, and append to text buffer.

        Returns:
            bool: True if data was added to the buffer, False if EOF was reached.
        """
        bf = self._binary_file
        if bf is None:
            return False

        # Inline _capture_buffer_origin when buffer is empty.
        # Parity: tests/test_parity_text_inline.py (T2)
        if len(self._text_buffer) == self._text_buffer_offset:
            self._text_buffer = ""
            self._text_buffer_offset = 0
            origin = self._buffer_origin
            origin.byte_offset = bf._position
            origin.decoder_state = self._decoder.getstate()
            origin.trailing_cr = self._trailing_cr
            origin.seen_newline_types = self._seen_newline_types
            origin.chars_to_skip = 0

        raw_chunk = await bf.read(self._chunk_size)
        self._decoder_byte_position = bf._position
        if not raw_chunk:
            final_decoded = self._decoder.decode(b"", final=True)
            if final_decoded:
                self._append_buffer(self._apply_newline_decoding(final_decoded))
            if self._universal_newlines and self._trailing_cr:
                self._seen_newline_types |= self._SEEN_CR
                self._trailing_cr = False
            return bool(final_decoded)

        decoded_chunk = self._decoder.decode(raw_chunk, final=False)

        if decoded_chunk:
            self._append_buffer(self._apply_newline_decoding(decoded_chunk))

        if bf._eof and bf._read_buffer_exhausted():
            self._finalize_pending_newline_state()

        return True

    async def _decode_next_chunk(self) -> Tuple[str, bool]:
        """Decode the next binary chunk into newline-translated text.

        Mirrors :meth:`_read_chunk_and_decode` but returns the translated text
        instead of appending it to the buffer, so callers can accumulate it in
        a local list (avoiding the quadratic ``str +=`` for large reads).
        Parity: tests/test_parity_text_inline.py (T3).

        Returns:
            (text, more): ``text`` is the translated text decoded this round
            (may be empty when a chunk decoded to nothing yet, e.g. an
            incomplete multibyte sequence); ``more`` is False once the input
            is exhausted.
        """
        bf = self._binary_file
        if bf is None:
            return "", False

        raw_chunk = await bf.read(self._chunk_size)
        self._decoder_byte_position = bf._position
        if not raw_chunk:
            final_decoded = self._decoder.decode(b"", final=True)
            translated = (
                self._apply_newline_decoding(final_decoded) if final_decoded else ""
            )
            self._finalize_pending_newline_state()
            return translated, False

        decoded_chunk = self._decoder.decode(raw_chunk, final=False)
        if decoded_chunk:
            translated = self._apply_newline_decoding(decoded_chunk)
            if bf._eof and bf._read_buffer_exhausted():
                self._finalize_pending_newline_state()
            return translated, True
        return "", True

    async def _read_sized_reserved(self, size: int) -> str:
        """Build one sized result transactionally under the read reservation."""
        available = self._buffered_text_len()
        assert available < size
        buffer = self._text_buffer
        offset = self._text_buffer_offset
        prefix = buffer[offset:] if offset else buffer
        needed = size - available

        bf = self._binary_file
        assert bf is not None
        if available > 0 and bf._validation_salvage_exhausted():
            # The binary salvage buffer is exhausted, but decoded text from it
            # remains publishable. Return that short final span exactly once;
            # the next call reaches the binary broken-stream error.
            self._buffer_origin.chars_to_skip += len(buffer)
            self._set_buffer("")
            return prefix
        pieces: List[str] = []
        added = 0
        fresh_origin: Optional[Tuple[int, Tuple[Any, int], bool, int]] = None
        origin_chars = 0
        if not available:
            self._pending_read_origin = _TextBufferOrigin(
                bf._position,
                self._decoder.getstate(),
                self._trailing_cr,
                self._seen_newline_types,
                0,
            )
        try:
            while added < needed:
                # Snapshot only the decode round that can leave fresh text
                # buffered. Exact full-chunk reads avoid decoder.getstate();
                # unusual expanding codecs fall back to the older replay
                # origin below without weakening cookie correctness.
                if fresh_origin is None and needed - added < self._chunk_size:
                    fresh_origin = (
                        bf._position,
                        self._decoder.getstate(),
                        self._trailing_cr,
                        self._seen_newline_types,
                    )
                    origin_chars = added
                text, more = await self._decode_next_chunk()
                if text:
                    pieces.append(text)
                    added += len(text)
                if bf._validation_salvage_exhausted():
                    # The validation error was reported by the previous call.
                    # Publish the complete decoded salvage span now; do not make
                    # callers cross a second broken-stream error to reach it.
                    break
                if not more:
                    break
        except BaseException:
            if pieces and bf._can_restore_failed_read():
                # Preserve the old origin: it can replay the original unread
                # suffix followed by every newly decoded character.
                self._text_buffer += "".join(pieces)
            raise

        self._pending_read_origin = None
        fresh = "".join(pieces)
        consumed_fresh = min(needed, len(fresh))
        result = prefix + fresh[:consumed_fresh]
        if consumed_fresh < len(fresh):
            if fresh_origin is not None:
                self._set_buffer(fresh[origin_chars:])
                self._text_buffer_offset = consumed_fresh - origin_chars
                self._set_buffer_origin(
                    origin_offset=fresh_origin[0],
                    decoder_state=fresh_origin[1],
                    trailing_cr=fresh_origin[2],
                    seen_newlines=fresh_origin[3],
                )
            else:
                # A custom expanding codec can cross the requested character
                # boundary before the normal one-chunk look-ahead point. Keep
                # the prior replay origin and append in that exceptional case.
                self._text_buffer += fresh
                self._text_buffer_offset = offset + size
        else:
            # Keep the historical replay origin valid without taking a fresh
            # decoder snapshot that no buffered text will use.
            if fresh_origin is not None:
                self._set_buffer_origin(
                    origin_offset=fresh_origin[0],
                    decoder_state=fresh_origin[1],
                    trailing_cr=fresh_origin[2],
                    seen_newlines=fresh_origin[3],
                )
                self._buffer_origin.chars_to_skip = len(fresh) - origin_chars
            else:
                self._buffer_origin.chars_to_skip += len(buffer) + len(fresh)
            self._set_buffer("")
        if not result and not bf._read_is_healthy():
            # The remaining salvage completed no character. An empty result
            # would read as a clean EOF; report the broken stream instead.
            bf._check_read_usable()
        return result

    async def read(self, size: int = -1) -> str:
        """
        Reads and decodes text data from the file.

        Args:
            size: Number of characters to read (-1 for all remaining data)

        Returns:
            str

        Examples:
            async with AsyncGzipTextFile("file.gz", "rt") as f:
                text = await f.read()  # Returns string
                partial = await f.read(100)  # Returns first 100 chars as string
        """
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")
        if self._read_call_active or self._read_poison_seen:
            self._check_text_read_call_usable()

        if size is None:
            size = -1
        if size < 0:
            size = -1

        # Handle read(0) - should return empty string without draining buffer
        if size == 0:
            return ""

        if size == -1:
            # Keep the decoded prefix shared until the one fallible binary read
            # succeeds. Concurrent-operation and transient source failures can
            # then be retried without losing text already decoded above it.
            buf = self._text_buffer
            off = self._text_buffer_offset
            prefix = buf[off:] if off else buf

            bf = self._binary_file
            decoder = self._decoder
            apply_nl = self._apply_newline_decoding
            if prefix and bf._validation_salvage_exhausted():
                self._set_buffer("")
                return prefix
            with self._read_call:
                raw_all = await bf.read(-1)
                self._decoder_byte_position = bf._position
                chunks = [prefix] if prefix else []
                if raw_all:
                    decoded = decoder.decode(raw_all, final=False)
                    if decoded:
                        chunks.append(apply_nl(decoded))

                if bf._read_is_healthy():
                    final = decoder.decode(b"", final=True)
                    if final:
                        chunks.append(apply_nl(final))
                    self._finalize_pending_newline_state()
                elif not chunks:
                    # A drained validation salvage that completes no character
                    # is not a clean EOF; report the broken stream instead.
                    bf._check_read_usable()
                # Draining a validation salvage is not EOF: an incomplete
                # trailing character stays undecoded rather than raising.
                self._set_buffer("")
                return "".join(chunks)
        else:
            # A fully buffered result cannot overlap another task because it
            # has no suspension point. Any refill reserves the text state and
            # publishes only after all requested characters are recoverable.
            buffered = self._buffered_text_len()
            if buffered >= size:
                if self._pending_lines:
                    self._pending_lines = []
                    self._pending_idx = 0
                return self._consume_buffer(size)

            if self._pending_lines:
                self._pending_lines = []
                self._pending_idx = 0
            with self._read_call:
                return await self._read_sized_reserved(size)

    def _find_line_terminator(self, search_from: int = 0) -> Tuple[int, int]:
        """Find position of next line terminator in the buffered text.

        Searches directly in ``_text_buffer`` starting from
        ``_text_buffer_offset + search_from`` to avoid both slice copies and
        redundant re-scanning of already-searched regions.

        Args:
            search_from: Number of characters past the buffer offset to begin
                searching.  Callers use this after appending new data so that
                only the freshly added portion is scanned.

        Returns:
            Tuple of (position, length) where position is relative to the current
            buffer offset and length is the terminator length (1 or 2).
            Returns (-1, 0) if no terminator found.
        """
        buf = self._text_buffer
        buf_end = len(buf)
        search_start = self._text_buffer_offset + search_from
        base = self._text_buffer_offset
        bf = self._binary_file
        if bf is None:
            # Reached before the read reservation's own check on some paths.
            raise ValueError("File not opened. Call await open() or use async with.")

        if self._newline is None or self._newline == "":
            pos_n = buf.find("\n", search_start)
            pos_r = buf.find("\r", search_start)

            if pos_n == -1 and pos_r == -1:
                return (-1, 0)

            if pos_r == -1:
                return (pos_n - base, 1)

            cr_length = 2 if pos_r + 1 < buf_end and buf[pos_r + 1] == "\n" else 1
            cr_is_trailing = pos_r + 1 == buf_end
            should_wait_for_lf = (
                self._newline == ""
                and cr_length == 1
                and cr_is_trailing
                and (not bf._eof or not bf._read_is_healthy())
            )
            rel_pos = pos_r - base
            if should_wait_for_lf:
                return (pos_n - base, 1) if pos_n != -1 else (-1, 0)
            if pos_n == -1 or rel_pos <= pos_n - base:
                return (rel_pos, cr_length)
            return (pos_n - base, 1)
        elif self._newline == "\n":
            pos = buf.find("\n", search_start)
            return (pos - base, 1) if pos != -1 else (-1, 0)
        elif self._newline == "\r":
            pos = buf.find("\r", search_start)
            return (pos - base, 1) if pos != -1 else (-1, 0)
        elif self._newline == "\r\n":
            pos = buf.find("\r\n", search_start)
            return (pos - base, 2) if pos != -1 else (-1, 0)
        else:
            pos = buf.find("\n", search_start)
            return (pos - base, 1) if pos != -1 else (-1, 0)

    def _apply_newline_decoding(self, text: str) -> str:
        """Apply newline decoding/translation semantics similar to TextIOWrapper.

        - newline is None: universal newline translation on input -> normalize CRLF/CR to \n
        - newline is '': no translation
        - newline is one of '\n', '\r', '\r\n': no translation on input

        Handles CRLF sequences split across chunk boundaries by tracking trailing \r.
        """
        if not text:
            return text
        if not self._universal_newlines:
            return text

        seen = self._seen_newline_types

        # A leading '\n' completes a CRLF pair split across the chunk boundary.
        crlf_completed = self._trailing_cr and text[0] == "\n"

        # Resolve the trailing CR held over from the previous chunk.
        if self._trailing_cr:
            seen |= self._SEEN_CRLF if crlf_completed else self._SEEN_CR

        pending_trailing_cr = text[-1] == "\r"

        # Track newline types using C-speed counting. The scan window excludes
        # a leading '\n' that completed a boundary-straddling CRLF (already
        # recorded above) and a trailing '\r' held for the next chunk. Each
        # CRLF pair contributes one '\r' and one '\n' to the raw counts, so a
        # count exceeding the pair count means a bare occurrence exists.
        need = 7 & ~seen  # 7 == _SEEN_CR | _SEEN_LF | _SEEN_CRLF
        if need:
            start = 1 if crlf_completed else 0
            end = len(text) - 1 if pending_trailing_cr else len(text)

            # LF-only text is overwhelmingly common and needs no translation.
            # Probe for CR first when bare-CR tracking is still outstanding:
            # `in` is an early-exit memchr scan (~16x cheaper than count() on
            # CR-free text), and when no CR exists the two or three counting
            # scans below are skipped entirely. When CR is present the probe
            # exits at the first hit, so mixed-newline input pays only a
            # negligible partial scan before the counts run.
            if need & self._SEEN_CR and not crlf_completed and not pending_trailing_cr:
                if "\r" not in text:
                    if need & self._SEEN_LF and "\n" in text:
                        seen |= self._SEEN_LF
                    self._seen_newline_types = seen
                    self._trailing_cr = False
                    return text

            crlf = text.count("\r\n", start, end)
            if crlf:
                seen |= self._SEEN_CRLF
            if need & self._SEEN_LF and text.count("\n", start, end) > crlf:
                seen |= self._SEEN_LF
            if need & self._SEEN_CR and text.count("\r", start, end) > crlf:
                seen |= self._SEEN_CR

        self._seen_newline_types = seen

        if self._newline == "":
            self._trailing_cr = pending_trailing_cr
            return text

        # Universal newline translation (newline is None): the held CR was
        # already emitted as '\n' at the end of the previous chunk, so drop
        # the '\n' that completed the pair.
        if crlf_completed:
            text = text[1:]

        self._trailing_cr = pending_trailing_cr

        if "\r" not in text:
            return text

        text = text.replace("\r\n", "\n")
        text = text.replace("\r", "\n")
        return text

    def _finalize_pending_newline_state(self) -> None:
        """Record a trailing standalone CR when EOF resolves the ambiguity."""
        bf = self._binary_file
        if (
            self._universal_newlines
            and self._trailing_cr
            and (bf is None or bf._read_is_healthy())
        ):
            self._seen_newline_types |= self._SEEN_CR
            self._trailing_cr = False

    # Newline modes whose line terminator is a single character that cannot
    # span a chunk boundary, so each decoded chunk can be searched on its own:
    #   - None: CR/CRLF were already folded to '\n' at decode time;
    #   - '\n' / '\r': single-character terminators with no translation.
    # '\r\n' (two chars) and '' (trailing-CR look-ahead) can straddle chunk
    # boundaries and stay on the buffer-accumulating path.
    _FAST_READLINE_NEWLINES = frozenset({None, "\n", "\r"})

    def _take_first_refilled_line(self) -> str:
        """Take the first line immediately after a bounded batch refill."""
        pending = self._pending_lines
        assert self._pending_idx == 0 and pending
        line = pending[0]
        self._pending_idx = 1
        self._text_buffer_offset += len(line)
        return line

    async def _next_fast_line(self) -> Optional[str]:
        """Return the next line for a single-character terminator mode.

        Called only after ``_pending_lines`` is exhausted. Bulk-splits complete
        lines in the buffered remainder in one C-level pass, or (for a line
        spanning the chunk boundary or the final unterminated line) accumulates
        across chunks. Returns None at end of input.
        """
        assert self._pending_idx >= len(self._pending_lines)

        term = self._line_term
        split_re = self._line_split_re
        # Both are set together for single-char terminator modes; this method is
        # only reached in those modes.
        assert term is not None and split_re is not None

        # Bulk-split the complete lines in the buffered remainder, but only up
        # to a bounded window so a huge chunk_size full of tiny lines does not
        # materialize the whole chunk's lines at once.
        buf = self._text_buffer
        start = self._text_buffer_offset
        window_end = min(len(buf), start + self._LINE_BATCH_CHARS)
        last = buf.rfind(term, start, window_end)
        if last < start:
            # No terminator within the window: either the first line is longer
            # than the window or there is no complete line at all. find()
            # returns the first terminator (or -1), so an over-long first line
            # still yields exactly one line and stays bounded.
            last = buf.find(term, start)
        if last >= start:
            region = buf[start : last + 1]
            # str.splitlines(keepends=True) matches the keepends regex exactly
            # when the region contains none of the extra break characters
            # splitlines recognizes; the membership scans are C-speed and much
            # cheaper than the regex pass they usually replace.
            unsafe = self._splitlines_unsafe
            assert unsafe is not None
            for _ch in unsafe:
                if _ch in region:
                    self._pending_lines = split_re.findall(region)
                    break
            else:
                self._pending_lines = region.splitlines(keepends=True)
            self._pending_idx = 0
            return self._take_first_refilled_line()

        # The remainder has no terminator: it is the head of a line that
        # continues into later chunks (or the final unterminated line). Leave
        # it shared while awaiting input and commit every newly decoded piece
        # before either publishing or propagating an error.
        prefix = buf[start:]
        bf = self._binary_file
        assert bf is not None
        fresh_origin = (
            bf._position,
            self._decoder.getstate(),
            self._trailing_cr,
            self._seen_newline_types,
        )
        if not prefix:
            self._pending_read_origin = _TextBufferOrigin(*fresh_origin, 0)
        pieces: List[str] = []
        added = 0
        fresh_line_size: Optional[int] = None
        try:
            while True:
                text, more = await self._decode_next_chunk()
                if text:
                    i = text.find(term)
                    pieces.append(text)
                    if i != -1:
                        fresh_line_size = added + i + 1
                        break
                    added += len(text)
                if not more:
                    break
        except BaseException:
            bf = self._binary_file
            if pieces and (bf is None or bf._can_restore_failed_read()):
                self._append_buffer("".join(pieces))
            raise

        self._pending_read_origin = None
        fresh = "".join(pieces)
        if fresh_line_size is not None:
            result = prefix + fresh[:fresh_line_size]
            if fresh_line_size < len(fresh):
                self._set_buffer(fresh)
                self._text_buffer_offset = fresh_line_size
                self._set_buffer_origin(
                    origin_offset=fresh_origin[0],
                    decoder_state=fresh_origin[1],
                    trailing_cr=fresh_origin[2],
                    seen_newlines=fresh_origin[3],
                )
            else:
                self._set_buffer("")
                self._set_buffer_origin(
                    origin_offset=fresh_origin[0],
                    decoder_state=fresh_origin[1],
                    trailing_cr=fresh_origin[2],
                    seen_newlines=fresh_origin[3],
                )
                self._buffer_origin.chars_to_skip = len(fresh)
            return result

        result = prefix + fresh
        self._set_buffer("")
        self._set_buffer_origin(
            origin_offset=fresh_origin[0],
            decoder_state=fresh_origin[1],
            trailing_cr=fresh_origin[2],
            seen_newlines=fresh_origin[3],
        )
        self._buffer_origin.chars_to_skip = len(fresh)
        return result if result else None

    def _validation_line_salvage_complete(self) -> bool:
        """Return whether no complete decoded recovery line remains."""
        bf = self._binary_file
        if bf is None or not bf._validation_salvage_exhausted():
            return False
        if self._pending_idx < len(self._pending_lines):
            return False
        position, _ = self._find_line_terminator()
        return position == -1

    async def _readlines_fast(self, hint: int, lines: List[str]) -> List[str]:
        """Return lines while draining pre-split batches without per-line awaits.

        ``_next_fast_line`` advances the text-buffer offset for the first line
        in each new batch. This method advances it for the remaining lines as
        they are transferred into the result, preserving tell()/seek() state.
        """
        total_size = 0

        while True:
            idx = self._pending_idx
            pending = self._pending_lines
            if idx < len(pending):
                # Pending lines are a prefix of the unread buffer and fit
                # within the refill window. The over-long-line fallback makes
                # one line, consumed immediately, so it leaves none pending.
                # Both bounds survive compaction; cap at the window so a large
                # decoded chunk cannot disable bulk transfer. Every line we
                # measure is guaranteed to fit and be consumed in this call.
                if hint <= 0 or hint - total_size >= min(
                    len(self._text_buffer) - self._text_buffer_offset,
                    self._LINE_BATCH_CHARS,
                ):
                    remaining = pending[idx:]
                    remaining_size = sum(map(len, remaining))
                    lines.extend(remaining)
                    self._pending_idx = len(pending)
                    self._text_buffer_offset += remaining_size
                    total_size += remaining_size
                    if hint > 0 and total_size >= hint:
                        return lines
                    continue

                # Walk through the first whole line that reaches the hint,
                # leaving the rest pending.
                text_offset = self._text_buffer_offset
                while idx < len(pending):
                    line = pending[idx]
                    idx += 1
                    line_size = len(line)
                    lines.append(line)
                    total_size += line_size
                    text_offset += line_size
                    if total_size >= hint:
                        self._pending_idx = idx
                        self._text_buffer_offset = text_offset
                        return lines

                # The batch ended before the hint was reached. Publish its
                # consumption before refilling (also handles float("nan")).
                self._pending_idx = idx
                self._text_buffer_offset = text_offset

            if (
                lines
                and self._read_poison_seen
                and self._validation_line_salvage_complete()
            ):
                return lines

            refilled = await self._next_fast_line()
            if refilled is None:
                return lines
            lines.append(refilled)
            total_size += len(refilled)
            if hint > 0 and total_size >= hint:
                return lines

    def __aiter__(self) -> "AsyncGzipTextFile":
        """Make AsyncGzipTextFile iterable for line-by-line reading."""
        return self

    async def __anext__(self) -> str:
        """Return the next line from the file."""
        if self._is_closed:
            raise StopAsyncIteration
        if self._read_call_active or self._read_poison_seen:
            self._check_text_read_call_usable()

        if self._line_term is not None:
            # Keep pending-line consumption inline: a helper call in this
            # per-line hot path measurably lowers iteration throughput.
            # Parity: tests/test_parity_text_inline.py (T4)
            idx = self._pending_idx
            pending = self._pending_lines
            if idx < len(pending):
                line = pending[idx]
                self._pending_idx = idx + 1
                self._text_buffer_offset += len(line)
                return line
            with self._read_call:
                refilled = await self._next_fast_line()
            if refilled is None:
                raise StopAsyncIteration
            return refilled

        search_from = 0
        while True:
            pos, length = self._find_line_terminator(search_from)
            if pos != -1:
                return self._consume_buffer(pos + length)

            # Track how far we've scanned before reading more data.
            # Back up 1 char in case a \r at the boundary pairs with a new \n.
            buf_len = len(self._text_buffer) - self._text_buffer_offset
            with self._read_call:
                return await self._anext_buffered_reserved(buf_len)

    async def _anext_buffered_reserved(self, buf_len: int) -> str:
        """Finish generic-newline iteration under the text reservation."""
        line = await self._readline_buffered_reserved(-1, buf_len)
        if not line:
            raise StopAsyncIteration
        return line

    async def readline(self, limit: int = -1) -> str:
        """
        Read and return one line from the file.

        A line is defined as text ending with a newline character ('\\n').
        If the file ends without a newline, the last line is returned without one.

        Args:
            limit: Maximum number of characters to return. Stops at newline,
                EOF, or once the limit is reached (matching TextIOBase semantics).

        Returns:
            str: The next line from the file, including the newline if present.
                 Returns empty string at EOF.

        Examples:
            async with AsyncGzipTextFile("file.gz", "rt") as f:
                line = await f.readline()  # Read one line
                while line:
                    print(line.rstrip())
                    line = await f.readline()
        """
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._read_call_active or self._read_poison_seen:
            self._check_text_read_call_usable()

        if limit is None or limit < 0:
            # Any negative limit means "no limit", matching io.TextIOBase.
            # Values below -1 must not reach _consume_buffer, where they
            # would move the buffer offset backwards.
            limit = -1
        if limit == 0:
            return ""

        # Unbounded reads in a single-character terminator mode use the batched
        # pending-line path. Bounded reads (limit != -1) cap the work at `limit`
        # characters anyway, so they stay on the buffer path below.
        if limit == -1 and self._line_term is not None:
            idx = self._pending_idx
            pending = self._pending_lines
            if idx < len(pending):
                line = pending[idx]
                self._pending_idx = idx + 1
                self._text_buffer_offset += len(line)
                return line
            with self._read_call:
                refilled = await self._next_fast_line()
            return refilled if refilled is not None else ""

        # Bounded reads consume the buffer by character count, which would leave
        # any batched pending lines pointing at stale offsets; drop them first.
        if self._pending_lines:
            self._pending_lines = []
            self._pending_idx = 0

        # Keep the bounded hot path inline: this avoids a helper frame and
        # computes the buffered length only once before a refill.
        # Parity: tests/test_parity_text_inline.py (T5)
        pos, length = self._find_line_terminator(0)
        if pos != -1:
            end = pos + length
            if limit != -1 and end > limit:
                end = limit
            return self._consume_buffer(end)
        buf_len = len(self._text_buffer) - self._text_buffer_offset
        if limit != -1 and buf_len >= limit:
            return self._consume_buffer(limit)
        with self._read_call:
            return await self._readline_buffered_reserved(limit, buf_len)

    def _take_buffered_line(self, limit: int) -> Optional[str]:
        """Consume a complete or explicitly bounded line already in memory."""
        pos, length = self._find_line_terminator(0)
        if pos != -1:
            end = pos + length
            if limit != -1 and end > limit:
                end = limit
            return self._consume_buffer(end)
        current = self._buffered_text_len()
        if limit != -1 and current >= limit:
            return self._consume_buffer(limit)
        return None

    async def _readline_buffered_reserved(self, limit: int, buf_len: int) -> str:
        """Accumulate a line without repeatedly copying the decoded prefix.

        Decode into an empty buffer each round, keeping its replay origin for
        any remainder. The pending origin protects concurrent tell(); exceptions
        restore every recoverable piece before the reservation is released.
        """
        bf = self._binary_file
        assert bf is not None
        if not buf_len:
            self._capture_buffer_origin()
        state = self._readlines_rollback_state()
        prefix = self._text_buffer[self._text_buffer_offset :]
        pieces = [prefix] if prefix else []
        fresh_start = len(pieces)
        total = buf_len
        carry_cr = self._newline in ("", "\r\n")
        carry = "\r" if carry_cr and prefix.endswith("\r") else ""
        saved_buffer, saved_offset, saved_origin = state
        pending = _TextBufferOrigin(*saved_origin)
        pending.chars_to_skip += saved_offset
        self._pending_read_origin = pending
        try:
            while True:
                self._text_buffer = ""
                self._text_buffer_offset = 0
                has_more = await self._read_chunk_and_decode()
                chunk = self._text_buffer
                before = total
                total += len(chunk)
                # The awaited refill replaces the buffer; ty keeps its "" narrowing.
                if chunk:  # ty: ignore[redundant-condition]
                    pieces.append(chunk)

                # Only one old character can participate in a new terminator.
                # Keep it across empty decoder outputs as well as chunk splits.
                self._text_buffer = carry + chunk if carry else chunk
                try:
                    pos, length = self._find_line_terminator()
                finally:
                    self._text_buffer = chunk
                end = before + pos + length - len(carry) if pos != -1 else total
                if limit != -1 and end > limit:
                    end = limit
                if pos != -1 or (limit != -1 and total >= limit) or not has_more:
                    take = end - before
                    if chunk:  # ty: ignore[redundant-condition]
                        pieces[-1] = chunk[:take]
                    result = "".join(pieces)
                    if take == len(chunk):
                        self._buffer_origin.chars_to_skip += len(chunk)
                        self._text_buffer = ""
                        self._text_buffer_offset = 0
                    else:
                        self._text_buffer_offset = take
                    self._pending_read_origin = None
                    return result
                if chunk:  # ty: ignore[redundant-condition]
                    carry = "\r" if carry_cr and chunk.endswith("\r") else ""
        except BaseException:
            # Terminal poison deliberately discards text through the binary
            # observer. Do not resurrect it; only retryable/validation-salvage
            # failures retain the old prefix and successfully decoded pieces.
            if bf._can_restore_failed_read():
                self._text_buffer = saved_buffer
                self._text_buffer_offset = saved_offset
                self._buffer_origin.restore(saved_origin)
                self._text_buffer += "".join(pieces[fresh_start:])
            raise

    async def _readline_generic_reserved(self, limit: int) -> str:
        """Read one generic-newline line while already reserved."""
        buffered_line = self._take_buffered_line(limit)
        if buffered_line is not None:
            return buffered_line
        current = self._buffered_text_len()
        return await self._readline_buffered_reserved(limit, current)

    def _readlines_rollback_state(
        self,
    ) -> Tuple[str, int, _OriginFields]:
        """Capture the replay metadata needed to undo a composite publication."""
        origin = self._buffer_origin
        return (
            self._text_buffer,
            self._text_buffer_offset,
            (
                origin.byte_offset,
                origin.decoder_state,
                origin.trailing_cr,
                origin.seen_newline_types,
                origin.chars_to_skip,
            ),
        )

    def _rollback_readlines(
        self,
        state: Tuple[str, int, _OriginFields],
        lines: List[str],
    ) -> None:
        """Restore text consumed by a failed composite read when recoverable."""
        binary_file = self._binary_file
        if binary_file is None or not binary_file._can_restore_failed_read():
            return
        original_buffer, original_offset, saved_origin = state
        unread = self._text_buffer[self._text_buffer_offset :]
        self._text_buffer = original_buffer[:original_offset] + "".join(lines) + unread
        self._text_buffer_offset = original_offset
        self._buffer_origin.restore(saved_origin)
        self._pending_lines = []
        self._pending_idx = 0

    async def readlines(self, hint: int = -1) -> List[str]:
        """
        Read and return a list of lines from the file.

        Args:
            hint: Optional size hint. If given and greater than 0, reading
                stops once the decoded lines returned so far total at least
                hint characters (the line that crosses the hint is still
                returned whole). If hint is -1, None or not given, all
                remaining lines are read. The standard library reads one more
                line when the total exactly equals hint.

        Returns:
            List[str]: A list of lines from the file, each including any trailing
            newline character.

        Examples:
            async with AsyncGzipTextFile("file.gz", "rt") as f:
                lines = await f.readlines()  # Read all lines
                for line in lines:
                    print(line.rstrip())

            # With size hint
            async with AsyncGzipTextFile("file.gz", "rt") as f:
                lines = await f.readlines(1024)  # Read ~1KB of lines
        """
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._mode_op != "r":
            raise OSError("File not open for reading")
        if self._read_call_active or self._read_poison_seen:
            self._check_text_read_call_usable()

        if hint is None:
            hint = -1
        state = self._readlines_rollback_state()
        lines: List[str] = []
        try:
            with self._read_call:
                if self._line_term is not None:
                    return await self._readlines_fast(hint, lines)

                total_size = 0
                while True:
                    line = await self._readline_generic_reserved(-1)
                    if not line:
                        break
                    lines.append(line)
                    total_size += len(line)
                    if hint > 0 and total_size >= hint:
                        break
                    if (
                        self._read_poison_seen
                        and self._validation_line_salvage_complete()
                    ):
                        break
                return lines
        except BaseException:
            self._rollback_readlines(state, lines)
            raise

    def iter_batches(self, hint: int = DEFAULT_BATCH_HINT) -> AsyncIterator[List[str]]:
        """
        Iterate over the file in batches of complete lines.

        Equivalent to calling ``readlines(hint)`` in a loop until it returns an
        empty list, but as an async iterator::

            async with aiogzip.open("file.gz", "rt") as f:
                async for batch in f.iter_batches():
                    for line in batch:
                        process(line)

        Each yielded batch is a non-empty list of lines (trailing newlines
        included, exactly as ``readlines`` returns them); iteration ends at
        EOF. Batching amortizes the per-line ``await`` overhead of ``async
        for line in f`` and is measurably faster on line-dense files, while
        keeping memory bounded by roughly ``hint`` characters per batch.

        Args:
            hint: Positive batch size hint in characters. A batch is complete
                once the lines collected so far total at least ``hint``
                characters (the line that crosses the hint is returned whole).

        Returns:
            AsyncIterator[List[str]]: An async iterator of line batches.

        Raises:
            TypeError: If hint is not an integer.
            ValueError: If hint is not positive.
        """
        # Validate eagerly, at the call, not at the first __anext__ inside the
        # generator — matching the strict-parameter conventions elsewhere.
        if not isinstance(hint, int) or isinstance(hint, bool):
            raise TypeError("iter_batches hint must be a positive integer")
        if hint <= 0:
            raise ValueError("iter_batches hint must be a positive integer")
        return self._iter_batches(hint)

    async def _iter_batches(self, hint: int) -> AsyncIterator[List[str]]:
        """Async-generator body of iter_batches.

        A thin loop over ``readlines(hint)`` so batch semantics can never
        diverge from it (closed-file and mode errors surface identically).
        """
        while True:
            batch = await self.readlines(hint)
            if not batch:
                return
            yield batch

    async def writelines(self, lines: Iterable[str]) -> None:
        """
        Write a list of lines to the file.

        Note that newlines are not added automatically; each string in the
        iterable should include its own line terminator if desired.

        Args:
            lines: An iterable of strings to write.

        Examples:
            async with AsyncGzipTextFile("file.gz", "wt") as f:
                await f.writelines(["line1\\n", "line2\\n", "line3\\n"])

            # From a generator
            async with AsyncGzipTextFile("file.gz", "wt") as f:
                await f.writelines(f"{i}\\n" for i in range(100))
        """
        if not self._writing_mode:
            raise OSError("File not open for writing")
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")
        if self._binary_file is None:
            raise ValueError("File not opened. Call await open() or use async with.")

        # Like binary writelines(), refuse a torn member even when there is
        # nothing to write.
        self._binary_file._check_write_usable()
        # ``pending`` holds no exact empty ``str``, so its size is bounded by
        # the chunk size however many of them arrive (an empty ``str``
        # subclass is still stored, as before; see below). ``pending_empty``
        # records that an empty string joined the current batch, so the batch
        # is still written (an empty write emits a UTF-16/32 BOM, for example)
        # exactly when a stored empty string would have produced it.
        pending: List[str] = []
        pending_chars = 0
        pending_empty = False
        iterator = iter(lines)
        budget = _WriteBudget()
        with self._write_call:
            while True:
                try:
                    line = next(iterator)
                except StopIteration:
                    break
                except BaseException:
                    # The flush ahead of a propagating failure gets a fresh
                    # budget, so it does not start with a checkpoint: a
                    # cancellation there would replace the failure.
                    if pending or pending_empty:
                        await self._write_lines_reserved(pending, _WriteBudget())
                    raise

                if not isinstance(line, str):
                    # As above; the batch write then raises TypeError.
                    if pending or pending_empty:
                        await self._write_lines_reserved(pending, _WriteBudget())
                    await self._write_batch_reserved(line)
                    continue

                length = len(line)
                if length >= self._chunk_size:
                    if pending or pending_empty:
                        await self._write_lines_reserved(pending, budget)
                        pending = []
                        pending_chars = 0
                        pending_empty = False
                    await self._write_batch_budgeted(line, budget)
                elif not length and type(line) is str:
                    # Only an exact str is known to be empty from its length;
                    # a subclass may override __len__, so it is stored as before.
                    pending_empty = True
                else:
                    if pending and pending_chars + length > self._chunk_size:
                        await self._write_lines_reserved(pending, budget)
                        pending = []
                        pending_chars = 0
                        pending_empty = False
                    pending.append(line)
                    pending_chars += length

            if pending or pending_empty:
                await self._write_lines_reserved(pending, budget)

    async def flush(self) -> None:
        """
        Flush any buffered data to the file.

        In write/append mode, this forces any buffered text to be encoded
        and written to the underlying binary file.

        In read mode, and on a handle that has not been opened yet, this is a
        no-op.

        Examples:
            async with AsyncGzipTextFile("file.gz", "wt") as f:
                await f.write("Hello")
                await f.flush()  # Ensure data is written
                await f.write(" World")
        """
        if self._is_closed:
            raise ValueError("I/O operation on closed file.")

        if self._binary_file is not None:
            if self._writing_mode:
                with self._write_call:
                    await self._binary_file.flush()
            else:
                if self._read_call_active:
                    self._check_text_read_call_available()
                await self._binary_file.flush()

    async def close(self) -> None:
        """Closes the file."""
        # Unlike the binary layer, text close has incremental-encoder state to
        # finalize before delegating. Serialize the whole sequence so a second
        # close cannot finalize the same encoder while the first awaits its
        # trailer write.
        async with self._close_lock:
            if self._opening:
                raise ConcurrentOperationError(
                    "close() called while open() is in progress"
                )
            # `_is_closed` mirrors effective binary closure so data methods fail
            # immediately after `buffer.close()`. `_close_complete` separately
            # records text-layer cleanup: binary closure must not skip encoder
            # finalization (and its missing-shift error).
            if self._close_complete:
                return

            binary_file = self._binary_file
            if binary_file is None:
                self._is_closed = True
                self._close_complete = True
                return

            if self._read_call_active:
                self._check_text_read_call_available()
            if self._write_call_active:
                self._check_text_write_call_available()

            if self._writing_mode:
                # Reserve text encoder state through final bytes and the binary
                # trailer. A concurrent write is rejected before mutation.
                binary_file._check_write_call_available()
                with self._write_call:
                    await self._close_text_writer(binary_file)
                return

            try:
                await binary_file.close()
            finally:
                self._sync_closed_from_binary()
                if binary_file.closed:
                    self._close_complete = True

    @_closes_handle
    async def aclose(self) -> None:
        """Alias of :meth:`close`, so ``contextlib.aclosing()`` works."""
        await self.close()

    async def _close_text_writer(self, binary_file: AsyncGzipBinaryFile) -> None:
        """Finalize both writer layers while text encoder state is reserved."""
        encoder_failed = False
        try:
            if self._encoder_used:
                encoder = self._encoder
                assert encoder is not None
                final_data = encoder.encode("", final=True)
                if final_data:
                    await binary_file.write(final_data)
        except BaseException:
            encoder_failed = True
            raise
        finally:
            try:
                await binary_file.close()
            except asyncio.CancelledError:
                raise
            except BaseException:
                if not encoder_failed:
                    raise
            finally:
                self._sync_closed_from_binary()
                if binary_file.closed:
                    self._close_complete = True
