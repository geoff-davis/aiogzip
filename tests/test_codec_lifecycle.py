"""Deterministic ownership and abandonment tests for codec operations."""

import gc
import gzip
import sys
import weakref

import pytest
from _codec_patching import codec_state

from aiogzip import GzipDecoder, GzipEncoder


def _advance_operation(operation, driver):
    if driver == "public-next":
        return next(operation)
    return operation._advance_raw()


def test_encoder_requires_start_and_transitions_once():
    encoder = GzipEncoder(mtime=0)

    with pytest.raises(ValueError, match="must be started"):
        encoder.feed(b"payload")
    with pytest.raises(ValueError, match="must be started"):
        encoder.flush()
    with pytest.raises(ValueError, match="must be started"):
        encoder.finish()

    list(encoder.start())
    with pytest.raises(ValueError, match="already started"):
        encoder.start()
    list(encoder.feed(b"payload"))
    list(encoder.flush())
    list(encoder.flush())
    list(encoder.finish())
    with pytest.raises(ValueError, match="already finalized"):
        encoder.finish()
    with pytest.raises(ValueError, match="already finalized"):
        encoder.flush()


@pytest.mark.parametrize("kind", ["encoder", "decoder"])
def test_concurrent_operation_is_rejected(kind):
    if kind == "encoder":
        codec = GzipEncoder(mtime=0)
        operation = codec.start()
        competing = codec.start
    else:
        codec = GzipDecoder()
        operation = codec.feed(gzip.compress(b"payload", mtime=0))
        competing = codec.finish

    with pytest.raises(RuntimeError, match="active operation"):
        competing()
    list(operation)
    codec.discard()


@pytest.mark.parametrize("partially_advanced", [False, True])
def test_dropped_encoder_operation_stays_reserved_across_gc(partially_advanced):
    encoder = GzipEncoder(mtime=0, output_chunk_size=1)
    operation = encoder.start()
    if partially_advanced:
        assert next(operation)

    enabled = gc.isenabled()
    gc.disable()
    try:
        del operation
        with pytest.raises(RuntimeError, match="active operation"):
            encoder.start()
        gc.collect()
        with pytest.raises(RuntimeError, match="active operation"):
            encoder.start()
    finally:
        if enabled:
            gc.enable()
        encoder.discard()


@pytest.mark.parametrize("partially_advanced", [False, True])
def test_dropped_decoder_operation_stays_reserved_across_gc(partially_advanced):
    decoder = GzipDecoder(output_chunk_size=1)
    operation = decoder.feed(gzip.compress(b"payload", mtime=0))
    if partially_advanced:
        assert next(operation)

    enabled = gc.isenabled()
    gc.disable()
    try:
        del operation
        with pytest.raises(RuntimeError, match="active operation"):
            decoder.finish()
        gc.collect()
        with pytest.raises(RuntimeError, match="active operation"):
            decoder.finish()
    finally:
        if enabled:
            gc.enable()
        decoder.discard()


@pytest.mark.parametrize("partially_advanced", [False, True])
@pytest.mark.parametrize("kind", ["encoder", "decoder"])
def test_discard_invalidates_retained_operations(kind, partially_advanced):
    if kind == "encoder":
        codec = GzipEncoder(mtime=0, output_chunk_size=1)
        operation = codec.start()
    else:
        codec = GzipDecoder(output_chunk_size=1)
        operation = codec.feed(gzip.compress(b"payload", mtime=0))
    if partially_advanced:
        assert next(operation)

    codec.discard()
    state = codec_state(codec)

    with pytest.raises(RuntimeError, match="invalidated"):
        next(operation)
    assert codec_state(codec) == state
    operation.close()
    operation.close()
    assert codec_state(codec) == state


@pytest.mark.parametrize("partially_advanced", [False, True])
@pytest.mark.parametrize("kind", ["encoder", "decoder"])
def test_early_close_poisons_codec(kind, partially_advanced):
    if kind == "encoder":
        codec = GzipEncoder(mtime=0, output_chunk_size=1)
        operation = codec.start()
        next_call = codec.start
    else:
        codec = GzipDecoder(output_chunk_size=1)
        operation = codec.feed(gzip.compress(b"payload", mtime=0))
        next_call = codec.finish

    if partially_advanced:
        next(operation)
    operation.close()

    with pytest.raises(OSError, match="unusable"):
        next_call()


