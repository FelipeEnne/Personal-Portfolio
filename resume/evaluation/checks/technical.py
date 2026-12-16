"""Trace resume technology mentions to canonical fields without scoring claims."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Literal, TypedDict, cast

from resume.evaluation.checks import ReportObservation
from resume.evaluation.checks.extraction import Extraction
from resume.evaluation.checks.skill_checks import SkillEvidence, classify_inventory
from resume.evaluation.scoring import Assessment, ScoreStatus
from resume.scripts.context.build_context import require_list, validate_unique_ids
from resume.scripts.job.phrases import (
    SKILL_EVIDENCE_SOURCES,
    canonical_skill_groups,
    canonicalize_term,
    match_skills,
    skill_inventory,
)
from resume.scripts.job.vocabulary import TECHNOLOGY_ALIASES


_CRITERIA = ("implementation_detail", "technical_scope")
_CAREER_FILES = {
    "experiences": "career/experience.yaml",
    "projects": "career/projects.yaml",
    "education": "career/education.yaml",
    "certifications": "career/certifications.yaml",
}
# These fields are selected for the rendered main body. Structured technology
# metadata is tracked separately because the renderer may omit it.
_RENDERED_FIELDS = {
    "experiences": ("role", "highlights"),
    "projects": ("name", "description", "highlights"),
    "education": ("degree",),
    "certifications": ("name",),
}
MentionKind = Literal["declared", "selected_metadata", "visible_text"]
RecordKey = tuple[str, str]


class CanonicalReference(TypedDict):
    file: str
    record_id: str | None
    field_path: str


@dataclass(frozen=True)
class TechnologyMention:
    """Resume location and the type of technology mention."""

    location: str
    kind: MentionKind
    record: RecordKey | None = None


@dataclass(frozen=True)
class UnresolvedTerm:
    """An explicit technology field that could not be normalized to career data."""

    location: str
    term: str = field(repr=False)


@dataclass(frozen=True)
class EvidenceLink:
    """Canonical field with separate selected-record and visible-text alignment."""

    level: str
    reference: CanonicalReference
    selected_record: bool
    visible_locations: tuple[str, ...]


@dataclass(frozen=True)
class ResumeTechnology:
    """Career support and resume visibility for one normalized technology."""

    technology: str
    career_level: str
    mentions: tuple[TechnologyMention, ...]
    evidence: tuple[EvidenceLink, ...]
    unlinked_record_mentions: tuple[str, ...]

    @property
    def visible(self) -> bool:
        """Identify visible context wording, including a declared skills entry."""
        return any(item.kind != "selected_metadata" for item in self.mentions)

    @property
    def visible_record_level(self) -> str | None:
        """Return the strongest aligned record level, such as 'project'."""
        return next((item.level for item in self.evidence if item.visible_locations), None)

    @property
    def omitted(self) -> bool:
        """Identify record-backed skills absent from expected visible wording."""
        return self.career_level != "profile" and not self.visible


@dataclass(frozen=True)
class EvidenceDistribution:
    """Counts of distinct technologies linked at a single evidence level."""

    level: str
    career: int
    selected: int
    visible: int


@dataclass(frozen=True)
class TechnicalChecks:
    """Deterministic technical observations for one resume variant."""

    variant_id: str
    context_status: ScoreStatus
    technologies: tuple[ResumeTechnology, ...] | None
    unresolved_terms: tuple[UnresolvedTerm, ...] | None
    distribution: tuple[EvidenceDistribution, ...] | None
    limitations: tuple[str, ...]

    def rubric_assessments(self) -> dict[str, Assessment]:
        """Expose pending qualitative assessments such as 'technical_scope'."""
        return {criterion: Assessment("not_measured") for criterion in _CRITERIA}

    def report_observations(self) -> list[ReportObservation]:
        """Export counts and input status through the existing report contract."""
        values = _summary_counts(self.technologies, self.unresolved_terms)
        return [
            {"variant_id": self.variant_id, "criterion": key, "value": value}
            for key, value in {
                "technical.context_status": self.context_status,
                **values,
                **_distribution_counts(self.distribution),
            }.items()
        ]


@dataclass(frozen=True)
class _CanonicalTerm:
    value: str
    level: str
    reference: CanonicalReference
    record: RecordKey | None


@dataclass(frozen=True)
class _ResumeTerm:
    value: str = field(repr=False)
    mention: TechnologyMention


def _pointer_token(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _strings(record: dict[str, object], fields: Iterable[str]) -> Iterator[tuple[str, str]]:
    for key in fields:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            yield f"/{key}", value
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, str) and item.strip():
                    yield f"/{key}/{index}", item


def _career_terms(
    canonical: dict[str, dict[str, object]], groups: dict[str, list[str]]
) -> Iterator[_CanonicalTerm]:
    yield from _record_terms(canonical)
    for group, values in groups.items():
        for index, value in enumerate(values):
            if value.strip():
                yield _CanonicalTerm(
                    value,
                    "profile",
                    {
                        "file": "career/profile.yaml",
                        "record_id": None,
                        "field_path": f"/skills/{_pointer_token(group)}/{index}",
                    },
                    None,
                )


def _record_terms(canonical: dict[str, dict[str, object]]) -> Iterator[_CanonicalTerm]:
    for level, file_key, collection, fields in SKILL_EVIDENCE_SOURCES:
        records = require_list(canonical[file_key].get(collection), collection)
        validated = validate_unique_ids(records, collection)
        for record in validated:
            record_id = cast(str, record["id"])
            yield from _record_fields(record, level, file_key, collection, record_id, fields)


def _record_fields(
    record: dict[str, object],
    level: str,
    file_key: str,
    collection: str,
    record_id: str,
    fields: tuple[str, ...],
) -> Iterator[_CanonicalTerm]:
    list_fields = (key for key in fields if isinstance(record.get(key), list))
    for path, value in _strings(record, list_fields):
        yield _CanonicalTerm(
            value,
            level,
            {"file": _CAREER_FILES[file_key], "record_id": record_id, "field_path": path},
            (collection, record_id),
        )


def _career_index(
    terms: Iterable[_CanonicalTerm], preferred: list[str],
) -> dict[str, list[_CanonicalTerm]]:
    lookup = list(dict.fromkeys([*TECHNOLOGY_ALIASES, *preferred]))
    index: dict[str, list[_CanonicalTerm]] = defaultdict(list)
    for term in terms:
        name = canonicalize_term(term.value, lookup)
        if name is None:
            name = term.value
            lookup.append(name)
        index[name].append(term)
    return dict(index)


def _context_records(context: dict[str, object], collection: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], context[collection])


def _selected_records(context: dict[str, object]) -> set[RecordKey]:
    return {
        (collection, cast(str, record["id"]))
        for _, _, collection, _ in SKILL_EVIDENCE_SOURCES
        for record in _context_records(context, collection)
    }


def _context_terms(context: dict[str, object]) -> Iterator[_ResumeTerm]:
    for index, group in enumerate(_context_records(context, "skills")):
        for path, term in _strings(group, ("items",)):
            yield _ResumeTerm(term, TechnologyMention(f"/skills/{index}{path}", "declared"))
    for path, wording in _strings(context, ("title", "summary")):
        yield _ResumeTerm(wording, TechnologyMention(path, "visible_text"))
    for _, _, collection, fields in SKILL_EVIDENCE_SOURCES:
        for index, entry in enumerate(_context_records(context, collection)):
            yield from _selected_terms(collection, index, entry, fields)


def _selected_terms(
    collection: str, index: int, entry: dict[str, object], metadata_fields: tuple[str, ...]
) -> Iterator[_ResumeTerm]:
    location = f"/{collection}/{index}"
    record = (collection, cast(str, entry["id"]))
    for path, term in _strings(entry, metadata_fields):
        yield _ResumeTerm(
            term, TechnologyMention(f"{location}{path}", "selected_metadata", record)
        )
    for path, text in _strings(entry, _RENDERED_FIELDS[collection]):
        yield _ResumeTerm(text, TechnologyMention(f"{location}{path}", "visible_text", record))


def _mentions(
    context: dict[str, object], inventory: list[str],
) -> tuple[dict[str, list[TechnologyMention]], tuple[UnresolvedTerm, ...]]:
    indexed: dict[str, list[TechnologyMention]] = defaultdict(list)
    unresolved: list[UnresolvedTerm] = []
    groups = {"canonical": inventory}
    for term in _context_terms(context):
        if term.mention.kind == "visible_text":
            for technology in dict.fromkeys(match_skills(term.value, groups)):
                indexed[technology].append(term.mention)
            continue
        technology = canonicalize_term(term.value.strip(), inventory)
        if technology is None:
            unresolved.append(UnresolvedTerm(term.mention.location, term.value))
        else:
            indexed[technology].append(term.mention)
    return dict(indexed), tuple(unresolved)


def _evidence_links(
    hits: list[_CanonicalTerm], mentions: tuple[TechnologyMention, ...],
    selected: set[RecordKey],
) -> tuple[EvidenceLink, ...]:
    visible_by_record: dict[RecordKey, list[str]] = defaultdict(list)
    for mention in mentions:
        if mention.kind == "visible_text" and mention.record is not None:
            visible_by_record[mention.record].append(mention.location)
    return tuple(
        EvidenceLink(
            hit.level,
            hit.reference,
            hit.record is not None and hit.record in selected,
            tuple(visible_by_record.get(hit.record, ())) if hit.record is not None else (),
        )
        for hit in hits
    )


def _technology_rows(
    career: dict[str, list[_CanonicalTerm]],
    mentions: dict[str, list[TechnologyMention]],
    selected: set[RecordKey],
    classifications: tuple[SkillEvidence, ...],
) -> Iterator[ResumeTechnology]:
    for classified in classifications:
        hits = career[classified.skill]
        locations = tuple(mentions.get(classified.skill, ()))
        if not locations and classified.level == "profile":
            continue
        linked_records = {hit.record for hit in hits}
        yield ResumeTechnology(
            classified.skill,
            classified.level,
            locations,
            _evidence_links(hits, locations, selected),
            tuple(
                mention.location for mention in locations
                if mention.record is not None and mention.record not in linked_records
            ),
        )


def _distribution(technologies: tuple[ResumeTechnology, ...]) -> tuple[EvidenceDistribution, ...]:
    tiers = {
        level: [set(), set(), set()] for level, _, _, _ in SKILL_EVIDENCE_SOURCES
    }
    for item in technologies:
        for link in item.evidence:
            if link.level == "profile":
                continue
            career, selected, visible = tiers[link.level]
            career.add(item.technology)
            if link.selected_record:
                selected.add(item.technology)
            if link.visible_locations:
                visible.add(item.technology)
    return tuple(
        EvidenceDistribution(level, len(career), len(selected), len(visible))
        for level, (career, selected, visible) in tiers.items()
    )


def _summary_counts(
    technologies: tuple[ResumeTechnology, ...] | None,
    unresolved: tuple[UnresolvedTerm, ...] | None,
) -> dict[str, int | None]:
    visible = (
        None if technologies is None else tuple(item for item in technologies if item.visible)
    )
    return {
        "implementation_detail.visible_technologies": None if visible is None else len(visible),
        "implementation_detail.unresolved_locations": None if unresolved is None else len(unresolved),
        "implementation_detail.profile_only_visible": (
            None if visible is None else sum(item.career_level == "profile" for item in visible)
        ),
        "implementation_detail.unlinked_record_locations": (
            None if technologies is None else sum(len(item.unlinked_record_mentions) for item in technologies)
        ),
        "technical_scope.visible_without_aligned_record": (
            None if visible is None else sum(item.visible_record_level is None for item in visible)
        ),
        "technical_scope.career_supported_omitted": (
            None if technologies is None else sum(item.omitted for item in technologies)
        ),
    }


def _distribution_counts(
    distribution: tuple[EvidenceDistribution, ...] | None,
) -> dict[str, int]:
    return {
        f"technical_scope.{item.level}.{scope}": count
        for item in distribution or ()
        for scope, count in (("career", item.career), ("selected", item.selected), ("visible", item.visible))
    }


def evaluate_technical(
    variant_id: str, context: Extraction, canonical: dict[str, dict[str, object]],
) -> TechnicalChecks:
    """Trace a validated variant, for example evaluate_technical('baseline', context, career)."""
    if context.kind != "context":
        raise ValueError(f"Technical context is {context.kind!r}; expected 'context'")
    if context.context is None or context.status != "measured":
        status = "not_measured" if context.status == "measured" else context.status
        notes = (
            *context.limitations,
            "Validated resume context unavailable; technical observations are unmeasured.",
        )
        return TechnicalChecks(variant_id, status, None, None, None, notes)
    groups = canonical_skill_groups(canonical["profile"])
    career = _career_index(_career_terms(canonical, groups), skill_inventory(groups))
    inventory = list(career)
    classifications = classify_inventory({"canonical": inventory}, canonical)
    mentions, unresolved = _mentions(context.context, inventory)
    selected = _selected_records(context.context)
    technologies = tuple(_technology_rows(career, mentions, selected, classifications))
    return TechnicalChecks(
        variant_id, "measured", technologies, unresolved, _distribution(technologies),
        context.limitations,
    )
