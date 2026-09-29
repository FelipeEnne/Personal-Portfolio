#!/usr/bin/env python3
"""Match a job description against canonical career facts.

Scoring weights live here so selection rules stay explicit. Changing a weight
changes which existing facts are emphasized; it must not create new facts.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

try:
    from resume.scripts import build_context as base
except ModuleNotFoundError:  # Direct script execution from resume/scripts/.
    import build_context as base  # type: ignore[no-redef]


MAX_SKILLS = 14
MAX_SUPPORTING_SKILLS = 3
MAX_EXPERIENCES = 6
MAX_PROJECTS = 3
MAX_EDUCATION = 2
MAX_RELEVANT_HIGHLIGHTS = 2
MAX_GENERAL_HIGHLIGHTS = 1
MAX_PROJECT_HIGHLIGHTS = 2

# The directed selector always keeps this many projects. Measured page
# capacity may add one more, up to MAX_PROJECTS.
DIRECTED_PROJECT_COUNT = 2

MIN_TOKEN_LENGTH = 3
MAX_INFERRED_TITLE_CHARS = 120

# One explicit technology match outranks token overlap. Experience overlap is
# capped below this weight, so a score at or above it means a technology hit.
TECHNOLOGY_MATCH_WEIGHT = 100
EXPERIENCE_TOKEN_OVERLAP_CAP = 20
EDUCATION_TOPIC_MATCH_WEIGHT = 100

GENERIC_SKILL_WEIGHT = 10
SUBSTANTIVE_SKILL_WEIGHT = 100
DIRECT_PHRASE_WEIGHT = 40
PROJECT_SIGNAL_WEIGHT = 25
PROJECT_TOKEN_OVERLAP_CAP = 20
COMMODITY_ONLY_PROJECT_SCORE_CAP = 30

HIGHLIGHT_SKILL_WEIGHT = 100
HIGHLIGHT_KEYWORD_WEIGHT = 30
HIGHLIGHT_TOKEN_OVERLAP_CAP = 10

# Absolute and relative gates for the optional third directed project.
# Kept separate from FEATURED_PROJECT_BOOST, which only adjusts rank.
THIRD_PROJECT_MIN_SCORE = 80
THIRD_PROJECT_SCORE_RATIO = 0.6

EVIDENCE_LEVEL_RANK = {
    "professional": 1,
    "project": 2,
    "education": 3,
    "study": 4,
    "profile": 5,
}

# Presentation-only matching aliases. Canonical labels remain unchanged.
TECHNOLOGY_ALIASES = {
    "JavaScript": ("JS",),
    "TypeScript": ("TS",),
    "Node.js": ("Node", "NodeJS", "Node JS"),
    "PostgreSQL": ("Postgres", "Postgre SQL"),
    "Apache Spark": ("Spark",),
    "REST APIs": ("REST", "REST API", "RESTful", "RESTful API", "RESTful APIs"),
    "Databricks": ("DataBricks",),
    "HTML5": ("HTML",),
    "CSS3": ("CSS",),
    "pytest": ("automated testing", "automated tests", "testes automatizados"),
    "GitHub Actions": (
        "CI/CD", "continuous integration", "continuous delivery",
        "integração contínua", "entrega contínua",
    ),
}

KEYWORD_ALIASES = {
    "API integrations": (
        "api", "apis", "rest api", "restful", "api integration",
        "api integrations", "integrações de api",
    ),
    "automation": ("automation", "automação", "automations", "automações"),
    "backend": ("backend", "back-end"),
    "data engineering": ("data engineering", "engenharia de dados"),
    "data pipelines": ("data pipeline", "data pipelines", "pipelines de dados"),
    "frontend": ("frontend", "front-end"),
    "production support": ("production support", "suporte à produção"),
    "testing": ("testing", "tests", "testes"),
    "CI/CD": (
        "CI/CD", "continuous integration", "continuous delivery",
        "integração contínua", "entrega contínua",
    ),
}

SECTION_HEADINGS = {
    "responsibilities": {
        "responsibilities", "responsibility", "responsabilidades",
        "what you will do", "atividades",
    },
    "required": {
        "requirements", "required", "mandatory requirements", "requisitos",
        "requisitos obrigatórios", "qualifications", "habilidades",
    },
    "preferred": {
        "preferred", "nice to have", "desired", "desejável", "desejáveis",
        "diferenciais", "valorizado",
    },
}

SECTION_BOUNDARIES = {
    "about the job", "descrição", "description", "pacote de benefícios",
    "benefícios", "benefits", "informações importantes", "important information",
    "por que você deve vir pra cá", "why join us",
}

JOB_TITLE_TERMS = (
    "developer", "desenvolvedor", "engenheiro de software", "software engineer",
    "data engineer", "engenheiro de dados", "data analyst", "analista de dados",
)

# Commodity skills confirm a web project but must not decide its rank.
# HTML/CSS sit with Git: a learning app that lists them alongside React
# should not outrank a featured project that matches the job's core stack.
GENERIC_PROJECT_SKILLS = {"Git", "GitHub", "HTML5", "CSS3"}
FEATURED_PROJECT_BOOST = 80

PROJECT_SIGNAL_BOOSTS = {
    "github-activity-lakehouse": (
        "Python", "Docker", "automated testing", "testes automatizados",
        "CI/CD", "continuous integration", "GitHub Actions",
    ),
    "audiobook-production-automation": (
        "Python", "API", "APIs", "backend", "back-end", "FastAPI",
    ),
}

STOP_WORDS = {
    "about", "after", "also", "and", "com", "como", "das", "dos", "for",
    "from", "have", "para", "that", "the", "this", "uma", "using", "with",
    "you", "your", "mais", "pela", "pelo", "ser", "will",
}

SUPPORT_GROUPS_BY_KEYWORD = {
    "backend": {"testing", "devops", "integrations"},
    "API integrations": {"testing", "devops", "integrations"},
    "data engineering": {"data_engineering", "data_visualization", "testing", "devops"},
    "data pipelines": {"data_engineering", "data_visualization", "testing", "devops"},
    "frontend": {"frontend", "testing", "devops"},
}
BASE_SUPPORT_GROUPS = {"languages", "backend", "databases"}


class JobContextError(ValueError):
    """Raised when a safe job-specific context cannot be built."""


def fold(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    without_marks = "".join(
        char for char in normalized if not unicodedata.combining(char)
    )
    return without_marks.lower()


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", fold(value)).strip("-")
    if not slug:
        raise JobContextError("job filename must produce a non-empty slug")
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


def section_text(analysis: dict[str, Any]) -> str:
    return " ".join((
        *analysis.get("responsibilities", []),
        *analysis.get("required", []),
        *analysis.get("preferred", []),
    ))


def canonical_skill_groups(profile_file: dict[str, Any]) -> dict[str, list[str]]:
    groups = base.require_mapping(profile_file.get("skills"), "profile.yaml.skills")
    return {
        group: base.string_list(values, f"profile.yaml.skills.{group}")
        for group, values in groups.items()
    }


def alias_phrases(skill: str) -> tuple[str, ...]:
    return (skill, *TECHNOLOGY_ALIASES.get(skill, ()))


def match_skills(text: str, groups: dict[str, list[str]]) -> list[str]:
    positions = []
    inventory_index = 0
    for skills in groups.values():
        for skill in skills:
            matches = [
                position
                for phrase in alias_phrases(skill)
                if (position := phrase_position(text, phrase)) is not None
            ]
            if matches:
                positions.append((min(matches), inventory_index, skill))
            inventory_index += 1
    return [skill for _, _, skill in sorted(positions)]


def canonicalize_term(term: str, inventory: list[str]) -> str | None:
    for skill in inventory:
        if fold(term) == fold(skill):
            return skill
        if any(
            fold(term) == fold(alias)
            for alias in TECHNOLOGY_ALIASES.get(skill, ())
        ):
            return skill
    return None


def record_skill_values(record: dict[str, Any], fields: tuple[str, ...]) -> list[str]:
    result = []
    for field in fields:
        values = record.get(field, [])
        if isinstance(values, list):
            result.extend(value for value in values if isinstance(value, str))
    return result


def canonical_terms(
    record: dict[str, Any], inventory: list[str], fields: tuple[str, ...]
) -> set[str]:
    return {
        canonical
        for value in record_skill_values(record, fields)
        if (canonical := canonicalize_term(value, inventory)) is not None
    }


def record_ids_for_skill(
    records: list[dict[str, Any]],
    fields: tuple[str, ...],
    skill: str,
    inventory: list[str],
) -> list[str]:
    result = []
    for record in records:
        if any(
            canonicalize_term(value, inventory) == skill
            for value in record_skill_values(record, fields)
        ):
            result.append(base.require_string(record.get("id"), f"{fields}[].id"))
    return result


def skill_evidence(
    skill: str,
    canonical: dict[str, dict[str, Any]],
    inventory: list[str],
) -> dict[str, Any]:
    sources = (
        (
            "professional",
            record_ids_for_skill(
                base.require_list(
                    canonical["experiences"].get("experiences"), "experiences"
                ),
                ("technologies",),
                skill,
                inventory,
            ),
        ),
        (
            "project",
            record_ids_for_skill(
                base.require_list(canonical["projects"].get("projects"), "projects"),
                ("technologies", "concepts"),
                skill,
                inventory,
            ),
        ),
        (
            "education",
            record_ids_for_skill(
                base.require_list(
                    canonical["education"].get("education"), "education"
                ),
                ("topics",),
                skill,
                inventory,
            ),
        ),
        (
            "study",
            record_ids_for_skill(
                base.require_list(
                    canonical["certifications"].get("certifications"),
                    "certifications",
                ),
                ("skills",),
                skill,
                inventory,
            ),
        ),
    )
    for level, source_ids in sources:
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
    normalized = fold(candidate)
    if any(term in normalized for term in JOB_TITLE_TERMS):
        return candidate
    return None


def requirement_key(value: str) -> str:
    normalized = fold(value).strip()
    compact = re.sub(r"[^a-z0-9/+.-]+", " ", normalized).strip()
    if compact in {"back-end", "backend", "back end"}:
        return "backend"
    if compact in {"rest", "rest api", "rest apis", "restful", "restful api"}:
        return "rest-apis"
    return compact


def deduplicate_requirements(values: list[str]) -> list[str]:
    result = []
    seen = set()
    for value in values:
        key = requirement_key(value)
        if key and key not in seen:
            result.append(value)
            seen.add(key)
    return result


def analyze_job(
    text: str,
    source_file: str,
    slug: str,
    groups: dict[str, list[str]],
    canonical: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    nonempty_lines = [line.strip() for line in text.splitlines() if line.strip()]
    title = inferred_leading_title(nonempty_lines)
    company = None
    sections: dict[str, list[str]] = {
        "responsibilities": [], "required": [], "preferred": []
    }
    current_section = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        title = title or parse_labeled_value(line, ("Title", "Job title", "Cargo"))
        company = company or parse_labeled_value(line, ("Company", "Empresa"))
        heading_name = normalized_heading(line)
        heading = next(
            (
                name
                for name, aliases in SECTION_HEADINGS.items()
                if heading_name in {fold(alias) for alias in aliases}
            ),
            None,
        )
        if heading:
            current_section = heading
            continue
        if heading_name in {fold(value) for value in SECTION_BOUNDARIES}:
            current_section = None
            continue
        if current_section and not parse_labeled_value(
            line, ("Title", "Job title", "Cargo", "Company", "Empresa")
        ):
            item = clean_list_item(line)
            if item:
                sections[current_section].append(item)

    sections = {
        name: deduplicate_requirements(values)
        for name, values in sections.items()
    }

    matched = match_skills(text, groups)
    inventory = skill_inventory(groups)
    evidence = [skill_evidence(skill, canonical, inventory) for skill in matched]
    job_positions = {skill: index for index, skill in enumerate(matched)}
    evidence.sort(
        key=lambda item: (
            EVIDENCE_LEVEL_RANK[item["level"]], job_positions[item["skill"]]
        )
    )
    matched = [item["skill"] for item in evidence]

    keywords = []
    for keyword, aliases in KEYWORD_ALIASES.items():
        if any(phrase_position(text, alias) is not None for alias in aliases):
            keywords.append(keyword)

    return {
        "source_file": source_file,
        "slug": slug,
        "company": company,
        "title": title,
        "matched_skills": matched,
        "matched_skill_evidence": evidence,
        "responsibilities": sections["responsibilities"],
        "required": sections["required"],
        "preferred": sections["preferred"],
        "keywords": keywords,
    }


def localized_record_text(record: dict[str, Any]) -> str:
    values = []
    for field in ("description", "highlights"):
        value = record.get(field)
        if isinstance(value, dict):
            for localized in value.values():
                if isinstance(localized, str):
                    values.append(localized)
                elif isinstance(localized, list):
                    values.extend(item for item in localized if isinstance(item, str))
    return " ".join(values)


def relevance_score(
    record: dict[str, Any],
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
) -> int:
    record_skills = canonical_terms(record, inventory, ("technologies", "concepts"))
    technology_matches = len(matched & record_skills)
    overlap = len(text_tokens(localized_record_text(record)) & job_tokens)
    return (
        technology_matches * TECHNOLOGY_MATCH_WEIGHT
        + min(overlap, EXPERIENCE_TOKEN_OVERLAP_CAP)
    )


def experience_is_highly_relevant(score: int) -> bool:
    return score >= TECHNOLOGY_MATCH_WEIGHT


def select_experiences(
    records: list[dict[str, Any]],
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
) -> list[dict[str, Any]]:
    scored = [
        (relevance_score(record, matched, job_tokens, inventory), index, record)
        for index, record in enumerate(records)
    ]
    chosen = sorted(scored, key=lambda item: (-item[0], item[1]))[:MAX_EXPERIENCES]
    return [record for _, _, record in sorted(chosen, key=lambda item: item[1])]


def score_project(
    record: dict[str, Any],
    index: int,
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
    job_text: str,
) -> tuple[int, bool, int, dict[str, Any]]:
    """Rank one project for a job.

    Substantive technology matches dominate. HTML, CSS, Git and GitHub are
    weak evidence. A featured project with a real technology match receives
    a fixed boost so a learning app that lists many commodity skills cannot
    outrank it.
    """
    record_values = record_skill_values(record, ("technologies", "concepts"))
    record_skills = canonical_terms(record, inventory, ("technologies", "concepts"))
    matched_record_skills = matched & record_skills
    skill_score = sum(
        GENERIC_SKILL_WEIGHT if skill in GENERIC_PROJECT_SKILLS else SUBSTANTIVE_SKILL_WEIGHT
        for skill in matched_record_skills
    )
    direct_score = sum(
        DIRECT_PHRASE_WEIGHT
        for value in record_values
        if canonicalize_term(value, inventory) is None
        and phrase_position(job_text, value) is not None
    )
    overlap = len(text_tokens(localized_record_text(record)) & job_tokens)
    signals = PROJECT_SIGNAL_BOOSTS.get(record.get("id"), ())
    signal_score = sum(
        PROJECT_SIGNAL_WEIGHT
        for signal in signals
        if phrase_position(job_text, signal) is not None
    )
    score = skill_score + direct_score + min(overlap, PROJECT_TOKEN_OVERLAP_CAP) + signal_score
    if matched_record_skills and matched_record_skills <= GENERIC_PROJECT_SKILLS:
        score = min(score, COMMODITY_ONLY_PROJECT_SCORE_CAP)
    featured = bool(record.get("featured"))
    substantive = matched_record_skills - GENERIC_PROJECT_SKILLS
    if featured and substantive:
        score += FEATURED_PROJECT_BOOST
    return (score, featured, index, record)


def qualifies_as_third_project(score: int, leading_score: int) -> bool:
    return (
        score >= THIRD_PROJECT_MIN_SCORE
        and score >= leading_score * THIRD_PROJECT_SCORE_RATIO
    )


def select_projects(
    records: list[dict[str, Any]],
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
    job_text: str,
) -> list[dict[str, Any]]:
    scored = [
        score_project(record, index, matched, job_tokens, inventory, job_text)
        for index, record in enumerate(records)
    ]
    scored.sort(key=lambda item: (-item[0], -int(item[1]), item[2]))
    selected = scored[: min(DIRECTED_PROJECT_COUNT, len(scored))]
    if len(scored) > DIRECTED_PROJECT_COUNT:
        third = scored[DIRECTED_PROJECT_COUNT]
        if qualifies_as_third_project(third[0], scored[0][0]):
            selected.append(third)
    return [record for _, _, _, record in selected[:MAX_PROJECTS]]


def select_education(
    records: list[dict[str, Any]], matched: set[str], job_tokens: set[str]
) -> list[dict[str, Any]]:
    scored = []
    for index, record in enumerate(records):
        topic_matches = len(
            matched.intersection(
                value for value in record.get("topics", []) if isinstance(value, str)
            )
        )
        overlap = len(text_tokens(localized_record_text(record)) & job_tokens)
        scored.append((topic_matches * EDUCATION_TOPIC_MATCH_WEIGHT + overlap, index, record))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [record for _, _, record in scored[:MAX_EDUCATION]]


def highlight_score(
    highlight: str,
    matched_skills: list[str],
    analysis: dict[str, Any],
    job_tokens: set[str],
) -> int:
    """Score an existing canonical highlight against explicit job signals.

    Technology matches are intentionally dominant.  The remaining token and
    section overlap is only a tie-breaker, so generic language cannot outrank
    a highlight that demonstrates a requested technology.
    """
    score = 0
    for skill in matched_skills:
        if any(phrase_position(highlight, phrase) is not None
               for phrase in alias_phrases(skill)):
            score += HIGHLIGHT_SKILL_WEIGHT

    for keyword in analysis.get("keywords", []):
        aliases = KEYWORD_ALIASES.get(keyword, (keyword,))
        if any(phrase_position(highlight, phrase) is not None for phrase in aliases):
            score += HIGHLIGHT_KEYWORD_WEIGHT

    # Responsibilities/requirements provide useful context, but are weaker
    # evidence than an explicit technology or normalized concept.
    section_tokens = text_tokens(section_text(analysis))
    overlap = len(text_tokens(highlight) & (job_tokens | section_tokens))
    score += min(overlap, HIGHLIGHT_TOKEN_OVERLAP_CAP)
    return score


def rank_highlights(
    highlights: list[str],
    job_tokens: set[str],
    limit: int,
    matched_skills: list[str] | None = None,
    analysis: dict[str, Any] | None = None,
) -> list[str]:
    # Optional arguments preserve the small helper's existing call contract.
    matched_skills = matched_skills or []
    analysis = analysis or {}
    scored = [
        (highlight_score(highlight, matched_skills, analysis, job_tokens), index, highlight)
        for index, highlight in enumerate(highlights)
    ]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [highlight for _, _, highlight in scored[:limit]]


def filter_skill_groups(
    groups: dict[str, list[str]],
    matched_skills: list[str],
    selected_experiences: list[dict[str, Any]],
    keywords: list[str],
) -> list[dict[str, Any]]:
    canonical_order = skill_inventory(groups)
    allowed_support_groups = set(BASE_SUPPORT_GROUPS)
    for keyword in keywords:
        allowed_support_groups.update(SUPPORT_GROUPS_BY_KEYWORD.get(keyword, ()))

    skill_groups = {
        skill: group for group, values in groups.items() for skill in values
    }
    inventory = list(canonical_order)
    frequency = {skill: 0 for skill in canonical_order}
    for experience in selected_experiences:
        for value in record_skill_values(experience, ("technologies",)):
            canonical = canonicalize_term(value, inventory)
            if canonical is not None:
                frequency[canonical] += 1
    inventory_positions = {
        skill: index for index, skill in enumerate(canonical_order)
    }
    supporting = sorted(
        (
            skill
            for skill in canonical_order
            if skill not in matched_skills
            and frequency[skill] > 0
            and skill_groups[skill] in allowed_support_groups
        ),
        key=lambda skill: (-frequency[skill], inventory_positions[skill]),
    )[:MAX_SUPPORTING_SKILLS]
    selected = list(dict.fromkeys((*matched_skills, *supporting)))[:MAX_SKILLS]
    matched_skills = [skill for skill in matched_skills if skill in selected]
    supporting = [skill for skill in supporting if skill in selected]
    result = []
    matched_positions = {skill: index for index, skill in enumerate(matched_skills)}
    ordered_groups = sorted(
        groups.items(),
        key=lambda item: min(
            (
                matched_positions[skill]
                for skill in item[1]
                if skill in matched_positions
            ),
            default=len(matched_skills) + list(groups).index(item[0]),
        ),
    )
    for group, values in ordered_groups:
        items = [skill for skill in matched_skills if skill in values]
        items.extend(skill for skill in values if skill in supporting)
        if items:
            result.append({"id": group, "items": items})
    return result
