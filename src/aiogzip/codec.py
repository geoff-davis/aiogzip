"""Pure synchronous, sans-I/O gzip encoding and decoding.

The codec classes own RFC 1952 framing and validation but perform no I/O and
do not schedule work. Each state-changing method returns a lazy, single-use
iterator. Exhaust every iterator before starting another operation.

Codec instances and their operation iterators are not thread-safe. Callers
sharing an instance must serialize each complete operation lifecycle.
"""

from __future__ import annotations

import gzip
import struct
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from typing import Protocol

from . import _engine
from ._codec_buffer import _InputQueue, _OutputCursor
from ._common import (
    _MAX_CHUNK_SIZE,
    ZlibEngine,
    _build_gzip_header,
    _build_gzip_trailer,
    _derive_header_filename,
    _normalize_mtime,
    _validate_bool,
    _validate_chunk_size,
    _validate_compresslevel,
    _validate_optional_positive_int,
    _validate_original_filename,
)
from ._gzip_header import _GzipHeaderParser, _ParsedHeader
from ._metadata import GzipMemberInfo

__all__ = [
    "CodecOperation",
    "GzipDecoder",
    "GzipEncoder",
    "compress",
    "decompress",
]

_INFLATE_INPUT_WINDOW = 256 * 1024
# A member that ends inside its window costs work in proportion to the rest
# of that window: the engine copies the unused input and the decoder checks
# and requeues it. A stream of tiny members in full windows therefore cost
# quadratic work. So a member that leaves a surplus of more than twice its
# own size shrinks the window for the members after it: to twice its size,
# but by no more than a quarter at a time, so that one small member among
# large ones rarely splits the next large one. A member with a smaller
# surplus keeps the window at no less than twice its size, and a member
# that outlasts its window grows it again. The surplus handed to the engine
# then stays within a constant factor of the members themselves. A surplus
# of 4 KiB or less is never examined: that is what 4 KiB feeds always cost.
_INFLATE_INPUT_MIN_WINDOW = 4096
_INFLATE_INPUT_WINDOW_GROWTH = 4
_INFLATE_OUTPUT_MIN_BATCH = 64 * 1024
_INFLATE_OUTPUT_BATCH = 256 * 1024


@dataclass(frozen=True, slots=True)
class _CodecProgress:
    """One no-output inflate step exposed only to the private async driver."""

    compressed_bytes: int


class CodecOperation(Iterator[bytes], Protocol):
    """A lazy codec operation with deterministic abandonment cleanup.

    Exhaust the operation to complete it. Calling :meth:`close` before
    exhaustion releases captured work and makes the owning codec unusable;
    closing an exhausted or already closed operation has no effect.
    """

    def close(self) -> None:
        """Release this operation, abandoning its codec if still incomplete."""
        ...


class _AsyncDrivableOperation(CodecOperation, Protocol):
    """Private operation surface used by the cooperative async driver."""

    def _advance_raw(self) -> bytes | _CodecProgress: ...


_CodecIterator = Generator[bytes | _CodecProgress, None, None]


def _snapshot_bytes_input(data: bytes) -> bytes:
    """Return an exact immutable bytes snapshot without invoking overrides."""
    if type(data) is bytes:
        return data
    if isinstance(data, bytes):
        # The unbound slice copies the raw storage. memoryview() would call a
        # subclass's __buffer__ override (PEP 688).
        return bytes.__getitem__(data, slice(None))
    raise TypeError("gzip codec input must be bytes")


