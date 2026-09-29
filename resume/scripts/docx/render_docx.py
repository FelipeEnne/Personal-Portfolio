#!/usr/bin/env python3
"""Render a resume context into a copy of an existing DOCX template."""

from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from resume.scripts.docx.labels import LANGUAGE_LABELS
from resume.scripts.docx.markup import (
    DOCUMENT_PATH,
    DOCUMENT_RELS_PATH,
    PACKAGE_REL_NS,
    WORD_NS,
    W_IND,
    W_P,
    W_PPR,
    W_R,
    W_T,
    RelationshipWriter,
    RenderError,
    make_bullet,
    qn,
    require_mapping,
    require_string,
)
from resume.scripts.docx.sections import render_body


REPOSITORY_ROOT = _REPO_ROOT
GENERATED_DIR = REPOSITORY_ROOT / "generated" / "resumes"
DEFAULT_RESUME_DIR = GENERATED_DIR / "default"
JOBS_RESUME_DIR = GENERATED_DIR / "jobs"
TEMPLATE_DIR = REPOSITORY_ROOT / "docs" / "CV"
PUBLIC_DOC_DIR = REPOSITORY_ROOT / "assets" / "doc"

__all__ = [
    "DOCUMENT_PATH",
    "PUBLIC_DOC_DIR",
    "RenderError",
    "TEMPLATE_DIR",
    "WORD_NS",
    "W_IND",
    "W_P",
    "W_PPR",
    "W_R",
    "W_T",
    "make_bullet",
    "qn",
    "render_docx",
]


def register_document_namespaces(xml_bytes: bytes) -> None:
    for _, namespace in ET.iterparse(io.BytesIO(xml_bytes), events=("start-ns",)):
        prefix, uri = namespace
        ET.register_namespace(prefix, uri)
    ET.register_namespace("", PACKAGE_REL_NS)


def reject_protected_paths(
    template_path: Path, context_path: Path, output_path: Path
) -> None:
    """Keep generation from overwriting templates or published PDFs."""
    if output_path.resolve().is_relative_to(TEMPLATE_DIR.resolve()):
        raise RenderError(
            f"output {output_path} is under docs/CV/; expected a generated path"
        )
    if output_path.resolve().is_relative_to(PUBLIC_DOC_DIR.resolve()):
        raise RenderError(
            f"output {output_path} is under assets/doc/; rendering must not publish"
        )
    if template_path.resolve() == output_path.resolve():
        raise RenderError(
            f"output {output_path} is the template; expected a separate DOCX path"
        )
    if not template_path.is_file():
        raise RenderError(f"template not found: {template_path}")
    if not context_path.is_file():
        raise RenderError(f"resume context not found: {context_path}")


