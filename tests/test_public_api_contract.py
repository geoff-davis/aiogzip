from __future__ import annotations

import dataclasses
import gzip
import hashlib
import importlib.metadata
import importlib.util
import json
import subprocess
import sys
import types
import typing
from pathlib import Path

import pytest

import aiogzip

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "capture_public_api.py"
MANIFEST = ROOT / "tests" / "data" / "public_api_2_2.json"
# The frozen contracts of the earlier lines, as released. A later line adds to
# them and never edits them.
BASELINES = {
    "2.0": "e0168ae90bf4f265da9255a6d0bfc3e27cf6f0282861ac6c5f253da67e9d8951",
    "2.1": "14216fa155dafcb48dfc566444d0cf4fe8e101f1683350a94f049912e6988067",
}
# Class constants, which the manifest does not record. Their values may change;
# docs/api.md names DEFAULT_CHUNK_SIZE, so that one has to stay.
_CLASS_CONSTANTS = {
    "BUFFER_COMPACTION_THRESHOLD",
    "DEFAULT_BATCH_HINT",
    "DEFAULT_CHUNK_SIZE",
}


def _baseline_path(line: str) -> Path:
    return ROOT / "tests" / "data" / f"public_api_{line.replace('.', '_')}.json"


def _removed_or_altered(baseline: object, current: object, path: str) -> list[str]:
    """List every baseline entry that ``current`` lacks or holds differently.

    A mapping may gain keys, and an export list and the list of stable
    message prefixes may gain entries. A signature may gain parameters, as
    ``docs/stability.md`` allows a minor release to, only where no older call
    can tell: after every older parameter, each with a default. Everything
    else, down to each older parameter of each signature, must be equal.
    """
    if isinstance(baseline, dict):
        if not isinstance(current, dict):
            return [path]
        problems = []
        for key, value in baseline.items():
            if key not in current:
                problems.append(f"{path}.{key}")
            else:
                problems.extend(
                    _removed_or_altered(value, current[key], f"{path}.{key}")
                )
        return problems
    if path.endswith(".exports") or path.endswith(".stable_message_prefixes"):
        assert isinstance(baseline, list) and isinstance(current, list)
        return [f"{path}: {name}" for name in baseline if name not in current]
    if path.endswith(".parameters"):
        assert isinstance(baseline, list) and isinstance(current, list)
        if current[: len(baseline)] != baseline:
            return [path]
        return [
            f"{path}: {parameter['name']}"
            for parameter in current[len(baseline) :]
            if parameter["default"]["kind"] == "required"
            or parameter["kind"] in ("VAR_POSITIONAL", "VAR_KEYWORD")
        ]
    return [] if baseline == current else [path]


@pytest.mark.parametrize("line", BASELINES)
def test_frozen_baseline_is_unchanged(line):
    # A Windows checkout may convert line endings; the content is what counts.
    content = _baseline_path(line).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(content).hexdigest() == BASELINES[line]


@pytest.mark.parametrize("line", BASELINES)
def test_current_manifest_contains_each_baseline_unaltered(line):
    baseline = json.loads(_baseline_path(line).read_text(encoding="utf-8"))
    current = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert baseline.pop("release_line") == line
    assert current.pop("release_line") == "2.2"
    assert _removed_or_altered(baseline, current, "api") == []


# Written in aiogzip but not part of the contract's member lists: constructors
# are recorded separately, and the synchronous protocols only raise a TypeError.
_UNLISTED_SPECIAL_METHODS = {
    "__init__",
    "__repr__",
    "__del__",
    "__enter__",
    "__exit__",
    "__iter__",
    # Python 3.14 compiles class annotations into a function.
    "__annotate_func__",
}


def _public_members(cls: type) -> set[str]:
    """Public names, and the special methods written in aiogzip's source."""
    members = {name for name in dir(cls) if not name.startswith("_")}
    for base in cls.__mro__:
        for name, value in vars(base).items():
            code = getattr(value, "__code__", None)
            if (
                name.startswith("__")
                and code is not None
                and Path(code.co_filename).parent == Path(aiogzip.__file__).parent
            ):
                members.add(name)
    return members


def _unrecorded_members() -> dict[str, set[str]]:
    module = _capture_module()
    recorded = {name: set(names) for name, names in module._CLASS_MEMBERS.items()}
    for name in module._DATACLASSES:
        fields = {field.name for field in dataclasses.fields(getattr(aiogzip, name))}
        recorded[name] = recorded.get(name, set()) | fields
    for name, names in module._PROTOCOLS.items():
        recorded[name] = set(names)
    allowed = _CLASS_CONSTANTS | _UNLISTED_SPECIAL_METHODS
    missing = {
        name: _public_members(getattr(aiogzip, name)) - names - allowed
        for name, names in recorded.items()
    }
    return {name: names for name, names in missing.items() if names}


def test_every_public_member_is_in_the_contract():
    """The capture lists members by hand, so a new one is easy to miss."""
    assert _unrecorded_members() == {}
    assert isinstance(aiogzip.AsyncGzipBinaryFile.DEFAULT_CHUNK_SIZE, int)


@pytest.mark.parametrize(
    "name",
    ["AsyncGzipTextFile", "GzipDecoder", "GzipInfo", "EngineInfo", "WithAsyncRead"],
)
@pytest.mark.parametrize("member", ["added", "__added__"])
def test_an_unrecorded_member_is_reported(monkeypatch, name, member):
    # Any function from aiogzip's source will do as the added method.
    method = aiogzip.AsyncGzipBinaryFile.close
    monkeypatch.setattr(getattr(aiogzip, name), member, method, raising=False)
    assert _unrecorded_members() == {name: {member}}


