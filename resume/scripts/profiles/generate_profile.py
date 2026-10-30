#!/usr/bin/env python3
"""Generate one focused resume profile without publishing it."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import yaml

from resume.scripts.context import build_context as context_builder
from resume.scripts.docx import render_docx as docx_renderer
from resume.scripts.pdf import render_pdf as pdf_renderer


PROFILE_CONFIG_DIR = _REPO_ROOT / "resume" / "config" / "profiles"
PROFILE_OUTPUT_DIR = _REPO_ROOT / "generated" / "resumes" / "profiles"
PROFILE_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class ProfileBuildError(ValueError):
    """Raised when a resume profile is malformed or unavailable."""


def profile_config_path(profile_id: str) -> Path:
    """Resolve one safe profile slug to its config file.

    Example: `profile_config_path("data-engineer")`.
    """
    if not PROFILE_SLUG.fullmatch(profile_id):
        raise ProfileBuildError(
            f"profile id {profile_id!r}; expected a profile slug like 'data-engineer'"
        )
    return PROFILE_CONFIG_DIR / f"{profile_id}.yaml"


def load_profile_config(profile_id: str) -> dict[str, object]:
    """Load and validate one profile YAML mapping.

    Example: `load_profile_config("frontend")`.
    """
    path = profile_config_path(profile_id)
    if not path.is_file():
        raise ProfileBuildError(f"profile '{profile_id}' has no config file: {path}")
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ProfileBuildError(
            f"invalid YAML in profile config {path}: {error}"
        ) from error
    return context_builder.require_mapping(parsed, str(path))


def prepare_profile_context(
    context: dict[str, object],
    metadata_value: object,
    expected_id: str,
    language: str,
) -> dict[str, object]:
    """Apply a profile's localized title and summary to selected facts.

    Example: `prepare_profile_context(context, metadata, "backend", "en")`.
    """
    metadata = context_builder.require_mapping(metadata_value, "resume_profile")
    configured_id = context_builder.require_string(
        metadata.get("id"), "resume_profile.id"
    )
    if configured_id != expected_id:
        raise ProfileBuildError(
            "profile config id "
            f"{configured_id!r} does not match filename id {expected_id!r}"
        )
    result = dict(context)
    result["title"] = context_builder.localized_string(
        metadata.get("title"), language, "resume_profile.title"
    )
    result["summary"] = context_builder.localized_string(
        metadata.get("summary"), language, "resume_profile.summary"
    )
    return result


def profile_artifact_paths(profile_id: str, language: str) -> tuple[Path, Path, Path]:
    """Return isolated context, DOCX, and PDF destinations for a profile.

    Example: `profile_artifact_paths("frontend", "pt")`.
    """
    profile_config_path(profile_id)
    if language not in {"en", "pt"}:
        raise ProfileBuildError(f"language {language!r}; expected 'en' or 'pt'")
    output_dir = PROFILE_OUTPUT_DIR / profile_id
    label = "_".join(part.title() for part in profile_id.split("-"))
    suffix = language.upper()
    return (
        output_dir / f"resume-context-{language}.json",
        output_dir / f"Felipe_Enne_{label}_{suffix}.docx",
        output_dir / f"Felipe_Enne_{label}_{suffix}.pdf",
    )


def build_profile_context(profile_id: str, language: str) -> dict[str, object]:
    """Build a context from canonical facts and one profile selection.

    Example: `build_profile_context("data-engineer", "en")`.
    """
    profile_config = load_profile_config(profile_id)
    policy = profile_config.get("default_resume")
    canonical = context_builder.load_yaml_files(context_builder.CAREER_DIR)
    context = context_builder.build_context(canonical, policy, language)
    return prepare_profile_context(
        context, profile_config.get("resume_profile"), profile_id, language
    )


def generate_profile(profile_id: str, language: str) -> tuple[Path, Path, Path]:
    """Generate isolated JSON, DOCX, and PDF artifacts without publishing.

    Example: `generate_profile("backend", "pt")`.
    """
    context_path, docx_path, pdf_path = profile_artifact_paths(profile_id, language)
    context = build_profile_context(profile_id, language)
    context_path.parent.mkdir(parents=True, exist_ok=True)
    context_path.write_text(
        json.dumps(context, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    template_path = docx_renderer.TEMPLATE_DIR / f"template-{language}.docx"
    docx_renderer.render_docx(template_path, context_path, docx_path, language)
    pdf_renderer.convert_docx_to_pdf(docx_path, pdf_path)
    warning = pdf_renderer.page_count_warning(pdf_renderer.pdf_page_count(pdf_path))
    if warning:
        print(f"{profile_id}/{language}: {warning}", file=sys.stderr)
    return context_path, docx_path, pdf_path


def parse_args() -> argparse.Namespace:
    """Parse the profile slug and language requested on the command line.

    Example: `parse_args()` with `--profile frontend --lang en`.
    """
    parser = argparse.ArgumentParser(description="Generate a focused resume profile.")
    parser.add_argument(
        "--profile",
        required=True,
        help="profile slug under resume/config/profiles",
    )
    parser.add_argument(
        "--lang", required=True, choices=("en", "pt"), help="resume language"
    )
    return parser.parse_args()


def main() -> int:
    """Run the requested profile generation command.

    Example: `main()` after invoking `generate_profile.py --profile backend --lang en`.
    """
    args = parse_args()
    try:
        artifacts = generate_profile(args.profile, args.lang)
    except (ProfileBuildError, context_builder.CareerDataError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    for artifact in artifacts:
        print(f"Generated {artifact}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
