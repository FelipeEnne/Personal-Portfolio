#!/usr/bin/env python3
"""Build a public portfolio context from canonical career YAML."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    from jsonschema import Draft202012Validator
except ImportError:  # pragma: no cover - depends on the execution environment
    print(
        "Error: jsonschema is required. Install dependencies with "
        "'python3 -m pip install -r portfolio/requirements.txt'.",
        file=sys.stderr,
    )
    raise SystemExit(2)

from portfolio.scripts.context.career_values import (
    PortfolioDataError,
    load_canonical_data,
    load_yaml,
    localized_string,
    optional_string,
    records_by_id,
    require_boolean,
    require_mapping,
    require_string,
    select_records,
    string_list,
    unique_string_list,
    validated_repo_file,
)
from portfolio.scripts.context.project_entries import build_projects


REPOSITORY_ROOT = _REPO_ROOT
CONFIG_PATH = REPOSITORY_ROOT / "portfolio" / "config" / "default.yaml"
SCHEMA_PATH = (
    REPOSITORY_ROOT / "portfolio" / "schema" / "portfolio-context.schema.json"
)
DEFAULT_OUTPUT_DIR = REPOSITORY_ROOT / "generated" / "portfolio"


def profile_contact(contact: dict[str, object]) -> dict[str, str | None]:
    return {
        "email": optional_string(contact.get("email"), "profile.yaml.profile.contact.email"),
        "phone": optional_string(contact.get("phone"), "profile.yaml.profile.contact.phone"),
    }


def profile_links(links: dict[str, object]) -> dict[str, str | None]:
    return {
        key: optional_string(links.get(key), f"profile.yaml.profile.links.{key}")
        for key in ("github", "linkedin", "medium", "portfolio")
    }


def profile_visibility(show: dict[str, object]) -> dict[str, bool]:
    return {
        "phone": require_boolean(show.get("phone"), "default_portfolio.profile.show.phone"),
        "medium": require_boolean(show.get("medium"), "default_portfolio.profile.show.medium"),
        "portfolio_link": require_boolean(
            show.get("portfolio_link"),
            "default_portfolio.profile.show.portfolio_link",
        ),
    }


def build_profile(
    canonical_profile: dict[str, object], policy_value: object, language: str
) -> dict[str, object]:
    """Select the public identity fields for one portfolio language.

    Example:
        build_profile(canonical["profile"], policy["profile"], "en")
    """
    profile = require_mapping(canonical_profile.get("profile"), "profile.yaml.profile")
    policy = require_mapping(policy_value, "default_portfolio.profile")
    show = require_mapping(policy.get("show"), "default_portfolio.profile.show")
    contact = require_mapping(profile.get("contact"), "profile.yaml.profile.contact")
    links = require_mapping(profile.get("links"), "profile.yaml.profile.links")
    return {
        "name": require_string(profile.get("name"), "profile.yaml.profile.name"),
        "display_name": require_string(
            policy.get("display_name"), "default_portfolio.profile.display_name"
        ),
        "title": localized_string(profile.get("title"), language, "profile.yaml.profile.title"),
        "summary": localized_string(
            profile.get("summary"), language, "profile.yaml.profile.summary"
        ),
        "location": optional_string(profile.get("location"), "profile.yaml.profile.location"),
        "contact": profile_contact(contact),
        "links": profile_links(links),
        "show": profile_visibility(show),
    }


def skill_inventory(canonical_profile: dict[str, object]) -> set[str]:
    groups = require_mapping(canonical_profile.get("skills"), "profile.yaml.skills")
    inventory: set[str] = set()
    for group_name, group_value in groups.items():
        group = require_string(group_name, "profile.yaml.skills group name")
        inventory.update(string_list(group_value, f"profile.yaml.skills.{group}"))
    return inventory


def build_skills(canonical_profile: dict[str, object], policy_value: object) -> list[str]:
    inventory = skill_inventory(canonical_profile)
    policy = require_mapping(policy_value, "default_portfolio.skills")
    selected = unique_string_list(policy.get("include"), "default_portfolio.skills.include")
    unknown = [skill for skill in selected if skill not in inventory]
    if unknown:
        raise PortfolioDataError(
            "default_portfolio.skills.include references unknown canonical "
            f"skills: {', '.join(unknown)}"
        )
    return selected


def education_entry(
    record: dict[str, object], index: int, language: str
) -> dict[str, object]:
    path = f"selected education[{index}]"
    return {
        "id": require_string(record.get("id"), f"{path}.id"),
        "institution": require_string(record.get("institution"), f"{path}.institution"),
        "institution_short": optional_string(
            record.get("institution_short"), f"{path}.institution_short"
        ),
        "degree": localized_string(record.get("degree"), language, f"{path}.degree"),
        "field": localized_string(record.get("field"), language, f"{path}.field"),
        "level": optional_string(record.get("level"), f"{path}.level"),
        "start_date": require_string(record.get("start_date"), f"{path}.start_date"),
        "end_date": optional_string(record.get("end_date"), f"{path}.end_date"),
        "location": optional_string(record.get("location"), f"{path}.location"),
        "description": localized_string(
            record.get("description"), language, f"{path}.description"
        ),
        "topics": string_list(record.get("topics"), f"{path}.topics"),
    }


def build_education(
    canonical_education: dict[str, object], policy_value: object, language: str
) -> list[dict[str, object]]:
    records = records_by_id(canonical_education.get("education"), "education.yaml.education")
    policy = require_mapping(policy_value, "default_portfolio.education")
    selected = select_records(
        records, policy.get("include"), "default_portfolio.education.include"
    )
    return [
        education_entry(record, index, language) for index, record in enumerate(selected)
    ]


def certification_entry(record: dict[str, object], index: int) -> dict[str, object]:
    path = f"selected certifications[{index}]"
    return {
        "id": require_string(record.get("id"), f"{path}.id"),
        "name": require_string(record.get("name"), f"{path}.name"),
        "issuer": require_string(record.get("issuer"), f"{path}.issuer"),
        "level": optional_string(record.get("level"), f"{path}.level"),
        "issue_date": optional_string(record.get("issue_date"), f"{path}.issue_date"),
        "expiration_date": optional_string(
            record.get("expiration_date"), f"{path}.expiration_date"
        ),
        "credential_id": optional_string(
            record.get("credential_id"), f"{path}.credential_id"
        ),
        "credential_url": optional_string(
            record.get("credential_url"), f"{path}.credential_url"
        ),
    }


def build_certifications(
    canonical_certifications: dict[str, object], policy_value: object
) -> list[dict[str, object]]:
    records = records_by_id(
        canonical_certifications.get("certifications"), "certifications.yaml.certifications"
    )
    policy = require_mapping(policy_value, "default_portfolio.certifications")
    selected = select_records(
        records, policy.get("include"), "default_portfolio.certifications.include"
    )
    return [
        certification_entry(record, index) for index, record in enumerate(selected)
    ]


def build_public_resume(policy_value: object, language: str) -> str:
    policy = require_mapping(policy_value, "default_portfolio.public_resume")
    path = require_string(policy.get(language), f"default_portfolio.public_resume.{language}")
    if not path.startswith("assets/doc/") or "/" in path[len("assets/doc/") :]:
        raise PortfolioDataError(
            f"default_portfolio.public_resume.{language} is {path!r}; "
            "expected a file directly under assets/doc/"
        )
    if Path(path).suffix.lower() != ".pdf":
        raise PortfolioDataError(
            f"default_portfolio.public_resume.{language} is {path!r}; expected a PDF"
        )
    resolved = validated_repo_file(
        path, f"default_portfolio.public_resume.{language}", nullable=False
    )
    return require_string(resolved, f"default_portfolio.public_resume.{language}")


def build_context(
    canonical: dict[str, dict[str, object]],
    config: dict[str, object],
    language: str,
    warnings: list[str],
) -> dict[str, object]:
    """Assemble the public portfolio context for one language.

    Example:
        build_context(canonical, config, "en", warnings)
    """
    policy = require_mapping(config.get("default_portfolio"), "default_portfolio")
    return {
        "language": language,
        "profile": build_profile(canonical["profile"], policy.get("profile"), language),
        "skills": build_skills(canonical["profile"], policy.get("skills")),
        "education": build_education(canonical["education"], policy.get("education"), language),
        "certifications": build_certifications(
            canonical["certifications"], policy.get("certifications")
        ),
        "projects": build_projects(
            canonical["projects"], policy.get("projects"), language, warnings
        ),
        "public_resume": build_public_resume(policy.get("public_resume"), language),
    }


def load_schema() -> dict[str, object]:
    try:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise PortfolioDataError(f"invalid JSON schema in {SCHEMA_PATH}: {error}") from error
    except OSError as error:
        raise PortfolioDataError(f"could not read {SCHEMA_PATH}: {error}") from error
    return require_mapping(schema, str(SCHEMA_PATH))


def schema_error_details(errors: list[object]) -> str:
    details = []
    for error in errors:
        location = ".".join(str(part) for part in error.absolute_path) or "$"
        details.append(f"{location}: {error.message}")
    return "; ".join(details)


def validate_context(context: dict[str, object], schema: dict[str, object]) -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except Exception as error:
        raise PortfolioDataError(f"invalid portfolio context schema: {error}") from error
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(context), key=lambda error: list(error.path))
    if errors:
        raise PortfolioDataError(
            "portfolio context failed schema validation: " + schema_error_details(errors)
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a public portfolio context from canonical career YAML."
    )
    parser.add_argument("--lang", required=True, choices=("en", "pt"), help="context language")
    parser.add_argument(
        "--output",
        type=Path,
        help=(
            "output JSON path (defaults to generated/portfolio/"
            "portfolio-context-<lang>.json)"
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output = args.output or (DEFAULT_OUTPUT_DIR / f"portfolio-context-{args.lang}.json")
    if not output.is_absolute():
        output = Path.cwd() / output
    try:
        warnings: list[str] = []
        context = build_context(
            load_canonical_data(), load_yaml(CONFIG_PATH), args.lang, warnings
        )
        validate_context(context, load_schema())
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(context, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except (PortfolioDataError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    print(f"Portfolio context written to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
