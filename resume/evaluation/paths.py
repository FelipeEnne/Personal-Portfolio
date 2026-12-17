"""Bounded I/O under explicitly approved evaluator paths."""

from __future__ import annotations

import fcntl
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from uuid import uuid4


OUTPUT = ("generated", "resumes", "evaluation")
_RESUMES = OUTPUT[:2]
_JOBS = ("resume", "jobs")
_PROFILES = ("resume", "config", "profiles")
_SAFE_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}")
REVISION_NAME = re.compile(r"revision-[a-f0-9]{64}")
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_LIMITS = {"context": 1024**2, "pdf": 16 * 1024**2, "docx": 16 * 1024**2,
           "job_description": 256 * 1024, "profile_config": 128 * 1024}
_SUFFIX = {
    "context": ".json", "pdf": ".pdf", "docx": ".docx",
    "job_description": ".txt", "profile_config": ".yaml",
}


class BoundaryError(ValueError):
    """An input or output violates the private evaluator boundary."""


def input_parts(path: str, kind: str) -> tuple[str, ...]:
    """Accept only repository-relative generated resumes, postings, or profile configs."""
    parts = tuple(path.split("/"))
    prefix = {"job_description": _JOBS, "profile_config": _PROFILES}.get(kind, _RESUMES)
    if (
        not len(prefix) < len(parts) <= 12
        or parts[:len(prefix)] != prefix
        or (parts[:len(OUTPUT)] == OUTPUT and not is_revision_input(parts, kind))
        or not all(
            item not in {"", ".", ".."} and item.isprintable() and "\\" not in item
            for item in parts
        )
        or not parts[-1].lower().endswith(_SUFFIX[kind])
        or (kind == "profile_config" and len(parts) != len(_PROFILES) + 1)
    ):
        raise BoundaryError(f"Expected an approved repository-relative {kind} path.")
    return parts


def is_revision_input(parts: tuple[str, ...], kind: str) -> bool:
    """Identify a fixed revision artifact path, such as a verified resume.json."""
    return (
        len(parts) == 6 and parts[:3] == OUTPUT
        and REVISION_NAME.fullmatch(parts[4]) is not None
        and kind in {"context", "docx", "pdf"}
        and parts[5] == f"resume{_SUFFIX[kind]}"
    )