def test_baseline_comparison_reports_removals_and_changes():
    baseline = {"functions": {"f": {"default": 1}}, "m": {"exports": ["a", "b"]}}
    assert _removed_or_altered(baseline, baseline, "api") == []
    grown = {
        "functions": {"f": {"default": 1}, "g": {}},
        "m": {"exports": ["a", "b", "c"]},
        "new": 1,
    }
    assert _removed_or_altered(baseline, grown, "api") == []
    broken = {"functions": {"f": {"default": 2}}, "m": {"exports": ["b"]}}
    assert _removed_or_altered(baseline, broken, "api") == [
        "api.functions.f.default",
        "api.m.exports: a",
    ]
    assert _removed_or_altered(baseline, {"m": baseline["m"]}, "api") == [
        "api.functions"
    ]


def _parameter(name, default="value", kind="KEYWORD_ONLY"):
    return {"name": name, "kind": kind, "default": {"kind": default}}


def test_baseline_comparison_lets_a_signature_gain_only_optional_parameters():
    baseline = {"f": {"parameters": [_parameter("a", "required"), _parameter("b")]}}
    old = baseline["f"]["parameters"]

    def compare(parameters):
        return _removed_or_altered(baseline, {"f": {"parameters": parameters}}, "api")

    assert compare([*old, _parameter("c")]) == []
    # Inserted before a 2.0 parameter, reordered, removed or altered.
    assert compare([old[0], _parameter("c"), old[1]]) == ["api.f.parameters"]
    assert compare([old[1], old[0]]) == ["api.f.parameters"]
    assert compare([old[0]]) == ["api.f.parameters"]
    assert compare([old[0], _parameter("b", "required")]) == ["api.f.parameters"]
    # Appended, but a 2.0 call would now fail or mean something else.
    assert compare([*old, _parameter("c", "required")]) == ["api.f.parameters: c"]
    assert compare([*old, _parameter("kw", "empty", "VAR_KEYWORD")]) == [
        "api.f.parameters: kw"
    ]


def test_baseline_comparison_lets_stable_message_prefixes_grow():
    baseline = {"stable_message_prefixes": ["a"]}
    assert (
        _removed_or_altered(baseline, {"stable_message_prefixes": ["a", "b"]}, "api")
        == []
    )
    assert _removed_or_altered(baseline, {"stable_message_prefixes": ["b"]}, "api") == [
        "api.stable_message_prefixes: a"
    ]


def _capture_module():
    spec = importlib.util.spec_from_file_location("capture_public_api", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_public_api_manifest_matches_runtime():
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--check", str(MANIFEST)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_public_api_capture_is_deterministic():
    module = _capture_module()
    first = module.render(module.capture())
    second = module.render(module.capture())
    assert first == second
    assert first.endswith("\n")
    assert json.loads(first)["schema_version"] == 1


def test_public_api_annotations_are_interpreter_neutral():
    module = _capture_module()

    assert module._annotation_name(Path) == "pathlib.Path"
    assert module._annotation_name(typing.Optional[int]) == "Optional[int]"
    assert (
        module._annotation_name(typing.Union[int, float, None])
        == "Union[int, float, NoneType]"
    )
    assert (
        module._annotation_name(typing.Union[str, bytes, Path, None])
        == "Union[str, bytes, pathlib.Path, NoneType]"
    )
    assert (
        module._annotation_name(typing.AsyncIterable[typing.Union[bytes, bytearray]])
        == "AsyncIterable[Union[bytes, bytearray]]"
    )
    assert module._annotation_name(typing.AsyncIterable[bytes]) == (
        "AsyncIterable[bytes]"
    )


def test_public_api_capture_rejects_duplicate_exports():
    module = _capture_module()
    fake = types.ModuleType("duplicate_exports")
    fake.__all__ = ["value", "value"]
    fake.value = object()
    with pytest.raises(ValueError, match="contains duplicates: value"):
        module._exports(fake)


def test_public_api_capture_rejects_missing_exports():
    module = _capture_module()
    fake = types.ModuleType("missing_exports")
    fake.__all__ = ["missing"]
    with pytest.raises(ValueError, match="contains missing names: missing"):
        module._exports(fake)


def test_version_is_public_string_synchronized_with_metadata():
    assert isinstance(aiogzip.__version__, str)
    assert aiogzip.__version__ == importlib.metadata.version("aiogzip")


def test_engine_info_shape_without_freezing_diagnostic_values():
    # Engine-selection tests reload the private engine module. Verify public
    # class identity in a clean interpreter so this contract is order-neutral.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import aiogzip; "
                "info = aiogzip.engine_info(); "
                "assert isinstance(info, aiogzip.EngineInfo); "
                "assert all(isinstance(value, str) for value in "
                "(info.compression, info.decompression, info.crc32))"
            ),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_documented_decompression_limit_message_prefix():
    decoder = aiogzip.GzipDecoder(max_decompressed_size=3)
    operation = decoder.feed(gzip.compress(b"four", mtime=0))
    with pytest.raises(OSError) as caught:
        b"".join(operation)
    assert str(caught.value).startswith(
        "decompressed output exceeded max_decompressed_size"
    )


def test_documented_member_limit_message_prefix():
    decoder = aiogzip.GzipDecoder(max_members=1)
    operation = decoder.feed(gzip.compress(b"one", mtime=0) * 2)
    with pytest.raises(OSError) as caught:
        b"".join(operation)
    assert type(caught.value) is OSError
    assert str(caught.value).startswith("gzip stream exceeded max_members")
