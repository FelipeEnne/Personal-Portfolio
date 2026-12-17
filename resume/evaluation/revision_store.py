"""Private storage and fingerprint checks for reviewed resume revisions."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from resume.evaluation.contracts import parse_json, validate_contract, wire
from resume.evaluation.paths import (
    BoundaryError, REVISION_NAME, _directory, _unused, input_parts,
    is_revision_input, output_parts, read_input,
)


ARTIFACTS = {"context": "resume.json", "docx": "resume.docx", "pdf": "resume.pdf"}


def sha256_bytes(payload: bytes) -> str:
    """Fingerprint exact bytes, for example sha256_bytes(report_bytes)."""
    return hashlib.sha256(payload).hexdigest()


def load_manifest(root: Path, run_id: str, revision_id: str) -> dict[str, object]:
    """Read a bound revision manifest from its fixed private directory."""
    if not REVISION_NAME.fullmatch(revision_id):
        raise BoundaryError("Expected a revision ID consisting of 'revision-' and a SHA-256 digest.")
    parts = output_parts(run_id, "report.json")[:-1]
    try:
        with _directory(root, (*parts, revision_id)) as directory:
            fd = os.open("manifest.json", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise BoundaryError("Expected a regular revision manifest.")
                payload = stream.read(262145)
            checked = _decode_manifest(payload, run_id, revision_id)
            if checked["status"] == "applied":
                _require_revision_files(directory)
    except OSError:
        raise BoundaryError("Expected a readable private revision manifest without symlinks.") from None
    return checked


def _require_revision_files(directory: int) -> None:
    for filename in ARTIFACTS.values():
        info = os.stat(filename, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
            raise BoundaryError("Expected all three nonempty, regular revision artifacts.")


def _decode_manifest(payload: bytes, run_id: str, revision_id: str) -> dict[str, object]:
    if len(payload) > 262144:
        raise BoundaryError("Revision manifest exceeds 256 KiB.")
    manifest = parse_json(payload)
    validate_contract("revision-manifest", manifest)
    checked = cast(dict[str, object], manifest)
    if checked["run_id"] != run_id or checked["revision_id"] != revision_id:
        raise BoundaryError("Revision manifest belongs to a different run or revision.")
    _validate_manifest_binding(checked)
    return checked


def _validate_manifest_binding(manifest: dict[str, object]) -> None:
    decisions = cast(list[dict[str, str]], manifest["decisions"])
    identifiers = [row["proposal_id"] for row in decisions]
    identity = [manifest["run_id"], manifest["variant_id"], decisions]
    if manifest["revision_id"] != f"revision-{sha256_bytes(wire(identity))}":
        raise BoundaryError("Revision ID no longer matches the decision fingerprints.")
    if identifiers != sorted(set(identifiers)) or identifiers != manifest["proposal_ids"]:
        raise BoundaryError("Expected one decision reference per selected proposal.")
    if manifest["status"] == "applied" and manifest["applied_proposal_ids"] != identifiers:
        raise BoundaryError("An applied revision must include the exact approved proposal set.")


def read_evaluation_input(
    root: Path, path: str, kind: str, *, optional: bool = False,
) -> bytes | None:
    """Read an approved input, checking revision artifact fingerprints when present."""
    parts = input_parts(path, kind)
    revision = is_revision_input(parts, kind)
    payload = read_input(root, path, kind, optional=optional and not revision)
    if revision:
        manifest = load_manifest(root, parts[3], parts[4])
        fingerprints = cast(dict[str, str], manifest.get("artifact_fingerprints", {}))
        if payload is None or manifest["status"] != "applied" or fingerprints.get(kind) != sha256_bytes(payload):
            raise BoundaryError("Revision is incomplete or its artifact fingerprint has changed.")
    return payload


@contextmanager
def staged_revision(root: Path, run_id: str) -> Iterator[Path]:
    """Use a private working directory under the existing evaluation run."""
    parts = output_parts(run_id, "report.json")[:-1]
    with _directory(root, parts):
        with TemporaryDirectory(prefix=".revision-", dir=root.joinpath(*parts)) as name:
            yield Path(name)


def publish_revision(stage: Path, root: Path, manifest: dict[str, object]) -> Path:
    """Publish one immutable revision directory after validation and rendering."""
    validate_contract("revision-manifest", manifest)
    _validate_manifest_binding(manifest)
    revision_id = cast(str, manifest["revision_id"])
    parts = output_parts(cast(str, manifest["run_id"]), "report.json")[:-1]
    parent = root.joinpath(*parts)
    if stage.parent != parent or not stage.name.startswith(".revision-"):
        raise BoundaryError("Expected a staging directory inside the private evaluation run.")
    with _directory(root, (*parts, stage.name)) as staged:
        if manifest["status"] == "applied":
            _require_revision_files(staged)
        fd = os.open(
            "manifest.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600, dir_fd=staged,
        )
        with os.fdopen(fd, "wb") as stream:
            stream.write(wire(manifest))
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(staged)
    with _directory(root, parts) as directory:
        _unused(directory, revision_id)
        os.rename(stage.name, revision_id, src_dir_fd=directory, dst_dir_fd=directory)
        try:
            os.fsync(directory)
        except OSError:
            os.rename(revision_id, stage.name, src_dir_fd=directory, dst_dir_fd=directory)
            raise
    return parent / revision_id / "manifest.json"