class _Operation(Iterator[bytes]):
    """Single-use iterator tied to a codec-owned reservation token."""

    __slots__ = ("_advancing", "_closed", "_invalidated", "_iterator", "_owner")

    def __init__(
        self,
        owner: _CodecBase,
        iterator: _CodecIterator,
    ) -> None:
        self._owner = owner
        self._iterator = iterator
        self._advancing = False
        self._closed = False
        self._invalidated = False

    def __iter__(self) -> _Operation:
        return self

    def __next__(self) -> bytes:
        while True:
            # Keep the public synchronous hot path inline. Calling
            # ``_advance_raw()`` here adds a Python frame to every operation
            # advancement; tiny encoder feeds commonly complete without
            # yielding bytes, so that frame was pure per-call overhead. The
            # ownership block intentionally mirrors _advance_raw(); lifecycle
            # tests cover both drivers so changes must keep them equivalent.
            # Parity: tests/test_parity_operation.py
            if self._invalidated or self._owner._discarded:
                raise RuntimeError("gzip codec operation was invalidated by discard()")
            if self._closed:
                raise StopIteration
            if self._advancing:
                raise RuntimeError(
                    "gzip codec operation cannot be advanced reentrantly"
                )
            if self._owner._active_token is not self:
                raise RuntimeError("gzip codec operation is no longer active")

            self._advancing = True
            try:
                output = next(self._iterator)
            except StopIteration:
                self._closed = True
                self._owner._operation_succeeded(self)
                raise
            except BaseException:
                self._closed = True
                self._owner._operation_failed(self)
                raise
            finally:
                self._advancing = False
            if isinstance(output, bytes):
                return output

    def _advance_raw(self) -> bytes | _CodecProgress:
        """Return exactly one internal byte or progress event."""
        if self._invalidated or self._owner._discarded:
            raise RuntimeError("gzip codec operation was invalidated by discard()")
        if self._closed:
            raise StopIteration
        if self._advancing:
            raise RuntimeError("gzip codec operation cannot be advanced reentrantly")
        if self._owner._active_token is not self:
            raise RuntimeError("gzip codec operation is no longer active")

        self._advancing = True
        try:
            output = next(self._iterator)
        except StopIteration:
            self._closed = True
            self._owner._operation_succeeded(self)
            raise
        except BaseException:
            self._closed = True
            self._owner._operation_failed(self)
            raise
        finally:
            self._advancing = False
        return output

    def _invalidate(self) -> None:
        """Release captured work while preserving invalid-operation behavior."""
        if self._invalidated:
            return
        self._invalidated = True
        self._closed = True
        iterator = self._iterator
        self._iterator = _empty_codec_iterator()
        iterator.close()

    def close(self) -> None:
        """Close this operation, poisoning its codec unless already invalid."""
        if self._closed:
            return
        self._closed = True
        iterator = self._iterator
        self._iterator = _empty_codec_iterator()
        self._owner._operation_failed(self)
        iterator.close()


def _empty_codec_iterator() -> _CodecIterator:
    yield from ()


class _CodecBase:
    """Shared deterministic operation ownership."""

    # Fixed slots keep attribute access on the hot per-member paths fast. A
    # dict-backed instance with 28 attributes fell out of CPython 3.14's
    # compact shared-key layout and cost about 3% on streams of many small
    # members (PR #248). __weakref__ keeps codecs weakly referenceable.
    __slots__ = ("__weakref__", "_active_token", "_discarded", "_unusable")

    _active_token: _Operation | None
    _discarded: bool
    _unusable: bool

    def __init__(self) -> None:
        self._active_token = None
        self._discarded = False
        self._unusable = False

    def _check_available(self, name: str) -> None:
        if self._active_token is not None:
            raise RuntimeError(f"gzip {name} has an active operation")
        if self._unusable:
            raise OSError(f"gzip {name} is unusable after a prior failure")

    def _reserve(
        self,
        iterator: _CodecIterator,
    ) -> _Operation:
        operation = _Operation(self, iterator)
        self._active_token = operation
        return operation

    def _operation_succeeded(self, token: object) -> None:
        if self._active_token is token:
            self._active_token = None

    def _operation_failed(self, token: object) -> None:
        if self._active_token is token:
            self._active_token = None
            self._unusable = True
            self._release_state()

    def _release_state(self) -> None:
        raise NotImplementedError

    def discard(self) -> None:
        """Irreversibly invalidate active work and release codec state."""
        if self._discarded:
            return
        self._discarded = True
        self._unusable = True
        operation = self._active_token
        if operation is not None:
            operation._invalidate()
        self._active_token = None
        self._release_state()


def _output_chunks(data: bytes, chunk_size: int) -> Iterator[bytes]:
    for offset in range(0, len(data), chunk_size):
        yield data[offset : offset + chunk_size]