def load_context(context_path: Path) -> dict[str, object]:
    try:
        parsed = json.loads(context_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise RenderError(
            f"invalid JSON in {context_path}: {error}; expected a JSON object"
        ) from error
    return require_mapping(parsed, "context")


def require_language_match(context: dict[str, object], language: str) -> None:
    context_language = require_string(context.get("language"), "language")
    if context_language != language:
        raise RenderError(
            f"context language is {context_language!r}; expected {language!r}"
        )


def job_directory(context: dict[str, object]) -> Path | None:
    job = context.get("job")
    if job is None:
        return None
    job_data = require_mapping(job, "job")
    slug = require_string(job_data.get("slug"), "job.slug")
    return JOBS_RESUME_DIR / slug


def reject_job_path_mismatch(
    context: dict[str, object],
    context_path: Path,
    output_path: Path,
    template_path: Path,
    language: str,
) -> None:
    directory = job_directory(context)
    if directory is None:
        return
    if not context_path.resolve().is_relative_to(directory.resolve()):
        raise RenderError(
            f"context {context_path} is outside {directory}; "
            "expected generated/resumes/jobs/<slug>/"
        )
    if not output_path.resolve().is_relative_to(directory.resolve()):
        raise RenderError(
            f"output {output_path} is outside {directory}; "
            "expected the same generated/resumes/jobs/<slug>/ directory"
        )
    expected_template = TEMPLATE_DIR / f"template-{language}.docx"
    if template_path.resolve() != expected_template.resolve():
        raise RenderError(
            f"template is {template_path}; expected {expected_template}"
        )


def open_docx_entries(template_path: Path) -> tuple[list[object], dict[str, bytes]]:
    try:
        with ZipFile(template_path, "r") as archive:
            entries = archive.infolist()
            package = {
                entry.filename: archive.read(entry.filename) for entry in entries
            }
    except (BadZipFile, OSError) as error:
        raise RenderError(
            f"could not read DOCX template {template_path}: {error}"
        ) from error
    if DOCUMENT_PATH not in package or DOCUMENT_RELS_PATH not in package:
        raise RenderError(
            f"template {template_path} is missing {DOCUMENT_PATH} or "
            f"{DOCUMENT_RELS_PATH}"
        )
    return entries, package


def write_docx_package(
    output_path: Path, entries: list, package: dict[str, bytes]
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            dir=output_path.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
        with ZipFile(temporary_path, "w", compression=ZIP_DEFLATED) as output_archive:
            for entry in entries:
                output_archive.writestr(entry, package[entry.filename])
        temporary_path.replace(output_path)
    except OSError as error:
        raise RenderError(f"could not write {output_path}: {error}") from error
    finally:
        if temporary_path != output_path and temporary_path.exists():
            temporary_path.unlink()


def fill_package(
    package: dict[str, bytes], context: dict[str, object], language: str
) -> None:
    register_document_namespaces(package[DOCUMENT_PATH])
    document = ET.fromstring(package[DOCUMENT_PATH])
    relationships = ET.fromstring(package[DOCUMENT_RELS_PATH])
    render_body(document, RelationshipWriter(relationships), context, language)
    package[DOCUMENT_PATH] = ET.tostring(document, encoding="utf-8", xml_declaration=True)
    package[DOCUMENT_RELS_PATH] = ET.tostring(
        relationships, encoding="utf-8", xml_declaration=True
    )


def render_docx(
    template_path: Path,
    context_path: Path,
    output_path: Path,
    language: str,
) -> None:
    """Fill a copy of a DOCX template from a resume context JSON file.

    Example:
        render_docx(template, context_path, output_path, "en")
    """
    reject_protected_paths(template_path, context_path, output_path)
    context = load_context(context_path)
    require_language_match(context, language)
    reject_job_path_mismatch(
        context, context_path, output_path, template_path, language
    )
    entries, package = open_docx_entries(template_path)
    fill_package(package, context, language)
    write_docx_package(output_path, entries, package)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render a resume context into a copy of a DOCX template."
    )
    parser.add_argument("--lang", choices=("en", "pt"))
    parser.add_argument("--context", type=Path, help="input resume-context JSON")
    parser.add_argument("--template", type=Path, help="input DOCX template")
    parser.add_argument("--output", type=Path, help="output DOCX path")
    return parser.parse_args()


def context_from_args(args: argparse.Namespace) -> tuple[str, Path, dict[str, object]]:
    if args.context:
        context_path = args.context.resolve()
        context = load_context(context_path)
        language = require_string(context.get("language"), "language")
        if language not in LANGUAGE_LABELS:
            raise RenderError(
                f"language is {language!r}; expected one of {sorted(LANGUAGE_LABELS)}"
            )
        if args.lang and args.lang != language:
            raise RenderError(
                f"context language is {language!r}; expected --lang {args.lang!r}"
            )
        return language, context_path, context
    if not args.lang:
        raise RenderError("--lang is required when --context is not provided")
    language = args.lang
    return language, GENERATED_DIR / f"resume-context-{language}.json", {}


def output_path_for(
    args: argparse.Namespace, language: str, context: dict[str, object]
) -> Path:
    if args.output:
        return args.output.resolve()
    suffix = language.upper()
    directory = job_directory(context)
    if directory is not None:
        slug = directory.name
        label = "_".join(part.title() for part in slug.split("-"))
        return directory / f"Felipe_Enne_{label}_{suffix}.docx"
    return DEFAULT_RESUME_DIR / f"Felipe_Enne_Default_{suffix}.docx"


def main() -> int:
    args = parse_args()
    try:
        language, context_path, context = context_from_args(args)
        template_path = args.template or TEMPLATE_DIR / f"template-{language}.docx"
        output_path = output_path_for(args, language, context)
        render_docx(template_path, context_path, output_path, language)
    except (RenderError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Rendered DOCX written to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
