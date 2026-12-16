"""Validate technology statements within their canonical evidence scope."""

from __future__ import annotations

from collections.abc import Iterator
from typing import cast

from resume.evaluation.checks.claim_verification import ClaimCheck, ref, resolve_optional
from resume.evaluation.checks.technical import ResumeTechnology, TechnicalChecks, TechnologyMention
from resume.evaluation.evidence_resolver import CanonicalSnapshot, ResolvedEvidence
from resume.scripts.job.phrases import alias_matches, alias_phrases, phrase_position


def _resolved_technology(
    row: ResumeTechnology, snapshot: CanonicalSnapshot,
) -> tuple[ResolvedEvidence, ...]:
    sources = (
        resolve_optional(snapshot, link.reference) for link in row.evidence
    )
    return tuple(
        source for source in sources
        if source is not None and isinstance(source.value, str)
        and alias_matches(source.value, row.technology)
    )


def _same_record(
    mention: TechnologyMention, sources: tuple[ResolvedEvidence, ...],
) -> tuple[ResolvedEvidence, ...]:
    if mention.record is None:
        return sources
    section, record_id = mention.record
    return tuple(
        item for item in sources
        if item.reference["record_id"] == record_id
        and item.reference["file"] == ref(section, record_id, "/id")["file"]
    )


def _professional_prose(
    row: ResumeTechnology, snapshot: CanonicalSnapshot, record_id: str, language: str,
    records: dict[str, dict[str, object]],
) -> tuple[ResolvedEvidence, ...]:
    entry = records.get(record_id)
    if entry is None:
        return ()
    localized = entry.get("highlights")
    items = localized.get(language) if isinstance(localized, dict) else None
    count = len(items) if isinstance(items, list) else 0
    paths = (
        f"/role/{language}",
        *(f"/highlights/{language}/{index}" for index in range(count)),
    )
    return tuple(
        source for path in paths
        if (source := resolve_optional(snapshot, ref("experiences", record_id, path))) is not None
        and isinstance(source.value, str)
        and any(phrase_position(source.value, alias) is not None for alias in alias_phrases(row.technology))
    )


def _technology_claim(
    row: ResumeTechnology, mention: TechnologyMention, sources: tuple[ResolvedEvidence, ...],
    snapshot: CanonicalSnapshot, language: str, records: dict[str, dict[str, object]],
) -> ClaimCheck:
    eligible = _same_record(mention, sources)
    if eligible:
        rationale = (
            "The explicit technology matches canonical inventory; this verifies the listing only."
            if eligible[0].level == "profile"
            else "The explicit technology has a matching canonical field at the stated evidence scope."
        )
        return ClaimCheck(mention.location, "technology", "supported", "structured", rationale,
                          tuple(item.reference for item in eligible))
    related = tuple(item.reference for item in sources)
    if mention.record is not None and mention.record[0] == "experiences":
        prose = _professional_prose(row, snapshot, mention.record[1], language, records)
        if prose:
            return ClaimCheck(
                mention.location, "technology", "ambiguous", "semantic",
                "Canonical prose mentions the technology; assess the wording and scope before claiming professional use.",
                tuple(item.reference for item in prose),
            )
    visible_professional = mention.record is not None and mention.record[0] == "experiences" and any(
        item.record == mention.record and item.kind == "visible_text" for item in row.mentions
    ) and mention.record[1] in records
    return ClaimCheck(
        mention.location, "technology", "unsupported", "structured",
        "No canonical technology field supports this listing at the claimed scope.",
        related, critical=visible_professional,
    )


def technology_claims(
    technical: TechnicalChecks, snapshot: CanonicalSnapshot, language: str,
    experiences: list[dict[str, object]],
) -> Iterator[ClaimCheck]:
    """Check Technical observations against authentic snapshot fields."""
    for term in technical.unresolved_terms or ():
        yield ClaimCheck(term.location, "technology", "unsupported", "missing",
                         "This explicit technology entry could not be linked to a canonical term.")
    records = {cast(str, entry["id"]): entry for entry in experiences}
    for row in technical.technologies or ():
        yield from _technology_row(row, snapshot, language, records)


def _technology_row(
    row: ResumeTechnology, snapshot: CanonicalSnapshot, language: str,
    records: dict[str, dict[str, object]],
) -> Iterator[ClaimCheck]:
    sources = _resolved_technology(row, snapshot)
    for mention in row.mentions:
        if mention.kind != "visible_text":
            yield _technology_claim(row, mention, sources, snapshot, language, records)
        elif mention.location in row.unlinked_record_mentions:
            yield ClaimCheck(
                mention.location, "technology_mention", "ambiguous", "semantic",
                "This technology appears in a selected record without aligned metadata. Review what the passage claims.",
                tuple(source.reference for source in sources),
            )
