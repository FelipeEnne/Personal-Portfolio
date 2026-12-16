"""Resolve permitted canonical evidence fields against one immutable input snapshot."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict, cast

import yaml
from yaml.events import AliasEvent
from yaml.nodes import MappingNode

from resume.scripts.context.build_context import (
    CANONICAL_FILES,
    CAREER_DIR,
    CareerDataError,
    require_list,
    require_mapping,
    validate_unique_ids,
)
from resume.scripts.job.phrases import SKILL_EVIDENCE_SOURCES


_FILES = {f"career/{name}": key for key, name in CANONICAL_FILES.items()}
_LEVELS = {key: level for level, key, _, _ in SKILL_EVIDENCE_SOURCES}
_ARRAYS = {key: fields for _, key, _, fields in SKILL_EVIDENCE_SOURCES}
_SCALARS = {
    "experiences": frozenset({"id", "company", "employment_type", "start_date", "end_date", "current"}),
    "projects": frozenset({"id", "name", "type", "status", "featured"}),
    "education": frozenset({"id", "institution", "institution_short", "level", "start_date", "end_date"}),
    "certifications": frozenset({
        "id", "name", "issuer", "category", "level", "issue_date", "expiration_date", "resume_eligible", "featured",
    }),
}
_LOCALIZED = {
    "experiences": ("role", "highlights"),
    "projects": ("description", "highlights"),
    "education": ("degree", "field", "description"),
    "certifications": (),
}
_LANGUAGES = {"en", "pt"}
_MAX_BYTES = 2 * 1024 * 1024
_MAX_POINTER = 512
_MAX_DEPTH = 24
_BAD_ESCAPE = re.compile(r"~(?![01])")
_INDEX = re.compile(r"(?:0|[1-9][0-9]{0,7})\Z")
_SENSITIVE = re.compile(
    r"(?:^|[^a-z])(?:contacts?|e-?mail|phones?|address|notes?|internal|private|"
    r"credentials?|passwords?|secrets?|tokens?|api[_ -]?keys?|links?)(?:$|[^a-z])",
    re.IGNORECASE,
)
Scalar = str | int | float | bool | None


class CanonicalReference(TypedDict):
    file: str
    record_id: str | None
    field_path: str


class EvidenceResolutionError(ValueError):
    """A canonical input or reference falls outside the evidence contract."""


@dataclass(frozen=True)
class ResolvedEvidence:
    """An authentic field in a snapshot, with its source category."""

    reference: CanonicalReference
    level: str
    fingerprint: str
    value: Scalar = field(repr=False)


class _CanonicalYamlLoader(yaml.SafeLoader):
    """Disallow aliases and ambiguous keys in approved YAML files."""

    def __init__(self, stream: bytes) -> None:
        super().__init__(stream)
        self._depth = 0

    def compose_node(self, parent: object, index: object) -> yaml.Node:
        if self.check_event(AliasEvent) or self._depth >= _MAX_DEPTH:
            raise EvidenceResolutionError("Canonical YAML requires bounded nesting without aliases.")
        self._depth += 1
        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[str, object]:
        if not isinstance(node, MappingNode):
            raise EvidenceResolutionError("Canonical YAML requires a mapping node.")
        result: dict[str, object] = {}
        for raw_key, raw_value in node.value:
            key = self.construct_object(raw_key, deep=deep)
            if not isinstance(key, str) or key in result:
                raise EvidenceResolutionError("Canonical YAML requires unique string mapping keys.")
            result[key] = self.construct_object(raw_value, deep=deep)
        return result


def _read_canonical(directory: int, filename: str) -> bytes:
    descriptor = os.open(
        filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory,
    )
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_BYTES:
            raise EvidenceResolutionError(f"{filename!r} must be a bounded regular YAML file.")
        content = stream.read(_MAX_BYTES + 1)
    if len(content) > _MAX_BYTES:
        raise EvidenceResolutionError(f"{filename!r} exceeds the {_MAX_BYTES}-byte YAML limit.")
    return content


def _open_directory(root: Path) -> int:
    parts = Path(os.path.abspath(root)).parts
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(parts[0], flags)
    try:
        # Walk using directory descriptors so a replaced ancestor cannot redirect reads.
        for part in parts[1:]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
    except OSError:
        os.close(directory)
        raise
    return directory


def _read_inputs(root: Path) -> dict[str, bytes]:
    directory = _open_directory(root)
    try:
        return {_FILES[file]: _read_canonical(directory, Path(file).name) for file in _FILES}
    finally:
        os.close(directory)


def _parse_input(key: str, content: bytes) -> dict[str, object]:
    label = CANONICAL_FILES[key]
    try:
        parsed = yaml.load(content, Loader=_CanonicalYamlLoader)
        return require_mapping(parsed, label)
    except (yaml.YAMLError, UnicodeError, CareerDataError, EvidenceResolutionError):
        raise EvidenceResolutionError(f"{label!r} must contain safe, unambiguous canonical YAML.") from None


def _record_indexes(
    payload: dict[str, dict[str, object]],
) -> dict[str, dict[str, dict[str, object]]]:
    indexes = {}
    for _, key, collection, _ in SKILL_EVIDENCE_SOURCES:
        try:
            records = validate_unique_ids(require_list(payload[key].get(collection), collection), collection)
        except CareerDataError:
            raise EvidenceResolutionError(f"{CANONICAL_FILES[key]!r} requires unique nonempty record IDs.") from None
        indexes[key] = {str(record["id"]): record for record in records}
    return indexes


def _parts(pointer: object) -> tuple[str, ...]:
    if not isinstance(pointer, str) or len(pointer) > _MAX_POINTER or not pointer.startswith("/"):
        raise EvidenceResolutionError("Expected a bounded JSON Pointer for an approved field.")
    raw = pointer[1:].split("/")
    if len(raw) > 4 or any(not piece or _BAD_ESCAPE.search(piece) for piece in raw):
        raise EvidenceResolutionError("Expected a bounded JSON Pointer with valid escapes.")
    parts = tuple(piece.replace("~1", "/").replace("~0", "~") for piece in raw)
    if any(piece in {".", ".."} or _SENSITIVE.search(piece) for piece in parts):
        raise EvidenceResolutionError("Expected an approved field without traversal or private keys.")
    return parts


def _profile_field(path: tuple[str, ...]) -> bool:
    return len(path) == 3 and (
        (path[0] == "profile" and path[1] in {"title", "summary"} and path[2] in _LANGUAGES)
        or (path[0] == "skills" and _INDEX.fullmatch(path[2]) is not None)
    )


def _record_field(key: str, path: tuple[str, ...]) -> bool:
    head = path[0]
    if len(path) == 1:
        return head in _SCALARS[key]
    if head in _ARRAYS[key]:
        return len(path) == 2 and _INDEX.fullmatch(path[1]) is not None
    if key == "projects" and head == "skill_evidence":
        return len(path) == 2 and path[1] in {"professional", "project_based"}
    if head not in _LOCALIZED[key] or path[1] not in _LANGUAGES:
        return False
    return (
        len(path) == 3 and _INDEX.fullmatch(path[2]) is not None
        if head == "highlights" else len(path) == 2
    )


def _reference_scope(reference: Mapping[str, object]) -> tuple[str, tuple[str, ...]]:
    if not isinstance(reference, Mapping) or set(reference) != {"file", "record_id", "field_path"}:
        raise EvidenceResolutionError("Expected file, record_id, and field_path fields.")
    filename = reference["file"]
    if not isinstance(filename, str) or filename not in _FILES:
        raise EvidenceResolutionError("Expected one of the five canonical career YAML paths.")
    key = _FILES[filename]
    parts = _parts(reference["field_path"])
    record_id = reference["record_id"]
    if key == "profile":
        if record_id is None and _profile_field(parts):
            return filename, parts
    elif isinstance(record_id, str) and record_id.strip() and _record_field(key, parts):
        return filename, parts
    raise EvidenceResolutionError("Expected an approved evidence field and record reference.")


def validate_reference_scope(reference: Mapping[str, object]) -> None:
    """Check field privacy without reading the snapshot, e.g. for a project /name."""
    _reference_scope(reference)


def _step(value: object, token: str) -> object:
    if isinstance(value, dict) and token in value:
        return value[token]
    if isinstance(value, list) and _INDEX.fullmatch(token) and int(token) < len(value):
        return value[int(token)]
    raise EvidenceResolutionError("Evidence field is absent or has an invalid list index.")


def _lookup(root: dict[str, object], parts: tuple[str, ...]) -> Scalar:
    result: object = root
    for token in parts:
        result = _step(result, token)
    if result is None or type(result) in (str, int, float, bool):
        return cast(Scalar, result)
    raise EvidenceResolutionError("Expected an approved scalar evidence field.")


class CanonicalSnapshot:
    """Fixed canonical bytes, fingerprints, and indexed record values."""

    def __init__(self, inputs: dict[str, bytes]) -> None:
        """Build from approved file bytes. Use load_canonical_snapshot() for disk input."""
        if set(inputs) != set(CANONICAL_FILES):
            raise EvidenceResolutionError("Expected exactly the five canonical YAML inputs.")
        self._fingerprints = {
            name: hashlib.sha256(inputs[key]).hexdigest() for name, key in _FILES.items()
        }
        digest = hashlib.sha256()
        for name, fingerprint in sorted(self._fingerprints.items()):
            digest.update(name.encode("ascii") + b"\0" + bytes.fromhex(fingerprint))
        self._revision = digest.hexdigest()
        self._payload = {key: _parse_input(key, content) for key, content in inputs.items()}
        self._records = _record_indexes(self._payload)

    @property
    def revision(self) -> str:
        """Return the aggregate SHA-256 revision for the evaluation manifest."""
        return self._revision

    @property
    def fingerprints(self) -> dict[str, str]:
        """Return per-file SHA-256 digests, keyed by canonical reference file."""
        return dict(self._fingerprints)

    def canonical_data(self) -> dict[str, dict[str, object]]:
        """Return a private copy for deterministic helpers such as evaluate_technical()."""
        return deepcopy(self._payload)

    def require_revision(self, expected_revision: str) -> None:
        """Reject an input revision different from the loaded snapshot's revision."""
        if expected_revision != self._revision:
            raise EvidenceResolutionError("Stale canonical revision; expected the evaluation snapshot digest.")

    def _reference_root(self, key: str, record_id: object) -> dict[str, object]:
        if key == "profile":
            return self._payload[key]
        if not isinstance(record_id, str) or record_id not in self._records[key]:
            raise EvidenceResolutionError(f"Unknown evidence record ID for {CANONICAL_FILES[key]!r}.")
        return self._records[key][record_id]

    def resolve(
        self, reference: Mapping[str, object], *, expected_revision: str,
        expected_fingerprint: str | None = None,
    ) -> ResolvedEvidence:
        """Resolve one reference against its run revision, e.g. a project /name."""
        self.require_revision(expected_revision)
        filename, parts = _reference_scope(reference)
        record_id, pointer = reference["record_id"], reference["field_path"]
        fingerprint = self._fingerprints[filename]
        if expected_fingerprint is not None and fingerprint != expected_fingerprint:
            raise EvidenceResolutionError("Stale canonical file fingerprint; expected the snapshot digest.")
        key = _FILES[filename]
        root = self._reference_root(key, record_id)
        checked = CanonicalReference(
            file=filename, record_id=cast(str | None, record_id), field_path=cast(str, pointer)
        )
        return ResolvedEvidence(checked, _LEVELS.get(key, "profile"), fingerprint, _lookup(root, parts))


def load_canonical_snapshot(
    career_dir: Path = CAREER_DIR, *, expected_revision: str | None = None,
) -> CanonicalSnapshot:
    """Load only the approved files, for example load_canonical_snapshot()."""
    try:
        inputs = _read_inputs(career_dir)
    except (OSError, RuntimeError):
        raise EvidenceResolutionError("Approved canonical files must be readable regular files without symlinks.") from None
    snapshot = CanonicalSnapshot(inputs)
    if expected_revision is not None:
        snapshot.require_revision(expected_revision)
    return snapshot
