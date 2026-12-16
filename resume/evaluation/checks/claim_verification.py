"""Compare narrowly defined resume claims with canonical snapshot fields."""

from __future__ import annotations

import calendar
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Literal, cast

from resume.evaluation.checks.recruiter import quantity_kinds
from resume.evaluation.evidence_resolver import (
    CanonicalReference,
    CanonicalSnapshot,
    EvidenceResolutionError,
    ResolvedEvidence,
)
from resume.scripts.context.build_context import CANONICAL_FILES
from resume.scripts.job.phrases import fold


ClaimStatus = Literal[
    "supported", "partially_supported", "unsupported", "contradicted", "ambiguous", "not_verifiable"
]
ClaimBasis = Literal["exact", "presentation", "structured", "semantic", "missing", "artifact"]
_CAREER_FILES = {key: f"career/{filename}" for key, filename in CANONICAL_FILES.items()}
_DATE = re.compile(r"([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?")
_NAME_TOKENS = re.compile(r"[^\W_]+")
_LEGAL_SUFFIXES = {"inc", "llc", "ltda", "corp", "limited", "ltd", "gmbh", "sa"}
_INTEGER_PERCENT = re.compile(r"(?<![\w.,+\-])([0-9]{1,3})\s*%")
_PERCENT_ASSERTION = re.compile(r"\b(?:by|em)\s*$", re.IGNORECASE)
_QUANTITY_QUALIFIER = re.compile(
    r"[<>~≈]|\b(?:up to|at least|at most|more than|less than|approximately|around|"
    r"about|over|under|between|mais de|menos de|pelo menos|ate|cerca de|aproximadamente|entre)\b"
)
_IDENTITIES = {
    "experiences": ("company",),
    "projects": ("name",),
    "education": ("institution", "institution_short"),
    "certifications": ("name", "issuer"),
}
_LABELS = {
    "experiences": ("role", "employment_type"),
    "projects": ("type", "status"),
    "education": ("degree", "field", "level"),
    "certifications": ("category", "level"),
}
_LOCALIZED = {"role", "degree", "field"}
_DATES = {
    "experiences": ("start_date", "end_date"),
    "projects": (),
    "education": ("start_date", "end_date"),
    "certifications": ("issue_date", "expiration_date"),
}
_FLAGS = {
    "experiences": ("current",),
    "projects": ("skill_evidence/professional", "skill_evidence/project_based"),
    "education": (),
    "certifications": ("resume_eligible",),
}


@dataclass(frozen=True)
class ClaimCheck:
    """A claim-level observation without copying resume or canonical text."""

    location: str
    category: str
    status: ClaimStatus
    basis: ClaimBasis
    rationale: str
    references: tuple[CanonicalReference, ...] = ()
    critical: bool = False
    quantitative: bool = False


def ref(section: str, record_id: str | None, path: str) -> CanonicalReference:
    """Build a reference such as ref('experiences', 'record-id', '/start_date')."""
    return {"file": _CAREER_FILES[section], "record_id": record_id, "field_path": path}


def resolve_optional(
    snapshot: CanonicalSnapshot, reference: CanonicalReference,
) -> ResolvedEvidence | None:
    """Resolve a snapshot field when present, for example an optional end date."""
    try:
        return snapshot.resolve(reference, expected_revision=snapshot.revision)
    except EvidenceResolutionError:
        return None


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def _equal(left: object, right: object) -> bool:
    return type(left) is type(right) and left == right


def _possible_name_variant(left: str, right: str) -> bool:
    first, second = sorted(
        (_NAME_TOKENS.findall(fold(left)), _NAME_TOKENS.findall(fold(right))), key=len,
    )
    if not first:
        return False
    if len(first) > 1 and first[-1] in _LEGAL_SUFFIXES and second[-1] in _LEGAL_SUFFIXES:
        if first[:-1] == second[:-1]:
            return True
    return first == second[:len(first)] or (
        len(first) == 1 and len(second) > 1 and first[0] == "".join(word[0] for word in second)
    )


def _date_bounds(value: object) -> tuple[date, date] | None:
    match = _DATE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    year, month, day = match.groups()
    try:
        if month is None:
            return date(int(year), 1, 1), date(int(year), 12, 31)
        if day is None:
            limit = calendar.monthrange(int(year), int(month))[1]
            return date(int(year), int(month), 1), date(int(year), int(month), limit)
        exact = date(int(year), int(month), int(day))
        return exact, exact
    except ValueError:
        return None