class GzipEncoder(_CodecBase):
    """Incrementally encode exactly one complete gzip member.

    Methods return bounded lazy iterators. The iterator from each operation
    must be exhausted before another method is called. Explicitly closing an
    incomplete operation makes the encoder unusable; dropping it leaves the
    encoder reserved until :meth:`discard` is called.

    This class performs no I/O or executor offload and is not thread-safe.
    """

    __slots__ = (
        "_compresslevel",
        "_mtime",
        "_filename",
        "_fast_compress",
        "_strict_size",
        "_output_chunk_size",
        "_engine",
        "_crc",
        "_input_size",
        "_started",
        "_finished",
    )

    def __init__(
        self,
        *,
        compresslevel: int = 6,
        mtime: int | float | None = None,
        original_filename: str | bytes | None = None,
        fast_compress: bool = False,
        strict_size: bool = False,
        output_chunk_size: int = 256 * 1024,
    ) -> None:
        validated_fast_compress = _validate_bool(fast_compress, "fast_compress")
        validated_strict_size = _validate_bool(strict_size, "strict_size")
        super().__init__()
        _validate_compresslevel(compresslevel)
        _validate_chunk_size(output_chunk_size)
        self._compresslevel = compresslevel
        self._mtime = _normalize_mtime(mtime)
        validated_filename = _validate_original_filename(original_filename)
        self._filename = _derive_header_filename(validated_filename, None)
        self._fast_compress = validated_fast_compress
        self._strict_size = validated_strict_size
        self._output_chunk_size = output_chunk_size
        if self._fast_compress and not _engine.have_fast_engine():
            _engine.warn_fast_compress_fallback()
        self._engine: ZlibEngine = _engine.compressobj(
            compresslevel,
            -_engine.MAX_WBITS,
            fast=self._fast_compress,
        )
        self._crc = 0
        self._input_size = 0
        self._started = False
        self._finished = False

    @property
    def input_size(self) -> int:
        """Uncompressed bytes committed by advancing feed operations."""
        return self._input_size

    @property
    def crc32(self) -> int:
        """CRC-32 of input committed by advancing feed operations."""
        return self._crc

    @property
    def started(self) -> bool:
        """Whether the header-producing operation has advanced."""
        return self._started

    def __repr__(self) -> str:
        try:
            return (
                f"<aiogzip.GzipEncoder started={self.started} "
                f"finished={self.finished} input_size={self.input_size}>"
            )
        except AttributeError:
            return "<aiogzip.GzipEncoder [uninitialized]>"

    @property
    def finished(self) -> bool:
        """Whether the finish operation completed successfully."""
        return self._finished

    def _release_state(self) -> None:
        self._engine = None

    def _check_encoder_available(self) -> None:
        self._check_available("encoder")
        if self._finished:
            raise ValueError("gzip encoder is already finalized")

    def _check_feed_size(self, size: int) -> None:
        if self._strict_size and self._input_size + size > 0xFFFFFFFF:
            raise self._feed_size_error(size)

    def _feed_size_error(self, size: int) -> OSError:
        """Build the shared strict-ISIZE error on its cold failure path."""
        return OSError(
            f"uncompressed member size would exceed the gzip ISIZE "
            f"field's 4 GiB limit ({self._input_size} + {size} > "
            f"{0xFFFFFFFF}); drop strict_size to allow ISIZE "
            f"truncation or split the payload into multiple members"
        )

    def start(self) -> CodecOperation:
        """Start the member and lazily emit its gzip header exactly once."""
        self._check_encoder_available()
        if self._started:
            raise ValueError("gzip encoder is already started")
        return self._reserve(self._start())

    def _start(self) -> _CodecIterator:
        header = _build_gzip_header(self._filename, self._mtime, self._compresslevel)
        self._started = True
        yield from _output_chunks(header, self._output_chunk_size)

    def feed(self, data: bytes) -> CodecOperation:
        """Consume one immutable input snapshot and emit compressed chunks."""
        self._check_encoder_available()
        if not self._started:
            raise ValueError("gzip encoder must be started before feeding data")
        snapshot = _snapshot_bytes_input(data)
        size = len(snapshot)
        self._check_feed_size(size)
        return self._reserve(self._feed(snapshot))

    def _feed_snapshot(self, snapshot: bytes) -> _AsyncDrivableOperation:
        """Feed an exact bytes snapshot already owned by an internal caller."""
        # This internal path is the file writer's per-call hot path. Preserve
        # every public feed() precondition inline, avoiding three helper frames
        # whose checks are otherwise repeated for every tiny write.
        # Parity: tests/test_parity_encoder_feed.py
        if self._active_token is not None:
            raise RuntimeError("gzip encoder has an active operation")
        if self._unusable:
            raise OSError("gzip encoder is unusable after a prior failure")
        if self._finished:
            raise ValueError("gzip encoder is already finalized")
        if not self._started:
            raise ValueError("gzip encoder must be started before feeding data")
        size = len(snapshot)
        if self._strict_size and self._input_size + size > 0xFFFFFFFF:
            raise self._feed_size_error(size)
        return self._reserve(self._feed(snapshot))

    def _feed(self, data: bytes) -> _CodecIterator:
        try:
            compressed = self._engine.compress(data)
        except _engine.ZLIB_ERRORS as error:
            raise OSError(f"Error compressing data: {error}") from error
        except Exception as error:
            raise OSError(f"Unexpected error during compression: {error}") from error
        self._crc = _engine.crc32(data, self._crc) & 0xFFFFFFFF
        self._input_size += len(data)
        if compressed:
            for offset in range(0, len(compressed), self._output_chunk_size):
                yield compressed[offset : offset + self._output_chunk_size]

    def flush(self) -> CodecOperation:
        """Perform a non-finalizing ``Z_SYNC_FLUSH`` operation."""
        self._check_encoder_available()
        if not self._started:
            raise ValueError("gzip encoder must be started before flushing")
        return self._reserve(self._flush())

    def _flush(self) -> _CodecIterator:
        try:
            output = self._engine.flush(_engine.Z_SYNC_FLUSH)
        except _engine.ZLIB_ERRORS as error:
            raise OSError(f"Error flushing compressed data: {error}") from error
        except Exception as error:
            raise OSError(
                f"Unexpected error during compression flush: {error}"
            ) from error
        yield from _output_chunks(output, self._output_chunk_size)

    def finish(self) -> CodecOperation:
        """Finalize DEFLATE and lazily emit the gzip trailer exactly once."""
        self._check_encoder_available()
        if not self._started:
            raise ValueError("gzip encoder must be started before finalizing")
        return self._reserve(self._finish())

    def _finish(self) -> _CodecIterator:
        try:
            remaining = self._engine.flush()
        except _engine.ZLIB_ERRORS as error:
            raise OSError(f"Error finalizing compressed data: {error}") from error
        except Exception as error:
            raise OSError(
                f"Unexpected error during compression finalization: {error}"
            ) from error
        trailer = _build_gzip_trailer(self._crc, self._input_size)
        yield from _output_chunks(remaining, self._output_chunk_size)
        yield from _output_chunks(trailer, self._output_chunk_size)
        self._finished = True
        self._engine = None