@pytest.mark.parametrize("driver", ["public-next", "private-raw"])
def test_reentrant_advancement_raises_runtime_error_at_inner_call(driver):
    encoder = GzipEncoder(mtime=0)
    list(encoder.start())
    operation_holder = {}
    caught = []

    class ReentrantEngine:
        def compress(self, data):
            try:
                _advance_operation(operation_holder["operation"], driver)
            except RuntimeError as error:
                caught.append(str(error))
            return b""

    encoder._engine = ReentrantEngine()
    operation = encoder.feed(b"payload")
    operation_holder["operation"] = operation

    assert list(operation) == []
    assert caught == ["gzip codec operation cannot be advanced reentrantly"]
    encoder.discard()


@pytest.mark.parametrize("driver", ["public-next", "private-raw"])
def test_closed_operation_guard_matches_between_drivers(driver):
    encoder = GzipEncoder(mtime=0)
    operation = encoder.start()
    list(operation)

    with pytest.raises(StopIteration):
        _advance_operation(operation, driver)

    encoder.discard()


@pytest.mark.parametrize("driver", ["public-next", "private-raw"])
def test_invalidated_operation_guard_matches_between_drivers(driver):
    encoder = GzipEncoder(mtime=0)
    operation = encoder.start()
    encoder.discard()

    with pytest.raises(RuntimeError, match="invalidated"):
        _advance_operation(operation, driver)


@pytest.mark.parametrize("driver", ["public-next", "private-raw"])
def test_inactive_operation_guard_matches_between_drivers(driver):
    encoder = GzipEncoder(mtime=0)
    operation = encoder.start()
    encoder._active_token = object()

    with pytest.raises(RuntimeError, match="no longer active"):
        _advance_operation(operation, driver)

    encoder._active_token = operation
    encoder.discard()


def test_exhausted_operation_is_single_use():
    encoder = GzipEncoder(mtime=0)
    operation = encoder.start()

    assert list(operation)
    with pytest.raises(StopIteration):
        next(operation)
    encoder.discard()


@pytest.mark.parametrize("kind", ["encoder", "decoder"])
def test_discard_is_idempotent(kind):
    codec = GzipEncoder() if kind == "encoder" else GzipDecoder()

    codec.discard()
    codec.discard()

    with pytest.raises(OSError, match="unusable"):
        codec.start() if kind == "encoder" else codec.finish()


def test_discard_releases_unadvanced_feed_snapshot():
    payload = b"x" * (8 * 1024 * 1024)
    decoder = GzipDecoder()
    initial_references = sys.getrefcount(payload)

    operation = decoder.feed(payload)
    assert sys.getrefcount(payload) > initial_references

    decoder.discard()

    assert sys.getrefcount(payload) == initial_references
    with pytest.raises(RuntimeError, match="invalidated"):
        next(operation)
    operation.close()
    operation.close()


def test_encoder_discard_releases_unadvanced_feed_snapshot():
    payload = b"x" * (8 * 1024 * 1024)
    encoder = GzipEncoder(mtime=0)
    list(encoder.start())
    initial_references = sys.getrefcount(payload)

    operation = encoder.feed(payload)
    assert sys.getrefcount(payload) > initial_references

    encoder.discard()

    assert sys.getrefcount(payload) == initial_references
    with pytest.raises(RuntimeError, match="invalidated"):
        next(operation)
    operation.close()
    operation.close()


def test_discard_prevents_unadvanced_engine_call():
    calls = []

    class RecordingEngine:
        def compress(self, data):
            calls.append(data)
            return b""

    encoder = GzipEncoder(mtime=0)
    list(encoder.start())
    engine = RecordingEngine()
    encoder._engine = engine
    operation = encoder.feed(b"payload")

    encoder.discard()

    with pytest.raises(RuntimeError, match="invalidated"):
        next(operation)
    operation.close()
    operation.close()
    assert calls == []


class TestCodecSlots:
    """Codecs use ``__slots__`` (PR #248 follow-up).

    A dict-backed decoder with 28 attributes fell out of CPython 3.14's
    compact shared-key layout and cost about 3% on streams of many small
    members. Slots fix the layout regardless of the attribute count.
    """

    @pytest.mark.parametrize("factory", [GzipEncoder, GzipDecoder])
    def test_codecs_have_no_instance_dict(self, factory) -> None:
        codec = factory()
        assert not hasattr(codec, "__dict__")
        with pytest.raises(AttributeError):
            codec.unrelated_attribute = 1

    @pytest.mark.parametrize("factory", [GzipEncoder, GzipDecoder])
    def test_codecs_stay_weakly_referenceable(self, factory) -> None:
        codec = factory()
        reference = weakref.ref(codec)
        assert reference() is codec
        del codec
        gc.collect()
        assert reference() is None

    def test_a_subclass_without_slots_gets_an_instance_dict(self) -> None:
        class Decoder(GzipDecoder):
            pass

        decoder = Decoder()
        decoder.extra = 1
        assert vars(decoder) == {"extra": 1}