def _compare_dates(
    location: str, value: object, evidence: ResolvedEvidence,
) -> ClaimCheck:
    refs = (evidence.reference,)
    observed, canonical = _date_bounds(value), _date_bounds(evidence.value)
    if observed is None or canonical is None:
        return ClaimCheck(
            location, "date", "not_verifiable", "semantic",
            "Date wording cannot be compared at known precision.", refs,
        )
    if observed[1] < canonical[0] or canonical[1] < observed[0]:
        return ClaimCheck(
            location, "date", "contradicted", "structured",
            "The stated date conflicts with the canonical date for this record.",
            refs, critical=True,
        )
    return ClaimCheck(
        location, "date", "partially_supported", "structured",
        "The date ranges overlap, but the stated precision differs from the canonical field.", refs,
    )


def _structured_claim(
    location: str, category: str, value: object, evidence: ResolvedEvidence | None,
) -> ClaimCheck:
    if evidence is None or evidence.value is None or evidence.value == "":
        refs = () if evidence is None else (evidence.reference,)
        return ClaimCheck(
            location, category, "not_verifiable", "missing",
            "The known record lacks a comparable canonical value for this field.", refs,
        )
    refs = (evidence.reference,)
    if _equal(value, evidence.value):
        return ClaimCheck(
            location, category, "supported", "exact",
            "The structured value matches the canonical field.", refs,
        )
    if category == "date":
        return _compare_dates(location, value, evidence)
    if isinstance(value, str) and isinstance(evidence.value, str):
        if fold(_normalized(value)) == fold(_normalized(evidence.value)):
            return ClaimCheck(
                location, category, "supported", "presentation",
                "The value matches after normalizing presentation.", refs,
            )
    different_identity = (
        category == "identity" and isinstance(value, str) and isinstance(evidence.value, str)
        and not _possible_name_variant(value, evidence.value)
    )
    if different_identity or (category == "flag" and isinstance(evidence.value, bool)):
        return ClaimCheck(
            location, category, "contradicted", "structured",
            "The stated value conflicts with the explicit canonical value for this record.",
            refs, critical=True,
        )
    return ClaimCheck(
        location, category, "ambiguous", "semantic",
        "The canonical wording differs; review the meaning and scope.", refs,
    )


def _text_claim(
    location: str, text: str, sources: tuple[ResolvedEvidence, ...],
) -> ClaimCheck:
    quantitative = bool(quantity_kinds(text))
    for source in sources:
        literal = source.value
        if not isinstance(literal, str):
            continue
        if _normalized(text) == _normalized(literal):
            basis = "exact" if text == literal else "presentation"
            return ClaimCheck(
                location, "prose", "supported", basis,
                "The full passage matches localized canonical wording.",
                (source.reference,), quantitative=quantitative,
            )
    references = tuple(item.reference for item in sources)
    if quantitative:
        conflicting = _changed_percentage(text, sources)
        if conflicting is not None:
            return ClaimCheck(
                location, "prose", "contradicted", "structured",
                "The passage changes a single asserted percentage in otherwise identical canonical wording.",
                (conflicting.reference,), critical=True, quantitative=True,
            )
        rationale = "Review the full quantitative claim and its scope. Matching numbers alone cannot support it."
    else:
        rationale = "Review whether the resume wording is a faithful paraphrase of the localized canonical text."
    return ClaimCheck(
        location, "prose", "ambiguous" if sources else "not_verifiable",
        "semantic" if sources else "missing", rationale, references,
        quantitative=quantitative,
    )


def _percentage_pattern(text: str) -> tuple[str, str, int] | None:
    wording = _normalized(text)
    matches = list(_INTEGER_PERCENT.finditer(wording))
    if len(matches) != 1 or wording.count("%") != 1 or _QUANTITY_QUALIFIER.search(fold(wording)):
        return None
    match = matches[0]
    prefix, suffix = wording[:match.start()], wording[match.end():]
    if not _PERCENT_ASSERTION.search(prefix) or re.match(r"\s*(?:[-–—]|(?:to|a)\s+\d)", suffix):
        return None
    return prefix, suffix, int(match[1])


