"""Extract bounded, local inputs without modifying source artifacts."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypedDict
from zipfile import BadZipFile, ZipFile

from jsonschema import Draft202012Validator

from resume.evaluation.checks.poppler_bytes import PopplerBytes
from resume.evaluation.contracts import parse_json
from resume.evaluation.scoring import ScoreStatus
from resume.scripts.docx.markup import WORD_NS, qn
from resume.scripts.job.build_job_context import BASE_SCHEMA_PATH
from resume.scripts.publish.publish_default import PublishError, parse_page_count


InputKind = Literal["context", "pdf", "docx", "job_description"]
_MAX_INPUT_BYTES = 16 * 1024 * 1024
_MAX_XML_BYTES = 4 * 1024 * 1024
_MAX_CONTEXT_BYTES = 1024 * 1024
_MAX_JOB_BYTES = 256 * 1024
_COMMAND_TIMEOUT = 15
_BODY = qn(WORD_NS, "body")
_PARAGRAPH = qn(WORD_NS, "p")
_TEXT = qn(WORD_NS, "t")
_RUN = qn(WORD_NS, "r")
_HIDDEN = qn(WORD_NS, "vanish")
_RUN_PROPERTIES = qn(WORD_NS, "rPr")
_VALUE = qn(WORD_NS, "val")
_REMOVED_MARKUP = {qn(WORD_NS, "del"), qn(WORD_NS, "moveFrom")}


class Fingerprint(TypedDict):
    kind: InputKind
    sha256: str


@dataclass(frozen=True)
class PageCount:
    """Page-count observation independent of text extraction."""

    status: ScoreStatus
    value: int | None = None


@dataclass(frozen=True)
class Extraction:
    """Local input snapshot and observations. Text and context may contain PII."""

    kind: InputKind
    status: ScoreStatus
    text: str | None = field(default=None, repr=False)
    context: dict[str, object] | None = field(default=None, repr=False)
    fingerprint: Fingerprint | None = None
    pages: PageCount = PageCount("not_applicable")
    limitations: tuple[str, ...] = ()

    @property
    def has_text(self) -> bool | None:
        """Distinguish a textless document from unavailable extraction."""
        return None if self.text is None else bool(self.text.strip())


class _ExtractionError(ValueError):
    """Safe diagnostic for a document that could not be read."""


class PopplerTools:
    """Bounded Poppler adapter for local PDF extraction."""

    def run(self, program: str, *arguments: str) -> str | None:
        """Run a tool, returning None if absent. Example: run('pdfinfo', '/tmp/resume.pdf')."""
        executable = shutil.which(program)
        if executable is None:
            return None
        result = subprocess.run(
            [executable, *arguments],
            capture_output=True,
            check=False,
            encoding="utf-8",
            env={**os.environ, "LC_ALL": "C"},
            timeout=_COMMAND_TIMEOUT,
        )
        if result.returncode:
            raise _ExtractionError(
                f"{program} exited with status {result.returncode}; expected readable PDF"
            )
        return result.stdout


def _read_local(path: Path, maximum: int) -> bytes:
    if not path.is_file():
        raise _ExtractionError("Expected an existing, readable regular file.")
    with path.open("rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise _ExtractionError("Expected a readable regular file.")
        payload = source.read(maximum + 1)
    if len(payload) > maximum:
        raise _ExtractionError(f"Input exceeds {maximum} bytes; expected a smaller file.")
    return payload


def _fingerprint(kind: InputKind, payload: bytes) -> Fingerprint:
    return {"kind": kind, "sha256": hashlib.sha256(payload).hexdigest()}


def _context(payload: bytes, fingerprint: Fingerprint) -> Extraction:
    context = parse_json(payload.decode("utf-8-sig"))
    schema = json.loads(BASE_SCHEMA_PATH.read_text(encoding="utf-8"))
    error = next(Draft202012Validator(schema).iter_errors(context), None)
    if error is not None:
        keyword = error.validator
        raise _ExtractionError(f"Resume context failed schema check {keyword!r}; expected a valid context.")
    return Extraction("context", "measured", context=context, fingerprint=fingerprint)


def _job(payload: bytes, fingerprint: Fingerprint) -> Extraction:
    text = payload.decode("utf-8-sig")
    if not text.strip() or "\x00" in text:
        raise _ExtractionError("Job input is empty or binary; expected nonblank UTF-8 text.")
    return Extraction("job_description", "measured", text=text, fingerprint=fingerprint)


def _elements_in_order(
    root: ET.Element, target: str, *, skip: frozenset[str] = frozenset(),
) -> list[ET.Element]:
    nodes = list(reversed(root))
    result: list[ET.Element] = []
    while nodes:
        item = nodes.pop()
        if item.tag in _REMOVED_MARKUP or item.tag in skip:
            continue
        if item.tag == target:
            result.append(item)
        nodes.extend(reversed(item))
    return result


def _paragraph_text(paragraph: ET.Element) -> str:
    parts: list[str] = []
    for run in _elements_in_order(paragraph, _RUN, skip=frozenset({_PARAGRAPH})):
        hidden = run.find(f"./{_RUN_PROPERTIES}/{_HIDDEN}")
        if hidden is not None and hidden.get(_VALUE) not in {"0", "false", "off"}:
            continue
        for child in run:
            if child.tag == _TEXT:
                parts.append(child.text or "")
            elif child.tag in _LINE_SEPARATORS:
                parts.append(_LINE_SEPARATORS[child.tag])
    return "".join(parts)


_LINE_SEPARATORS = {
    qn(WORD_NS, "tab"): "\t",
    qn(WORD_NS, "br"): "\n",
    qn(WORD_NS, "cr"): "\n",
}


def _docx(payload: bytes, fingerprint: Fingerprint) -> Extraction:
    with ZipFile(io.BytesIO(payload)) as archive:
        entry = archive.getinfo("word/document.xml")
        if entry.file_size > _MAX_XML_BYTES:
            raise _ExtractionError(f"DOCX body exceeds {_MAX_XML_BYTES} bytes; expected smaller XML.")
        with archive.open(entry) as document:
            xml = document.read(_MAX_XML_BYTES + 1)
    if len(xml) > _MAX_XML_BYTES or b"\x00" in xml or b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise _ExtractionError("DOCX body is oversized or uses unsupported XML; expected bounded UTF-8 XML.")
    root = ET.fromstring(xml)
    body = root.find(_BODY)
    if root.tag != qn(WORD_NS, "document") or body is None:
        raise _ExtractionError("DOCX body is missing; expected word/document.xml with a document body.")
    text = "\n".join(_paragraph_text(p) for p in _elements_in_order(body, _PARAGRAPH))
    limitations = ("DOCX inspection covers main-body text in XML order.",)
    return _text_result("docx", text, fingerprint, limitations=limitations)


def _text_result(
    kind: Literal["pdf", "docx"], text: str, fingerprint: Fingerprint,
    pages: PageCount = PageCount("not_applicable"), limitations: tuple[str, ...] = (),
) -> Extraction:
    if not text.strip():
        limitations += ("Extraction returned no nonblank text.",)
    return Extraction(kind, "measured", text=text, fingerprint=fingerprint,
                      pages=pages, limitations=limitations)


def _pdf_pages(path: Path, tools: PopplerTools | PopplerBytes) -> tuple[PageCount, tuple[str, ...]]:
    try:
        output = tools.run("pdfinfo", str(path))
        if output is None:
            return PageCount("not_measured"), ("pdfinfo is unavailable.",)
        count = parse_page_count(output, path)
        if count < 1:
            raise _ExtractionError(f"PDF page count is {count}; expected a positive count.")
        return PageCount("measured", count), ()
    except (OSError, subprocess.SubprocessError, UnicodeError, PublishError, _ExtractionError):
        return PageCount("failed"), ("PDF page count could not be read.",)


def _pdf_snapshot(path: Path, tools: PopplerTools | PopplerBytes, fingerprint: Fingerprint) -> Extraction:
    pages, limitations = _pdf_pages(path, tools)
    try:
        text = tools.run("pdftotext", "-enc", "UTF-8", str(path), "-")
    except (OSError, subprocess.SubprocessError, UnicodeError, _ExtractionError):
        return Extraction("pdf", "failed", fingerprint=fingerprint, pages=pages,
                          limitations=limitations + ("PDF text extraction failed.",))
    if text is None:
        return Extraction("pdf", "not_measured", fingerprint=fingerprint, pages=pages,
                          limitations=limitations + ("pdftotext is unavailable.",))
    return _text_result("pdf", text, fingerprint, pages, limitations)


def _pdf(payload: bytes, fingerprint: Fingerprint, tools: PopplerTools) -> Extraction:
    if not payload.startswith(b"%PDF-"):
        raise _ExtractionError("PDF signature is missing; expected a PDF document.")
    # Poppler and the fingerprint must inspect the same bytes.
    with tempfile.TemporaryDirectory(prefix="resume-evaluation-") as directory:
        path = Path(directory) / "resume.pdf"
        path.write_bytes(payload)
        return _pdf_snapshot(path, tools, fingerprint)


def _extract_payload(
    kind: InputKind, payload: bytes, fingerprint: Fingerprint, tools: PopplerTools | None,
) -> Extraction:
    if not payload:
        raise _ExtractionError("Input is empty; expected a nonempty document.")
    if kind == "pdf":
        return _pdf(payload, fingerprint, tools if tools is not None else PopplerTools())
    if kind == "docx":
        return _docx(payload, fingerprint)
    if kind == "context":
        return _context(payload, fingerprint)
    return _job(payload, fingerprint)


_LIMITS: dict[InputKind, int] = {
    "context": _MAX_CONTEXT_BYTES, "job_description": _MAX_JOB_BYTES,
    "pdf": _MAX_INPUT_BYTES, "docx": _MAX_INPUT_BYTES,
}


def _extract_safely(
    payload: bytes, kind: InputKind, tools: PopplerTools | None, *, in_memory: bool,
) -> Extraction:
    fingerprint = _fingerprint(kind, payload)
    try:
        if len(payload) > _LIMITS[kind]:
            raise _ExtractionError(f"{kind} input exceeds the extraction limit.")
        if in_memory and kind == "pdf":
            if not payload.startswith(b"%PDF-"):
                raise _ExtractionError("PDF signature is missing; expected a PDF document.")
            return _pdf_snapshot(Path("-"), PopplerBytes(payload), fingerprint)
        return _extract_payload(kind, payload, fingerprint, tools)
    except _ExtractionError as error:
        limitation = str(error)
    except (OSError, ValueError, BadZipFile, ET.ParseError, KeyError, RuntimeError, zlib.error):
        limitation = f"Could not read {kind} input; expected a readable, well-formed document."
    pages = PageCount("failed" if kind == "pdf" else "not_applicable")
    return Extraction(kind, "failed", fingerprint=fingerprint, pages=pages, limitations=(limitation,))


def extract_snapshot(payload: bytes, kind: InputKind) -> Extraction:
    """Parse already-approved bytes, for example extract_snapshot(payload, 'context')."""
    return _extract_safely(payload, kind, None, in_memory=True)


def extract_input(
    path: Path, kind: InputKind, *, tools: PopplerTools | None = None,
) -> Extraction:
    """Read one local input, for example extract_input(Path('resume.pdf'), 'pdf')."""
    try:
        return _extract_safely(_read_local(path, _LIMITS[kind]), kind, tools, in_memory=False)
    except (OSError, _ExtractionError):
        pages = PageCount("failed" if kind == "pdf" else "not_applicable")
        return Extraction(kind, "failed", pages=pages, limitations=("Expected a readable regular file within extraction limits.",))
