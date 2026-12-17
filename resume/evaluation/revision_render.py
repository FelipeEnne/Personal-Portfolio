"""Regenerate private revisions with the existing DOCX and PDF renderers."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from subprocess import TimeoutExpired
from typing import cast
from urllib.parse import urlsplit
from zipfile import is_zipfile

from resume.evaluation.checks.extraction import extract_snapshot
from resume.evaluation.contracts import wire
from resume.evaluation.revision_store import ARTIFACTS, sha256_bytes
from resume.scripts.docx.render_docx import (
    fill_package, open_docx_entries, reject_protected_paths, write_docx_package,
)
from resume.scripts.pdf.render_pdf import MAX_RESUME_PAGES, convert_docx_to_pdf, pdf_page_count


Row = dict[str, object]


class InvalidRevision(ValueError):
    """A revised context or renderer output did not pass validation."""


class PaginationFailure(InvalidRevision):
    """The revision has no verified page count within the two-page limit."""


def _links_are_safe(context: Row) -> bool:
    projects = cast(list[Row], context["projects"])
    link_sets = [cast(Row, context["links"]), *(cast(Row, item["links"]) for item in projects)]
    email = cast(Row, context["contact"])["email"]
    if email and not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=^_`{|}~-]+@[A-Za-z0-9.-]+", cast(str, email)):
        return False
    for links in link_sets:
        for url in links.values():
            if url and not _valid_web_link(cast(str, url)):
                return False
    return True


def _valid_web_link(url: str) -> bool:
    if any(char.isspace() or ord(char) < 32 for char in url):
        return False
    parts = urlsplit(url)
    return parts.scheme in {"https", "http"} and bool(parts.hostname) and parts.username is None


def write_revision_context(stage: Path, context: Row) -> None:
    """Write a schema-valid private context copy with supported hyperlink targets."""
    payload = wire(context)
    if extract_snapshot(payload, "context").status != "measured" or not _links_are_safe(context):
        raise InvalidRevision("Expected a valid revised resume context with ordinary web and email hyperlinks.")
    with (stage / ARTIFACTS["context"]).open("xb") as stream:
        stream.write(payload)
    (stage / ARTIFACTS["context"]).chmod(0o600)


def render_revision_docx(root: Path, stage: Path, context: Row) -> None:
    """Use the standard template, package, and layout code inside the checked revision stage."""
    language = cast(str, context["language"])
    template = root / f"docs/CV/template-{language}.docx"
    context_path, output = (stage / ARTIFACTS[kind] for kind in ("context", "docx"))
    reject_protected_paths(template, context_path, output)
    if template.resolve() != template or stage.resolve() != stage:
        raise InvalidRevision("Expected a real canonical template and private staging directory.")
    entries, package = open_docx_entries(template)
    fill_package(package, context, language)
    write_docx_package(output, entries, package)


def _artifact_bytes(path: Path, maximum: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            raise InvalidRevision("Expected a regular nonempty revision artifact within size limits.")
        os.fchmod(stream.fileno(), 0o600)
        payload = stream.read(maximum + 1)
        os.fsync(stream.fileno())
    if len(payload) > maximum:
        raise InvalidRevision("Revision artifact exceeds the evaluator input size limit.")
    return payload


def _render_docx(root: Path, stage: Path, context: Row, state: Row) -> bytes:
    state["docx"] = "failed"
    render_revision_docx(root, stage, context)
    path = stage / ARTIFACTS["docx"]
    payload = _artifact_bytes(path, 16 * 1024**2)
    if not is_zipfile(path):
        raise InvalidRevision("Expected a DOCX package from the renderer.")
    state["docx"] = "completed"
    return payload


def _render_pdf(stage: Path, state: Row) -> bytes:
    state["pdf"] = "failed"
    path = stage / ARTIFACTS["pdf"]
    convert_docx_to_pdf(stage / ARTIFACTS["docx"], path, temporary_parent=stage, timeout=90)
    payload = _artifact_bytes(path, 16 * 1024**2)
    if not payload.startswith(b"%PDF-"):
        raise InvalidRevision("Expected a PDF artifact from the renderer.")
    state["pdf"] = "completed"
    try:
        pages = pdf_page_count(path, timeout=15)
    except (OSError, TimeoutExpired) as error:
        raise PaginationFailure("Could not verify the page count.") from error
    state["pdf_pages"] = pages if isinstance(pages, int) and pages > 0 else None
    if pages is None or not 1 <= pages <= MAX_RESUME_PAGES:
        raise PaginationFailure("Expected a verified PDF with one or two pages.")
    return payload


def render_revision(root: Path, stage: Path, context: Row, state: Row) -> dict[str, str]:
    """Render DOCX and PDF entirely inside the stage and return exact artifact digests."""
    original = _artifact_bytes(stage / ARTIFACTS["context"], 1024**2)
    docx = _render_docx(root, stage, context, state)
    pdf = _render_pdf(stage, state)
    return {kind: sha256_bytes(payload) for kind, payload in (("context", original), ("docx", docx), ("pdf", pdf))}