def _changed_percentage(text: str, sources: tuple[ResolvedEvidence, ...]) -> ResolvedEvidence | None:
    observed = _percentage_pattern(text)
    if observed is None:
        return None
    comparable = []
    for source in sources:
        canonical = _percentage_pattern(source.value) if isinstance(source.value, str) else None
        if canonical is not None and observed[:2] == canonical[:2]:
            comparable.append((source, canonical[2]))
    if len(comparable) == 1 and comparable[0][1] != observed[2]:
        return comparable[0][0]
    return None


def profile_claims(
    context: dict[str, object], snapshot: CanonicalSnapshot, language: str,
) -> Iterator[ClaimCheck]:
    """Compare the resume opening with localized canonical wording."""
    for name in ("title", "summary"):
        value = context.get(name)
        if isinstance(value, str) and value.strip():
            source = resolve_optional(snapshot, ref("profile", None, f"/profile/{name}/{language}"))
            yield _text_claim(f"/{name}", value, (source,) if source is not None else ())


def _fields(section: str) -> Iterator[tuple[str, str]]:
    for category, names in (
        ("identity", _IDENTITIES[section]), ("label", _LABELS[section]),
        ("date", _DATES[section]), ("flag", _FLAGS[section]),
    ):
        for name in names:
            yield category, name


def _value(record: dict[str, object], path: str) -> object:
    if "/" not in path:
        return record.get(path)
    parent, child = path.split("/", 1)
    parent_value = record.get(parent)
    return parent_value.get(child) if isinstance(parent_value, dict) else None


def _record_field_claims(
    section: str, record: dict[str, object], location: str,
    snapshot: CanonicalSnapshot, language: str,
) -> Iterator[ClaimCheck]:
    record_id = cast(str, record["id"])
    for category, name in _fields(section):
        value = _value(record, name)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        field_path = f"/{name}/{language}" if name in _LOCALIZED else f"/{name}"
        source = resolve_optional(snapshot, ref(section, record_id, field_path))
        yield _structured_claim(f"{location}/{name}", category, value, source)


def _prose_sources(
    section: str, canonical: dict[str, object], key: str,
    snapshot: CanonicalSnapshot, language: str,
) -> tuple[ResolvedEvidence, ...]:
    record_id = cast(str, canonical["id"])
    if key == "description":
        value = resolve_optional(snapshot, ref(section, record_id, f"/description/{language}"))
        return () if value is None or not isinstance(value.value, str) else (value,)
    localized = canonical.get("highlights")
    items = localized.get(language, []) if isinstance(localized, dict) else []
    return tuple(
        source for index, value in enumerate(items if isinstance(items, list) else [])
        if isinstance(value, str)
        and (source := resolve_optional(snapshot, ref(section, record_id, f"/highlights/{language}/{index}"))) is not None
    )


def _record_prose_claims(
    section: str, record: dict[str, object], canonical: dict[str, object],
    location: str, snapshot: CanonicalSnapshot, language: str,
) -> Iterator[ClaimCheck]:
    description = record.get("description")
    if isinstance(description, str) and description.strip():
        sources = _prose_sources(section, canonical, "description", snapshot, language)
        yield _text_claim(f"{location}/description", description, sources)
    highlights = cast(list[str], record.get("highlights", []))
    if highlights:
        sources = _prose_sources(section, canonical, "highlights", snapshot, language)
        for index, text in enumerate(highlights):
            if text.strip():
                yield _text_claim(f"{location}/highlights/{index}", text, sources)


def record_claims(
    section: str, record: dict[str, object], canonical: dict[str, object] | None,
    location: str, snapshot: CanonicalSnapshot, language: str,
) -> Iterator[ClaimCheck]:
    """Check a selected record, for example the employment at /experiences/0."""
    if canonical is None:
        yield ClaimCheck(f"{location}/id", "record", "unsupported", "missing",
                         "The selected record ID is absent from the canonical collection for this claim.", critical=True)
        return
    source = snapshot.resolve(
        ref(section, cast(str, record["id"]), "/id"), expected_revision=snapshot.revision,
    )
    yield ClaimCheck(f"{location}/id", "record", "supported", "exact",
                     "The record exists in the corresponding canonical collection.", (source.reference,))
    yield from _record_field_claims(section, record, location, snapshot, language)
    yield from _record_prose_claims(section, record, canonical, location, snapshot, language)