class GzipDecoder(_CodecBase):
    """Incrementally decode and validate zero or more gzip members.

    Payload bytes may be emitted before their member trailer is available, so
    integrity is established only after :meth:`finish` is exhausted. Completed
    metadata is retained only when ``collect_member_info=True``. Records for
    trailer-validated members survive a later failure or explicit discard;
    :attr:`finished` remains the whole-stream validation indicator.

    ``max_members`` bounds the number of members. Input that continues after
    that many complete members raises ``OSError`` before the next header is
    parsed, so no record or header metadata is kept for it. Trailing zero
    padding does not count.

    Methods return bounded lazy iterators that must be exhausted. This class
    performs no I/O or executor offload and is not thread-safe.
    """

    __slots__ = (
        "_output_chunk_size",
        "_max_decompressed_size",
        "_max_members",
        "_collect_member_info",
        "_pending",
        "_inflate_input",
        "_output",
        "_eof_after_output",
        "_engine_output_held",
        "_state",
        "_engine",
        "_header",
        "_header_parser",
        "__header_generation",
        "__last_header_mtime",
        "_members",
        "_member_count",
        "_member_offset",
        "_member_crc",
        "_member_size",
        "_compressed_size",
        "_consumed_size",
        "_uncompressed_size",
        "_allow_padding",
        "_finished",
    )

    def __init__(
        self,
        *,
        output_chunk_size: int = 256 * 1024,
        max_decompressed_size: int | None = None,
        collect_member_info: bool = False,
        max_members: int | None = None,
    ) -> None:
        validated_collect_member_info = _validate_bool(
            collect_member_info, "collect_member_info"
        )
        super().__init__()
        _validate_chunk_size(output_chunk_size)
        _validate_optional_positive_int(max_decompressed_size, "max_decompressed_size")
        self._output_chunk_size = output_chunk_size
        _validate_optional_positive_int(max_members, "max_members")
        self._max_decompressed_size = max_decompressed_size
        self._max_members = max_members
        self._collect_member_info = validated_collect_member_info
        self._pending = _InputQueue(_INFLATE_INPUT_WINDOW)
        self._inflate_input: bytes | None = None
        self._output = _OutputCursor()
        self._eof_after_output = False
        self._engine_output_held = False
        self._state = "header"
        self._engine: ZlibEngine = None
        self._header: _ParsedHeader | None = None
        self._header_parser: _GzipHeaderParser | None = self._new_header_parser()
        # Generation distinguishes repeated timestamps and mtime=0 from no
        # completed header. Package-internal file readers observe these two
        # scalars without retaining or reparsing header bytes.
        self.__header_generation = 0
        self.__last_header_mtime: int | None = None
        self._members: list[GzipMemberInfo] = []
        self._member_count = 0
        self._member_offset = 0
        self._member_crc = 0
        self._member_size = 0
        self._compressed_size = 0
        self._consumed_size = 0
        self._uncompressed_size = 0
        self._allow_padding = False
        self._finished = False

    @property
    def members(self) -> tuple[GzipMemberInfo, ...]:
        """Collected completed members, retained after failure or discard."""
        return tuple(self._members)

    @property
    def _header_generation(self) -> int:
        """Package-private count of completely validated member headers."""
        return self.__header_generation

    @property
    def _last_header_mtime(self) -> int | None:
        """Package-private timestamp from the latest validated header."""
        return self.__last_header_mtime

    @property
    def member_count(self) -> int:
        """Number of completed and trailer-validated members."""
        return self._member_count

    @property
    def compressed_size(self) -> int:
        """Compressed bytes snapshotted by calls to :meth:`feed`."""
        return self._compressed_size

    @property
    def uncompressed_size(self) -> int:
        """Decompressed bytes accounted during operation advancement."""
        return self._uncompressed_size

    def __repr__(self) -> str:
        try:
            return (
                f"<aiogzip.GzipDecoder finished={self.finished} "
                f"member_count={self.member_count} "
                f"compressed_size={self.compressed_size} "
                f"uncompressed_size={self.uncompressed_size}>"
            )
        except AttributeError:
            return "<aiogzip.GzipDecoder [uninitialized]>"

    @property
    def finished(self) -> bool:
        """Whether :meth:`finish` completed full-stream validation."""
        return self._finished

    def _release_state(self) -> None:
        self._pending.clear()
        self._inflate_input = None
        self._output.clear()
        self._eof_after_output = False
        self._engine_output_held = False
        self._engine = None
        self._header = None
        self._header_parser = None
        self._state = "header"
        self._member_offset = 0
        self._member_crc = 0
        self._member_size = 0
        self._allow_padding = False

    def _new_header_parser(self) -> _GzipHeaderParser:
        return _GzipHeaderParser(
            collect_metadata=self._collect_member_info,
            limit=_MAX_CHUNK_SIZE,
        )

    def _check_decoder_available(self) -> None:
        self._check_available("decoder")
        if self._finished:
            raise ValueError("gzip decoder is already finalized")

    def feed(self, data: bytes) -> CodecOperation:
        """Accept compressed bytes and lazily emit bounded decoded output."""
        self._check_decoder_available()
        snapshot = _snapshot_bytes_input(data)
        operation = self._reserve(self._feed(snapshot))
        self._compressed_size += len(snapshot)
        return operation

    def _feed(self, data: bytes) -> _CodecIterator:
        self._pending.append(data)
        data = b""
        yield from self._process(finalizing=False)

    def finish(self) -> CodecOperation:
        """Prove that all accepted input forms a complete valid gzip stream."""
        self._check_decoder_available()
        return self._reserve(self._process(finalizing=True))

    def _inflate_output_limit(self) -> int:
        batch = min(
            _INFLATE_OUTPUT_BATCH,
            max(_INFLATE_OUTPUT_MIN_BATCH, self._output_chunk_size),
        )
        limit = self._max_decompressed_size
        if limit is None:
            return batch
        remaining = limit - self._uncompressed_size
        if remaining > 0:
            return min(batch, remaining)
        return 1

    def _account_output(self, output: bytes) -> None:
        size = len(output)
        limit = self._max_decompressed_size
        if limit is not None and self._uncompressed_size >= limit:
            raise OSError(
                f"decompressed output exceeded max_decompressed_size "
                f"({self._uncompressed_size + 1} > {limit} bytes)"
            )
        if limit is not None and size > limit - self._uncompressed_size:
            raise RuntimeError("inflate engine exceeded its requested output bound")
        self._member_crc = _engine.crc32(output, self._member_crc)
        self._member_size += size
        self._uncompressed_size += size

    def _inflate(self, data: bytes, max_length: int) -> _engine._InflateStep:
        try:
            return _engine.inflate_step(
                self._engine,
                data,
                max_length=max_length,
            )
        except _engine.ZLIB_ERRORS as error:
            raise gzip.BadGzipFile(
                f"Error decompressing gzip member {self._member_count} at "
                f"compressed offset {self._member_offset}: {error}"
            ) from error

    def _adapt_inflate_window(self, surplus: int) -> None:
        """Resize the window after a member that left a surplus in it."""
        pending = self._pending
        window = 2 * (self._consumed_size - self._member_offset + 8)
        if surplus <= window:
            # The surplus is in proportion to the member. Do not shrink, so
            # that members of this size keep sharing whole input spans, and
            # make sure the next one of this size fits.
            if pending.window < window:
                pending.window = min(window, _INFLATE_INPUT_WINDOW)
            return
        decayed = pending.window - (pending.window >> 2)
        if window < decayed:
            window = decayed
        if window > _INFLATE_INPUT_WINDOW:
            window = _INFLATE_INPUT_WINDOW
        elif window < _INFLATE_INPUT_MIN_WINDOW:
            window = _INFLATE_INPUT_MIN_WINDOW
        pending.window = window

    def _complete_member(self, trailer: bytes) -> None:
        expected_crc, trailer_isize = struct.unpack("<II", trailer)
        actual_crc = self._member_crc & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise gzip.BadGzipFile(
                f"CRC check failed in gzip member {self._member_count} at "
                f"compressed offset {self._member_offset}"
            )
        if self._member_size & 0xFFFFFFFF != trailer_isize:
            raise gzip.BadGzipFile(
                f"ISIZE check failed in gzip member {self._member_count} at "
                f"compressed offset {self._member_offset}"
            )

        header = self._header
        assert header is not None
        if self._collect_member_info:
            self._members.append(
                GzipMemberInfo(
                    index=self._member_count,
                    compressed_offset=self._member_offset,
                    compressed_size=self._consumed_size - self._member_offset,
                    uncompressed_size=self._member_size,
                    mtime=header.mtime,
                    original_filename=header.original_filename,
                    comment=header.comment,
                    extra=header.extra,
                    flags=header.flags,
                    crc32=actual_crc,
                    trailer_isize=trailer_isize,
                )
            )
        self._member_count += 1
        self._header = None
        parser = self._header_parser
        assert parser is not None
        parser.reset()
        self._engine = None
        limit = self._max_members
        if limit is not None and self._member_count >= limit:
            # Checked here, once per member, so the header path stays as it
            # was for streams without a limit.
            self._state = "limited"
        else:
            self._state = "header"
            self._allow_padding = True

    def _process(self, *, finalizing: bool) -> _CodecIterator:
        while True:
            output = self._output.pop(self._output_chunk_size)
            if output is not None:
                yield output
                continue
            if self._eof_after_output:
                self._eof_after_output = False
                self._state = "trailer"

            if self._state == "header":
                if self._allow_padding:
                    padding = self._pending.consume_leading_zeroes()
                    self._consumed_size += padding
                    if not self._pending:
                        break

                parser = self._header_parser
                assert parser is not None
                if not parser.started:
                    self._member_offset = self._consumed_size
                pending_size = len(self._pending)
                parsed = parser.advance(self._pending)
                self._consumed_size += pending_size - len(self._pending)
                if parser.started:
                    self._allow_padding = False
                if parsed is None:
                    break
                self._header = parsed
                self.__header_generation += 1
                self.__last_header_mtime = parsed.mtime
                self._engine = _engine.decompressobj(-_engine.MAX_WBITS)
                self._member_crc = 0
                self._member_size = 0
                self._state = "body"
                continue

            if self._state == "body":
                if self._inflate_input is None:
                    if self._pending:
                        pending = self._pending
                        self._inflate_input = pending.pop_window(pending.window)
                    elif self._engine_output_held:
                        # The last step filled its output bound with no input
                        # left over, so the engine may hold output it can
                        # produce without input. Drain it rather than wait
                        # for input that may be unrelated or never arrive.
                        self._inflate_input = b""
                    else:
                        break
                inflate_input = self._inflate_input
                output_limit = self._inflate_output_limit()
                step = self._inflate(inflate_input, output_limit)
                self._consumed_size += step.consumed
                if step.eof:
                    self._inflate_input = None
                    self._engine_output_held = False
                    retained = step.retained
                    if retained:
                        pending = self._pending
                        if pending._sliced is None:
                            pending.prepend(retained)
                        else:
                            pending.return_tail(retained)
                        surplus = len(retained)
                        if surplus > _INFLATE_INPUT_MIN_WINDOW and (
                            pending.window < _INFLATE_INPUT_WINDOW
                            or surplus
                            > 2 * (self._consumed_size - self._member_offset + 8)
                        ):
                            self._adapt_inflate_window(surplus)
                else:
                    self._inflate_input = step.retained or None
                    if (
                        self._pending.window < _INFLATE_INPUT_WINDOW
                        and not step.retained
                    ):
                        self._pending.window = min(
                            _INFLATE_INPUT_WINDOW,
                            self._pending.window * _INFLATE_INPUT_WINDOW_GROWTH,
                        )
                    self._engine_output_held = (
                        not step.retained and len(step.output) >= output_limit
                    )
                if step.output:
                    self._account_output(step.output)
                    self._output.set_block(step.output)
                if step.eof:
                    if step.output:
                        self._eof_after_output = True
                    else:
                        self._state = "trailer"
                if not step.output and step.consumed:
                    yield _CodecProgress(step.consumed)
                continue

            if self._state == "trailer":
                trailer = self._pending.take_exact(8)
                if trailer is None:
                    break
                self._consumed_size += 8
                self._complete_member(trailer)
                continue

            if self._state == "limited":
                # The last member allowed has ended. Trailing zero padding is
                # accepted as at any member boundary; anything else would
                # start another member, so refuse it before parsing its
                # header, which may carry metadata, or keeping its record.
                padding = self._pending.consume_leading_zeroes()
                self._consumed_size += padding
                if not self._pending:
                    break
                raise OSError(
                    f"gzip stream exceeded max_members ({self._max_members}): "
                    f"input continues at compressed offset "
                    f"{self._consumed_size}"
                )

            raise AssertionError(f"unknown gzip decoder state: {self._state}")

        if finalizing:
            if self._state == "body":
                raise gzip.BadGzipFile(
                    f"gzip member {self._member_count} at compressed offset "
                    f"{self._member_offset} ended before the deflate stream completed"
                )
            if self._state == "trailer":
                raise gzip.BadGzipFile(
                    f"gzip member {self._member_count} at compressed offset "
                    f"{self._member_offset} has a truncated trailer"
                )
            parser = self._header_parser
            if self._pending or (parser is not None and parser.started):
                raise gzip.BadGzipFile("truncated gzip member header")
            self._finished = True


