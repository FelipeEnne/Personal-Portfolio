"""Normalize job-description text and match it to canonical skills."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from resume.scripts.context import build_context as base
from resume.scripts.job.vocabulary import (
    COMPANY_LABELS,
    EVIDENCE_LEVEL_RANK,
    JOB_TITLE_TERMS,
    KEYWORD_ALIASES,
    MAX_INFERRED_TITLE_CHARS,
    MIN_TOKEN_LENGTH,
    SECTION_BOUNDARIES,
    SECTION_HEADINGS,
    STOP_WORDS,
    TECHNOLOGY_ALIASES,
    TITLE_LABELS,
    JobContextError,
)


SKILL_EVIDENCE_SOURCES = (
    ("professional", "experiences", "experiences", ("technologies",)),
    ("project", "projects", "projects", ("technologies", "concepts")),
    ("education", "education", "education", ("topics",)),
    ("study", "certifications", "certifications", ("skills",)),
)


def fold(value: str) -> str:
    """Lowercase text and strip accents so aliases match across languages.

    Example:
        fold("São Paulo")
    """
    normalized = unicodedata.normalize("NFKD", value)
    without_marks = "".join(
        char for char in normalized if not unicodedata.combining(char)
    )
    return without_marks.lower()


def slugify(value: str) -> str:
    """Turn a job filename into a directory slug.

    Example:
        slugify("Vaga Backend")
    """
    slug = re.sub(r"[^a-z0-9]+", "-", fold(value)).strip("-")
    if not slug:
        raise JobContextError(
            f"job filename {value!r} produced an empty slug; expected letters or digits"
        )
    return slug


def phrase_pattern(phrase: str) -> re.Pattern[str]:
    escaped = re.escape(fold(phrase)).replace(r"\ ", r"\s+")
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])")


def phrase_position(text: str, phrase: str) -> int | None:
    match = phrase_pattern(phrase).search(fold(text))
    return match.start() if match else None


def text_tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9+#.]+", fold(text))
        if len(token) >= MIN_TOKEN_LENGTH and token not in STOP_WORDS
    }


def skill_inventory(groups: dict[str, list[str]]) -> list[str]:
    return [skill for values in groups.values() for skill in values]


def section_text(analysis: dict[str, object]) -> str:
    responsibilities = analysis.get("responsibilities", [])
    required = analysis.get("required", [])
    preferred = analysis.get("preferred", [])
    if not all(isinstance(values, list) for values in (responsibilities, required, preferred)):
        raise JobContextError(
            "analysis sections must be arrays of strings"
        )
    return " ".join((*responsibilities, *required, *preferred))


def canonical_skill_groups(profile_file: dict[str, object]) -> dict[str, list[str]]:
    groups = base.require_mapping(profile_file.get("skills"), "profile.yaml.skills")
    return {
        str(group): base.string_list(values, f"profile.yaml.skills.{group}")
        for group, values in groups.items()
    }


def alias_phrases(skill: str) -> tuple[str, ...]:
    return (skill, *TECHNOLOGY_ALIASES.get(skill, ()))


def skill_match_position(
    text: str, skill: str, inventory_index: int
) -> tuple[int, int, str] | None:
    matches = [
        position
        for phrase in alias_phrases(skill)
        if (position := phrase_position(text, phrase)) is not None
    ]
    if not matches:
        return None
    return (min(matches), inventory_index, skill)


def match_skills(text: str, groups: dict[str, list[str]]) -> list[str]:
    """Return canonical skills in the order they first appear in the job text.

    Example:
        match_skills("Python and SQL", {"languages": ["Python", "SQL"]})
    """
    positions = []
    inventory_index = 0
    for skills in groups.values():
        for skill in skills:
            found = skill_match_position(text, skill, inventory_index)
            if found is not None:
                positions.append(found)
            inventory_index += 1
    return [skill for _, _, skill in sorted(positions)]


def alias_matches(term: str, skill: str) -> bool:
    folded = fold(term)
    if folded == fold(skill):
        return True
    return any(folded == fold(alias) for alias in TECHNOLOGY_ALIASES.get(skill, ()))


@lru_cache(maxsize=32)
def _canonical_spellings(inventory: tuple[str, ...]) -> dict[str, str]:
    # Evidence classification repeatedly resolves terms against the same inventory.
    spellings: dict[str, str] = {}
    for skill in inventory:
        for spelling in alias_phrases(skill):
            spellings.setdefault(fold(spelling), skill)
    return spellings


def canonicalize_term(term: str, inventory: list[str]) -> str | None:
    """Resolve spelling and aliases in inventory order, such as 'NodeJS' to 'Node.js'."""
    return _canonical_spellings(tuple(inventory)).get(fold(term))


def record_skill_values(record: dict[str, object], fields: tuple[str, ...]) -> list[str]:
    result = []
    for field in fields:
        values = record.get(field, [])
        if isinstance(values, list):
            result.extend(value for value in values if isinstance(value, str))
    return result


def canonical_terms(
    record: dict[str, object], inventory: list[str], fields: tuple[str, ...]
) -> set[str]:
    return {
        canonical
        for value in record_skill_values(record, fields)
        if (canonical := canonicalize_term(value, inventory)) is not None
    }


def record_ids_for_skill(
    records: list[object],
    fields: tuple[str, ...],
    skill: str,
    inventory: list[str],
) -> list[str]:
    result = []
    for record in records:
        mapping = base.require_mapping(record, f"{fields}[]")
        if any(
            canonicalize_term(value, inventory) == skill
            for value in record_skill_values(mapping, fields)
        ):
            result.append(base.require_string(mapping.get("id"), f"{fields}[].id"))
    return result


def evidence_source_ids(
    canonical: dict[str, dict[str, object]],
    file_key: str,
    list_key: str,
    fields: tuple[str, ...],
    skill: str,
    inventory: list[str],
) -> list[str]:
    records = base.require_list(canonical[file_key].get(list_key), list_key)
    return record_ids_for_skill(records, fields, skill, inventory)


def skill_evidence(
    skill: str,
    canonical: dict[str, dict[str, object]],
    inventory: list[str],
) -> dict[str, object]:
    """Pick the strongest evidence level that actually lists the skill.

    Example:
        skill_evidence("Python", canonical, ["Python"])
    """
    for level, file_key, list_key, fields in SKILL_EVIDENCE_SOURCES:
        source_ids = evidence_source_ids(
            canonical, file_key, list_key, fields, skill, inventory
        )
        if source_ids:
            return {"skill": skill, "level": level, "source_ids": source_ids}
    return {"skill": skill, "level": "profile", "source_ids": []}


def parse_labeled_value(line: str, labels: tuple[str, ...]) -> str | None:
    for label in labels:
        match = re.match(rf"^{re.escape(label)}\s*:\s*(.+)$", line, re.IGNORECASE)
        if match:
            return match.group(1).strip() or None
    return None


def clean_list_item(line: str) -> str:
    return re.sub(r"^(?:[-*•]|\d+[.)])\s*", "", line.strip()).strip()


def normalized_heading(line: str) -> str:
    without_markup = re.sub(r"^[\s>#]+", "", line).strip()
    return fold(without_markup.rstrip(":").strip())


def inferred_leading_title(lines: list[str]) -> str | None:
    if not lines:
        return None
    candidate = clean_list_item(lines[0])
    if ":" in candidate or len(candidate) > MAX_INFERRED_TITLE_CHARS:
        return None
    if any(term in fold(candidate) for term in JOB_TITLE_TERMS):
        return candidate
    return None


def requirement_key(value: str) -> str:
    compact = re.sub(r"[^a-z0-9/+.-]+", " ", fold(value).strip()).strip()
    if compact in {"back-end", "backend", "back end"}:
        return "backend"
    if compact in {"rest", "rest api", "rest apis", "restful", "restful api"}:
        return "rest-apis"
    return compact


def deduplicate_requirements(values: list[str]) -> list[str]:
    result = []
    seen: set[str] = set()
    for value in values:
        key = requirement_key(value)
        if key and key not in seen:
            result.append(value)
            seen.add(key)
    return result


def section_name(line: str) -> str | None:
    heading_name = normalized_heading(line)
    for name, aliases in SECTION_HEADINGS.items():
        if heading_name in {fold(alias) for alias in aliases}:
            return name
    return None


def is_section_boundary(line: str) -> bool:
    return normalized_heading(line) in {fold(value) for value in SECTION_BOUNDARIES}


def append_section_item(
    sections: dict[str, list[str]], current_section: str | None, line: str
) -> None:
    bucket = current_section or "unclassified"
    if bucket not in sections:
        return
    if parse_labeled_value(line, (*TITLE_LABELS, *COMPANY_LABELS)):
        return
    item = (
        re.sub(r"^(?:[-*]|\d+[.)])\s+|^•\s*", "", line).strip()
        if "unclassified" in sections
        else clean_list_item(line)
    )
    if item:
        sections[bucket].append(item)


def apply_job_line(
    title: str | None,
    company: str | None,
    sections: dict[str, list[str]],
    current_section: str | None,
    line: str,
) -> tuple[str | None, str | None, str | None]:
    title = title or parse_labeled_value(line, TITLE_LABELS)
    company = company or parse_labeled_value(line, COMPANY_LABELS)
    heading = section_name(line)
    if heading:
        return title, company, heading
    if is_section_boundary(line):
        return title, company, None
    append_section_item(sections, current_section, line)
    return title, company, current_section


def empty_sections() -> dict[str, list[str]]:
    return {"responsibilities": [], "required": [], "preferred": []}


def parse_job_sections(
    text: str, *, preserve_requirements: bool = False,
) -> tuple[str | None, str | None, dict[str, list[str]]]:
    """Read EN/PT posting sections. Use preserve_requirements=True for review lines."""
    nonempty = [line.strip() for line in text.splitlines() if line.strip()]
    title = inferred_leading_title(nonempty)
    company = None
    sections = empty_sections()
    if preserve_requirements:
        sections["unclassified"] = []
    current_section = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        title, company, current_section = apply_job_line(
            title, company, sections, current_section, line
        )
    if preserve_requirements:
        return title, company, sections
    deduped = {
        name: deduplicate_requirements(values) for name, values in sections.items()
    }
    return title, company, deduped


def matched_keywords(text: str) -> list[str]:
    return [
        keyword
        for keyword, aliases in KEYWORD_ALIASES.items()
        if any(phrase_position(text, alias) is not None for alias in aliases)
    ]


def order_skill_evidence(
    evidence: list[dict[str, object]],
) -> list[dict[str, object]]:
    positions = {
        str(item["skill"]): index for index, item in enumerate(evidence)
    }
    return sorted(
        evidence,
        key=lambda item: (
            EVIDENCE_LEVEL_RANK[str(item["level"])],
            positions[str(item["skill"])],
        ),
    )


def analyze_job(
    text: str,
    source_file: str,
    slug: str,
    groups: dict[str, list[str]],
    canonical: dict[str, dict[str, object]],
) -> dict[str, object]:
    """Extract title, sections, and canonical skills from a job description.

    Example:
        analyze_job(text, "jobs/vaga.txt", "vaga", groups, canonical)
    """
    title, company, sections = parse_job_sections(text)
    inventory = skill_inventory(groups)
    evidence = order_skill_evidence(
        [
            skill_evidence(skill, canonical, inventory)
            for skill in match_skills(text, groups)
        ]
    )
    return analysis_record(source_file, slug, company, title, sections, evidence, text)


def analysis_record(
    source_file: str,
    slug: str,
    company: str | None,
    title: str | None,
    sections: dict[str, list[str]],
    evidence: list[dict[str, object]],
    text: str,
) -> dict[str, object]:
    return {
        "source_file": source_file,
        "slug": slug,
        "company": company,
        "title": title,
        "matched_skills": [item["skill"] for item in evidence],
        "matched_skill_evidence": evidence,
        "responsibilities": sections["responsibilities"],
        "required": sections["required"],
        "preferred": sections["preferred"],
        "keywords": matched_keywords(text),
    }
