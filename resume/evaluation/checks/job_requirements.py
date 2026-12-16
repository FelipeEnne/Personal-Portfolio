"""Describe requirement wording without assigning qualifications."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, cast

from resume.scripts.job.phrases import (
    canonicalize_term,
    fold,
    match_skills,
    parse_job_sections,
    skill_inventory,
)


RequirementSection = Literal["required", "preferred", "responsibilities", "unclassified"]
RequirementForm = Literal["single", "all_of", "any_of", "semantic"]
_SECTIONS: tuple[RequirementSection, ...] = (
    "required", "preferred", "responsibilities", "unclassified",
)
_ALTERNATIVE = re.compile(r"\s+(?:or|ou)\s+", re.IGNORECASE)
_COMPOUND = re.compile(r"\s*,\s*(?:(?:and|e)\s+)?|\s+(?:and|e)\s+", re.IGNORECASE)
_QUALIFIERS = {
    "experience": re.compile(
        r"\b(?:years?|yrs?|anos?|months?|meses|experienc[ei]\w*|production|producao|"
        r"professional|profissional|proficien\w*|fluenc\w*|fluent\w*|avancad\w*|advanced|"
        r"expert\w*|hands[- ]on|demonstrated|proven)\b"
    ),
    "education": re.compile(
        r"\b(?:degree|bachelor\w*|master\w*|bsc|msc|mba|phd|graduac\w*|bacharel\w*|"
        r"mestrado|doutorado|formacao|licenciatura|ensino superior|diploma|academic|academic[oa])\b"
    ),
    "certification": re.compile(
        r"\b(?:certif\w*|credential\w*|credencial|credenciais|licen[cs][ae]\w*)\b"
    ),
    "seniority": re.compile(
        r"\b(?:senior\w*|junior\w*|pleno|staff|principal|lead|lider\w*|sr|jr)\b"
    ),
    "polarity": re.compile(r"\b(?:not|without|no\s+(?:experience|need)|nao|sem|optional|opcional)\b"),
}


@dataclass(frozen=True)
class PostingRequirement:
    """A stable per-posting line with the original wording and recognized terms."""

    id: str
    section: RequirementSection
    wording: str = field(repr=False)
    form: RequirementForm
    qualifiers: tuple[str, ...]
    technologies: tuple[str, ...]
    complete_vocabulary: bool

    @property
    def ats_compatible(self) -> bool:
        """Identify lines whose recognized terms are simple requirements or conjunctions."""
        return self.complete_vocabulary and self.form in ("single", "all_of")


def _literal_skill(wording: str, inventory: list[str]) -> str | None:
    candidate = wording.strip().strip(".;:").strip()
    if candidate.startswith("(") and candidate.endswith(")"):
        candidate = candidate[1:-1].strip()
    return canonicalize_term(candidate, inventory)


def _literal_parts(
    wording: str, inventory: list[str],
) -> tuple[RequirementForm, tuple[str | None, ...]]:
    literal = _literal_skill(wording, inventory)
    if literal is not None:
        return "single", (literal,)
    alternatives = _ALTERNATIVE.split(wording)
    if len(alternatives) > 1:
        return "any_of", tuple(_literal_skill(part, inventory) for part in alternatives)
    compound = _COMPOUND.split(wording)
    if len(compound) > 1:
        return "all_of", tuple(_literal_skill(part, inventory) for part in compound)
    return "semantic", ()


def _describe(
    wording: str, group: RequirementSection, ordinal: int,
    groups: dict[str, list[str]], inventory: list[str],
) -> PostingRequirement:
    normalized = fold(wording)
    qualifiers = tuple(key for key, pattern in _QUALIFIERS.items() if pattern.search(normalized))
    form, parts = _literal_parts(wording, inventory)
    literal = tuple(dict.fromkeys(part for part in parts if part is not None))
    complete = bool(parts) and all(part is not None for part in parts)
    if qualifiers or group in ("responsibilities", "unclassified"):
        form = "semantic"
    technologies = literal if complete else tuple(dict.fromkeys(match_skills(wording, groups)))
    return PostingRequirement(
        f"{group}-{ordinal}", group, wording, form, qualifiers, technologies, complete,
    )


def posting_requirements(text: str, groups: dict[str, list[str]]) -> tuple[PostingRequirement, ...]:
    """Describe each requirement line, preserving alternatives and unknown wording."""
    _, _, sections = parse_job_sections(text, preserve_requirements=True)
    inventory = skill_inventory(groups)
    return tuple(
        _describe(wording, section, index, groups, inventory)
        for section in _SECTIONS
        for index, wording in enumerate(cast(list[str], sections[section]), 1)
    )