# A one-shot result is assembled from the codec's output chunks. A stream of
# tiny members yields a chunk for each, and a list of them would cost several
# times the payload in object headers. Chunks below this size are gathered in
# a buffer and stored in pieces of at least this size.
_COLLECT_SMALL_CHUNK = 64 * 1024


class _OutputCollector:
    """Gather one-shot output with overhead proportional to its size."""

    __slots__ = ("_parts", "_small")

    def __init__(self) -> None:
        self._parts: list[bytes] = []
        self._small = bytearray()

    def add(self, chunk: bytes) -> None:
        if len(chunk) < _COLLECT_SMALL_CHUNK:
            self._small += chunk
            if len(self._small) < _COLLECT_SMALL_CHUNK:
                return
            chunk = b""
        if self._small:
            self._parts.append(bytes(self._small))
            self._small.clear()
        if chunk:
            self._parts.append(chunk)

    def join(self) -> bytes:
        self.add(b"")
        if self._small:
            self._parts.append(bytes(self._small))
            self._small = bytearray()
        if len(self._parts) == 1:
            return self._parts[0]
        return b"".join(self._parts)


def compress(
    data: bytes,
    *,
    compresslevel: int = 6,
    mtime: int | float | None = None,
    original_filename: str | bytes | None = None,
    fast_compress: bool = False,
    strict_size: bool = False,
) -> bytes:
    """Compress ``data`` into one complete gzip member, synchronously.

    This is :class:`GzipEncoder` driven to completion in the calling thread.
    The options have the meaning, default and range they have there. For a
    payload that arrives in pieces, or output that should not be held in
    memory at once, use the encoder itself.

    Args:
        data: The payload. Exact ``bytes`` is used as it is and a ``bytes``
            subclass is copied; any other type raises ``TypeError``.
        compresslevel: The compression level, from ``-1`` to ``9``.
        mtime: The gzip header timestamp. ``None`` stores the current time;
            pass ``0`` for reproducible output.
        original_filename: The name stored in the gzip header, if any.
        fast_compress: With ``True``, compress with zlib-ng when available.
        strict_size: With ``True``, a payload larger than 4294967295 bytes
            raises ``OSError``.

    Returns:
        One gzip member.
    """
    snapshot = _snapshot_bytes_input(data)
    encoder = GzipEncoder(
        compresslevel=compresslevel,
        mtime=mtime,
        original_filename=original_filename,
        fast_compress=fast_compress,
        strict_size=strict_size,
        output_chunk_size=_MAX_CHUNK_SIZE,
    )
    output = _OutputCollector()
    try:
        for operation in (
            encoder.start,
            lambda: encoder.feed(snapshot),
            encoder.finish,
        ):
            for chunk in operation():
                output.add(chunk)
    finally:
        encoder.discard()
    return output.join()