@contextmanager
def _directory(root: Path, parts: tuple[str, ...], *, create: bool = False) -> Iterator[int]:
    absolute = Path(os.path.abspath(root))
    descriptor = os.open(absolute.anchor, _DIRECTORY)
    try:
        for part in absolute.parts[1:]:
            child = os.open(part, _DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        for part in parts:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            child = os.open(part, _DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def read_input(root: Path, path: str, kind: str, *, optional: bool = False) -> bytes | None:
    """Read approved bytes without following any symlink, e.g. a generated context."""
    parts = input_parts(path, kind)
    maximum = _LIMITS[kind]
    try:
        with _directory(root, parts[:-1]) as directory:
            descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
            with os.fdopen(descriptor, "rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise BoundaryError(f"Expected a regular {kind} file.")
                payload = source.read(maximum + 1)
    except FileNotFoundError:
        if optional:
            return None
        raise BoundaryError(f"Required {kind} input is missing.") from None
    except OSError:
        raise BoundaryError(f"Expected a readable {kind} input without symlinks.") from None
    if len(payload) > maximum:
        raise BoundaryError(f"{kind} exceeds the {maximum}-byte limit.")
    return payload


def output_parts(run_id: str, filename: str) -> tuple[str, ...]:
    """Return the fixed private path parts for a run JSON artifact."""
    if not _SAFE_COMPONENT.fullmatch(run_id) or not _SAFE_COMPONENT.fullmatch(filename) or not filename.endswith(".json"):
        raise BoundaryError("Expected a run ID and a single JSON output filename.")
    return (*OUTPUT, run_id, filename)


@contextmanager
def private_run_lock(root: Path, run_id: str) -> Iterator[None]:
    """Serialize writes by the local reviewer and applier for one private run."""
    parts = output_parts(run_id, "report.json")[:-1]
    with _directory(root, parts) as directory:
        fcntl.flock(directory, fcntl.LOCK_EX)
        yield


def write_output(root: Path, run_id: str, filename: str, payload: bytes) -> Path:
    """Create one run artifact, e.g. report.json, without following links or replacing files."""
    parts = output_parts(run_id, filename)
    try:
        with _directory(root, parts[:-1], create=True) as directory:
            fd = os.open(
                filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory
            )
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
    except OSError:
        raise BoundaryError("Expected a private evaluator output directory and unused filename.") from None
    return root.joinpath(*parts)


def read_output(
    root: Path, run_id: str, filename: str, maximum: int, *, optional: bool = False,
) -> bytes | None:
    """Read one bounded result under the same approved run directory."""
    return _read_run_file(root, output_parts(run_id, filename), maximum, optional)


def require_report_markdown(root: Path, run_id: str, maximum: int) -> None:
    """Require the regular Markdown companion of a committed report JSON."""
    parts = (*output_parts(run_id, "report.json")[:-1], "report.md")
    if not _read_run_file(root, parts, maximum, False):
        raise BoundaryError("The report pair is incomplete.")


def _read_run_file(
    root: Path, parts: tuple[str, ...], maximum: int, optional: bool,
) -> bytes | None:
    try:
        with _directory(root, parts[:-1]) as directory:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise BoundaryError("Expected a regular agent result file.")
                payload = stream.read(maximum + 1)
    except FileNotFoundError:
        if optional:
            return None
        raise BoundaryError("Expected an existing private run file.") from None
    except OSError:
        raise BoundaryError("Expected a readable private agent result file without symlinks.") from None
    if len(payload) > maximum:
        raise BoundaryError("Agent result exceeds the configured byte limit.")
    return payload


def _unused(directory: int, filename: str) -> None:
    try:
        os.stat(filename, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError(filename)


def _stage_private_file(directory: int, filename: str, payload: bytes) -> None:
    fd = os.open(
        filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
        dir_fd=directory,
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        os.unlink(filename, dir_fd=directory)
        raise


def write_immutable_json(root: Path, run_id: str, filename: str, payload: bytes) -> Path:
    """Atomically create a private review record, e.g. decision-<hash>.json."""
    parts = output_parts(run_id, filename)
    try:
        with _directory(root, parts[:-1]) as directory:
            _publish_staged_files(directory, {filename: payload})
    except OSError:
        raise BoundaryError("Expected an existing private run and an unused record filename.") from None
    return root.joinpath(*parts)


def _publish_staged_files(directory: int, payloads: dict[str, bytes]) -> None:
    for filename in payloads:
        _unused(directory, filename)
    staged: dict[str, str] = {}
    published: list[str] = []
    try:
        for filename, payload in payloads.items():
            temporary = f".{filename}.{uuid4().hex}.tmp"
            _stage_private_file(directory, temporary, payload)
            staged[filename] = temporary
        for filename, temporary in staged.items():
            os.link(temporary, filename, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            published.append(filename)
            if filename == "report.md":
                os.fsync(directory)
        os.fsync(directory)
    except OSError:
        for filename in published:
            os.unlink(filename, dir_fd=directory)
        raise
    finally:
        for temporary in staged.values():
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass


def write_report_pair(root: Path, run_id: str, json_bytes: bytes, markdown: bytes) -> tuple[Path, Path]:
    """Write the private pair without overwrite, publishing its JSON manifest last."""
    parts = output_parts(run_id, "report.json")
    try:
        with _directory(root, parts[:-1], create=True) as directory:
            _publish_staged_files(directory, {"report.md": markdown, "report.json": json_bytes})
    except OSError:
        raise BoundaryError("Could not write the report pair to unused private output paths.") from None
    return root.joinpath(*parts), root.joinpath(*parts[:-1], "report.md")
