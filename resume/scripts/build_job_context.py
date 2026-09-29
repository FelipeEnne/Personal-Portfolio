#!/usr/bin/env python3
"""Build a deterministic job-specific resume context from canonical career data."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    from jsonschema import Draft202012Validator, RefResolver
except ImportError:  # pragma: no cover - depends on the execution environment
    print(
        "Error: jsonschema is required. Install dependencies with "
        "'python3 -m pip install -r resume/requirements.txt'.",
        file=sys.stderr,
    )
    raise SystemExit(2)

try:
    from resume.scripts import build_context as base
    from resume.scripts import job_matching as matching
except ModuleNotFoundError:  # Direct script execution from resume/scripts/.
    import build_context as base  # type: ignore[no-redef]
    import job_matching as matching  # type: ignore[no-redef]


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
CAREER_DIR = REPOSITORY_ROOT / "career"
JOBS_OUTPUT_DIR = REPOSITORY_ROOT / "generated" / "resumes" / "jobs"
BASE_SCHEMA_PATH = REPOSITORY_ROOT / "resume/schema/resume-context.schema.json"
JOB_SCHEMA_PATH = REPOSITORY_ROOT / "resume/schema/job-resume-context.schema.json"

MAX_JOB_FILE_BYTES = 1_000_000

# Stable names for callers that already import the matcher through this module.
JobContextError = matching.JobContextError
slugify = matching.slugify
rank_highlights = matching.rank_highlights


def build_job_context(
    canonical: dict[str, dict[str, Any]],
    job_text: str,
    source_file: str,
    slug: str,
    language: str,
) -> dict[str, Any]:
    groups = matching.canonical_skill_groups(canonical["profile"])
    inventory = matching.skill_inventory(groups)
    analysis = matching.analyze_job(job_text, source_file, slug, groups, canonical)
    matched = set(analysis["matched_skills"])
    job_tokens = matching.text_tokens(job_text)

    experiences = base.validate_unique_ids(
        base.require_list(canonical["experiences"].get("experiences"), "experiences"),
        "experiences",
    )
    projects = base.validate_unique_ids(
        base.require_list(canonical["projects"].get("projects"), "projects"),
        "projects",
    )
    education = base.validate_unique_ids(
        base.require_list(canonical["education"].get("education"), "education"),
        "education",
    )
    selected_experiences = matching.select_experiences(
        experiences, matched, job_tokens, inventory
    )
    selected_projects = matching.select_projects(
        projects, matched, job_tokens, inventory, job_text
    )
    selected_education = matching.select_education(education, matched, job_tokens)

    policy = {
        "experiences": {
            "include": [record["id"] for record in selected_experiences],
            "exclude": [],
            "max_highlights": {
                record["id"]: max(
                    1, len(record.get("highlights", {}).get(language, []))
                )
                for record in selected_experiences
            },
        },
        "education": {
            "include": [record["id"] for record in selected_education],
            "exclude": [],
        },
        "projects": {
            "include": [record["id"] for record in selected_projects],
            "max_highlights_per_project": max(
                1,
                max(
                    (
                        len(record.get("highlights", {}).get(language, []))
                        for record in selected_projects
                    ),
                    default=1,
                ),
            ),
        },
        "skills": {"include_groups": list(groups), "exclude_groups": []},
        "certifications": {"include_resume_eligible_only": True},
    }
    context = base.build_context(canonical, policy, language)
    context["skills"] = matching.filter_skill_groups(
        groups,
        analysis["matched_skills"],
        selected_experiences,
        analysis["keywords"],
    )

    experience_scores = {
        record["id"]: matching.relevance_score(record, matched, job_tokens, inventory)
        for record in selected_experiences
    }
    for record in context["experiences"]:
        # Only an explicit matched technology makes an experience highly
        # relevant. Generic vocabulary overlap (for example, "data") is not
        # sufficient to spend a second highlight.
        limit = (
            matching.MAX_RELEVANT_HIGHLIGHTS
            if matching.experience_is_highly_relevant(experience_scores[record["id"]])
            else matching.MAX_GENERAL_HIGHLIGHTS
        )
        record["highlights"] = matching.rank_highlights(
            record["highlights"],
            job_tokens,
            limit,
            analysis["matched_skills"],
            analysis,
        )
    for record in context["projects"]:
        record["highlights"] = matching.rank_highlights(
            record["highlights"],
            job_tokens,
            matching.MAX_PROJECT_HIGHLIGHTS,
            analysis["matched_skills"],
            analysis,
        )

    context["job"] = analysis
    return context


def load_schemas() -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        base_schema = json.loads(BASE_SCHEMA_PATH.read_text(encoding="utf-8"))
        job_schema = json.loads(JOB_SCHEMA_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise JobContextError(f"invalid resume JSON schema: {error}") from error
    Draft202012Validator.check_schema(base_schema)
    Draft202012Validator.check_schema(job_schema)
    return base_schema, job_schema


def validate_job_context(context: dict[str, Any]) -> None:
    base_schema, job_schema = load_schemas()
    resolver = RefResolver.from_schema(
        job_schema, store={base_schema["$id"]: base_schema}
    )
    validator = Draft202012Validator(job_schema, resolver=resolver)
    errors = sorted(validator.iter_errors(context), key=lambda error: list(error.path))
    if errors:
        details = []
        for error in errors:
            location = ".".join(str(part) for part in error.absolute_path) or "$"
            details.append(f"{location}: {error.message}")
        raise JobContextError(
            "job resume context failed schema validation: " + "; ".join(details)
        )


def ensure_jobs_output(output: Path, jobs_dir: Path = JOBS_OUTPUT_DIR) -> None:
    try:
        output.resolve().relative_to(jobs_dir.resolve())
    except ValueError as error:
        raise JobContextError(
            f"job-specific context output must stay under {jobs_dir}"
        ) from error


def write_job_context(
    context: dict[str, Any], output: Path, jobs_dir: Path = JOBS_OUTPUT_DIR
) -> None:
    ensure_jobs_output(output, jobs_dir)
    validate_job_context(context)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(context, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def source_display(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPOSITORY_ROOT.resolve()))
    except ValueError:
        return path.name


def read_job_description(job_path: Path) -> str:
    if not job_path.is_file():
        raise JobContextError(f"job description not found: {job_path}")
    if job_path.suffix.lower() != ".txt":
        raise JobContextError("job description must be a .txt file")
    size = job_path.stat().st_size
    if size == 0:
        raise JobContextError("job description is empty")
    if size > MAX_JOB_FILE_BYTES:
        raise JobContextError(f"job description exceeds {MAX_JOB_FILE_BYTES} bytes")
    return job_path.read_text(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a deterministic job-specific resume context."
    )
    parser.add_argument(
        "--job", required=True, type=Path, help="job description text file"
    )
    parser.add_argument("--lang", required=True, choices=("en", "pt"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    job_path = args.job.resolve()
    try:
        job_text = read_job_description(job_path)
        slug = slugify(job_path.stem)
        canonical = base.load_yaml_files(CAREER_DIR)
        context = build_job_context(
            canonical, job_text, source_display(job_path), slug, args.lang
        )
        output = JOBS_OUTPUT_DIR / slug / f"resume-context-{args.lang}.json"
        write_job_context(context, output)
    except (base.CareerDataError, JobContextError, OSError, UnicodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print(f"Job-specific resume context written to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