def decompress(
    data: bytes,
    *,
    max_decompressed_size: int | None = None,
    max_members: int | None = None,
) -> bytes:
    """Decompress a complete gzip stream held in memory, synchronously.

    This is :class:`GzipDecoder` driven to completion in the calling thread.
    Like ``gzip.decompress()``, it decodes every concatenated member, accepts
    trailing zero padding and returns ``b""`` for empty input. Unlike it, the
    output can be bounded: with ``max_decompressed_size`` set, the call stops
    inflating and raises once the stream proves larger: it inflates one byte
    past the limit to prove it, and no more. The result is assembled with one
    join, so the peak is about twice the output size.

    Args:
        data: The whole gzip stream. Exact ``bytes`` is used as it is and a
            ``bytes`` subclass is copied; any other type raises ``TypeError``.
        max_decompressed_size: The largest number of decompressed bytes to
            accept. The default, ``None``, sets no limit. Set it for
            untrusted input.
        max_members: The largest number of gzip members to accept. The
            default, ``None``, sets no limit.

    Returns:
        The decompressed payload of all members.

    Raises:
        gzip.BadGzipFile: If the stream is malformed, corrupt or truncated.
        OSError: If the output would exceed ``max_decompressed_size`` or the
            stream has more than ``max_members`` members.
    """
    snapshot = _snapshot_bytes_input(data)
    decoder = GzipDecoder(
        max_decompressed_size=max_decompressed_size, max_members=max_members
    )
    output = _OutputCollector()
    try:
        for chunk in decoder.feed(snapshot):
            output.add(chunk)
        for chunk in decoder.finish():
            output.add(chunk)
    finally:
        decoder.discard()
    return output.join()
