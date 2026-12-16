"""Canonical skill visibility and posting requirement observations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from resume.scripts.job.phrases import (
    match_skills,
    parse_job_sections,
    section_name,
    skill_evidence,
    skill_inventory,
)


@dataclass(frozen=True)
class SkillEvidence:
    """Skill-level evidence from the existing canonical classifier."""

    skill: str
    level: str
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class Requirement:
    """A posting line and its recognized canonical terms. Text is untrusted."""

    id: str
    text: str
    skills: tuple[str, ...]


@dataclass(frozen=True)
class RequirementGroup:
    """Requirements of one kind and unique recognized canonical skills."""

    recognized: tuple[Requirement, ...]
    unresolved: tuple[Requirement, ...]

    def skills(self) -> set[str]:
        """Collect unique recognized skills, for example {'GraphQL'}."""
        return {skill for item in self.recognized for skill in item.skills}


@dataclass(frozen=True)
class JobRequirements:
    """Required and preferred coverage inputs plus unclassified posting text."""

    required: RequirementGroup
    preferred: RequirementGroup
    unclassified: tuple[Requirement, ...]
    has_requirement_sections: bool


def classify_inventory(
    groups: dict[str, list[str]], canonical: dict[str, dict[str, object]],
) -> tuple[SkillEvidence, ...]:
    """Classify each canonical skill using career records, such as project Databricks."""
    inventory = list(dict.fromkeys(skill_inventory(groups)))
    rows = (skill_evidence(skill, canonical, inventory) for skill in inventory)
    return tuple(
        SkillEvidence(str(row["skill"]), str(row["level"]), tuple(cast(list[str], row["source_ids"])))
        for row in rows
    )


def _requirements(
    lines: list[str], kind: str, groups: dict[str, list[str]],
) -> RequirementGroup:
    rows = tuple(
        Requirement(f"{kind}-{index}", line, tuple(dict.fromkeys(match_skills(line, groups))))
        for index, line in enumerate(lines, 1)
    )
    return RequirementGroup(
        tuple(item for item in rows if item.skills),
        tuple(item for item in rows if not item.skills),
    )


def inspect_requirements(text: str, groups: dict[str, list[str]]) -> JobRequirements:
    """Separate recognized and unresolved lines using the bilingual job section parser."""
    _, _, sections = parse_job_sections(text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    has_sections = any(section_name(line) in {"required", "preferred"} for line in lines)
    unclassified = () if has_sections else tuple(
        Requirement(f"unclassified-{index}", line, ())
        for index, line in enumerate(lines, 1)
    )
    return JobRequirements(
        _requirements(sections["required"], "required", groups),
        _requirements(sections["preferred"], "preferred", groups),
        unclassified,
        has_sections,
    )
