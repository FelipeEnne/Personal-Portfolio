#!/usr/bin/env python3
"""Export private canonical career facts for local JobPilot import."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    from jsonschema import Draft202012Validator
except ImportError:  # pragma: no cover - depends on the execution environment
    print(
        "Error: jsonschema is required; install portfolio/requirements.txt.",
        file=sys.stderr,
    )
    raise SystemExit(2)

from portfolio.scripts.context.career_values import (
    CAREER_DIR,
    PortfolioDataError,
    load_canonical_data,
    require_mapping,
    require_string,
    string_list,
)

SCHEMA_PATH = (
    _REPO_ROOT / "portfolio" / "schema" / "jobpilot-career-profile.schema.json"
)
DEFAULT_OUTPUT = (
    _REPO_ROOT
    / "generated"
    / "integrations"
    / "jobpilot"
    / "career-profile.json"
)
PRIVATE_SOURCE_FILES = (
    "profile.yaml",
    "experience.yaml",
    "projects.yaml",
    "education.yaml",
    "certifications.yaml",
)


def canonical_revision() -> str:
    """Fingerprint canonical inputs so JobPilot can identify unchanged imports.

    Example:
        revision = canonical_revision()
    """
    digest = hashlib.sha256()
    for filename in PRIVATE_SOURCE_FILES:
        digest.update(filename.encode("utf-8"))
        digest.update((CAREER_DIR / filename).read_bytes())
    return digest.hexdigest()


def bilingual(value: object, path: str) -> dict[str, str]:
    translations = require_mapping(value, path)
    return {
        language: require_string(translations.get(language), f"{path}.{language}")
        for language in ("en", "pt")
    }


def remove_internal_notes(value: object) -> object:
    """Copy canonical values while removing internal notes at every depth.

    Example: `remove_internal_notes({"source_notes": {"note": "private"}})`.
    """
    if isinstance(value, dict):
        return {
            key: remove_internal_notes(field)
            for key, field in value.items()
            if key != "source_notes"
        }
    if isinstance(value, list):
        return [remove_internal_notes(item) for item in value]
    return value


def clean_records(value: object, path: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise PortfolioDataError(f"{path} is {value!r}; expected a list of records")
    return [
        require_mapping(
            remove_internal_notes(require_mapping(record, f"{path}[{index}]")),
            f"{path}[{index}] without internal notes",
        )
        for index, record in enumerate(value)
    ]


def export_highlights(record: dict[str, object], path: str) -> dict[str, str]:
    """Convert canonical bullets to the bilingual text used by the export."""
    translations = require_mapping(record.get("highlights"), path)
    result = {}
    for language in ("en", "pt"):
        label = f"{path}.{language}"
        value = translations.get(language)
        if isinstance(value, list):
            value = "\n".join(entry.strip() for entry in string_list(value, label))
        result[language] = require_string(value, label)
    return result


def narrative_records(value: object, collection: str) -> list[dict[str, object]]:
    """Keep the existing export shape for experience and project records."""
    records = clean_records(value, collection)
    for index, record in enumerate(records):
        record["highlights"] = export_highlights(record, f"{collection}[{index}].highlights")
        if collection == "projects" and record.get("status") is None:
            record["status"] = "unknown"
    return records


def build_skills(skill_groups: dict[str, object]) -> list[dict[str, str]]:
    return [
        {"category": category, "name": skill}
        for category, values in skill_groups.items()
        for skill in string_list(values, f"profile.yaml.skills.{category}")
    ]


def build_profile(profile: dict[str, object]) -> dict[str, object]:
    return {
        "name": require_string(profile.get("name"), "profile.yaml.profile.name"),
        "title": bilingual(profile.get("title"), "profile.yaml.profile.title"),
        "summary": bilingual(profile.get("summary"), "profile.yaml.profile.summary"),
        "location": profile.get("location"),
    }


def build_collections(canonical: dict[str, dict[str, object]]) -> dict[str, object]:
    return {
        "experiences": narrative_records(
            canonical["experiences"].get("experiences"), "experiences"
        ),
        "projects": narrative_records(
            canonical["projects"].get("projects"), "projects"
        ),
        "education": clean_records(
            canonical["education"].get("education"), "education.yaml.education"
        ),
        "certifications": clean_records(
            canonical["certifications"].get("certifications"),
            "certifications.yaml.certifications",
        ),
    }


def build_source(generated_at: str) -> dict[str, str]:
    return {
        "key": "personal-portfolio",
        "revision": canonical_revision(),
        "generatedAt": generated_at,
    }


def build_export(
    canonical: dict[str, dict[str, object]], generated_at: str
) -> dict[str, object]:
    """Build a minimized, bilingual career snapshot without contact details.

    Example:
        export = build_export(load_canonical_data(), "2026-11-19T12:00:00Z")
    """
    source_profile = canonical["profile"]
    profile = require_mapping(source_profile.get("profile"), "profile.yaml.profile")
    skill_groups = require_mapping(source_profile.get("skills"), "profile.yaml.skills")
    return {
        "schemaVersion": "1.0.0",
        "source": build_source(generated_at),
        "profile": build_profile(profile),
        "skills": build_skills(skill_groups),
        **build_collections(canonical),
    }


def validated_export() -> dict[str, object]:
    payload = build_export(load_canonical_data(), datetime.now(timezone.utc).isoformat())
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = sorted(
        Draft202012Validator(
            schema, format_checker=Draft202012Validator.FORMAT_CHECKER
        ).iter_errors(payload),
        key=lambda error: list(error.path),
    )
    if errors:
        details = ", ".join(f"{error.json_path} ({error.validator})" for error in errors)
        raise PortfolioDataError(f"export failed schema validation: {details}")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export private canonical career data for JobPilot."
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    output = args.output if args.output.is_absolute() else Path.cwd() / args.output
    try:
        payload = validated_export()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except (OSError, json.JSONDecodeError, PortfolioDataError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Private JobPilot career export written to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
