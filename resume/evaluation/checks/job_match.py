"""Review vacancy requirements using existing matching and evidence observations."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from jsonschema import Draft202012Validator

from resume.evaluation.checks import ReportObservation
from resume.evaluation.checks.ats import ATSChecks, Measurement, VisibilityBasis
from resume.evaluation.checks.extraction import Extraction
from resume.evaluation.checks.job_requirements import PostingRequirement, posting_requirements
from resume.evaluation.checks.skill_checks import JobRequirements, inspect_requirements
from resume.evaluation.checks.technical import EvidenceLink, ResumeTechnology, TechnicalChecks
from resume.evaluation.scoring import Assessment, ScoreStatus
from resume.scripts.job.phrases import (
    analyze_job,
    canonical_skill_groups,
    canonicalize_term,
    matched_keywords,
    requirement_key,
    skill_evidence,
    skill_inventory,
    text_tokens,
)
from resume.scripts.job.ranking import highlight_score


_REQUEST_SCHEMA = Path(__file__).resolve().parents[1] / "schemas" / "evaluation-request.schema.json"
_COVERAGE_CRITERIA = {"required": "required_coverage", "preferred": "preferred_coverage"}
JobMatchStatus = Literal["completed", "failed", "not_measured", "not_applicable"]
RequirementStatus = Literal[
    "supported_and_visible", "supported_but_omitted", "partially_supported", "unsupported", "unclear"
]


@dataclass(frozen=True)
class JobMatchVariant:
    """Validated context and prior observations for one request variant."""

    variant_id: str
    context: Extraction
    ats: ATSChecks | None = None
    technical: TechnicalChecks | None = None


@dataclass(frozen=True)
class QualificationEvidence:
    """Canonical support and independent visibility observations for one skill."""

    technology: str
    career_level: str
    career_record_ids: tuple[str, ...]
    selected_record_level: str | None
    expected_text_visible: bool | None
    rendered_text_visible: bool | None
    resume_locations: tuple[str, ...]
    canonical_links: tuple[EvidenceLink, ...]

    @property
    def supported(self) -> bool:
        """Recognize record-backed support without interpreting proficiency."""
        return self.career_level != "profile" and bool(self.career_record_ids)


@dataclass(frozen=True)
class RequirementObservation:
    """Conservative status and the available evidence for a posting line."""

    requirement: PostingRequirement
    status: RequirementStatus
    evidence: tuple[QualificationEvidence, ...]
    review_locations: tuple[str, ...]


@dataclass(frozen=True)
class RequirementCoverage:
    """Requirement-line counts; these are separate from ATS skill percentages."""

    numerator: int
    denominator: int
    unclear: int
    partial: int


@dataclass(frozen=True)
class JobMatchChecks:
    """Requirement-level observations and eligible v1 rubric inputs."""

    variant_id: str
    status: JobMatchStatus
    visibility_basis: VisibilityBasis
    requirements: tuple[RequirementObservation, ...]
    coverage: dict[str, RequirementCoverage]
    ats_coverage: dict[str, Measurement]
    rubric_coverage: dict[str, Measurement]
    metadata_mismatches: tuple[str, ...]
    limitations: tuple[str, ...]

    def rubric_assessments(self) -> dict[str, Assessment]:
        """Pass eligible ATS measurements to the existing job compatibility criteria."""
        return {
            key: Assessment(item.status, item.value if item.status == "measured" else None)
            for key, item in self.rubric_coverage.items()
        }

    def report_observations(self) -> list[ReportObservation]:
        """Export counts and line statuses without repeating ATS measurements."""
        values: dict[str, str | int] = {
            "job_match.status": self.status,
            "job_match.visibility_basis": self.visibility_basis,
        }
        for section, count in self.coverage.items():
            prefix = f"job_match.{section}"
            values.update({
                f"{prefix}.numerator": count.numerator,
                f"{prefix}.denominator": count.denominator,
                f"{prefix}.unclear": count.unclear,
                f"{prefix}.partially_supported": count.partial,
            })
        values.update({f"job_match.metadata_mismatch:{path}": "mismatch" for path in self.metadata_mismatches})
        values.update({f"job_match.requirement:{row.requirement.id}": row.status for row in self.requirements})
        return [{"variant_id": self.variant_id, "criterion": name, "value": value} for name, value in values.items()]


@dataclass(frozen=True)
class _Posting:
    extraction: Extraction
    analysis: dict[str, object]
    skill_rows: tuple[dict[str, object], ...]
    lines: tuple[PostingRequirement, ...]
    ats_requirements: JobRequirements


@dataclass(frozen=True)
class _Passage:
    location: str
    section: str
    text: str = field(repr=False)


def _validate_request(
    request: dict[str, object], variants: Sequence[JobMatchVariant], job: Extraction | None,
) -> None:
    schema = json.loads(_REQUEST_SCHEMA.read_text(encoding="utf-8"))
    error = next(Draft202012Validator(schema).iter_errors(request), None)
    if error is not None:
        raise ValueError(f"Job Match request at {error.json_path} failed {error.validator!r}; expected an evaluation request")
    requested = [item["id"] for item in cast(list[dict[str, object]], request["variants"])]
    supplied = [item.variant_id for item in variants]
    if requested != supplied or len(set(supplied)) != len(supplied):
        raise ValueError(f"Job Match variant IDs {supplied!r}; expected distinct request IDs {requested!r} in order")
    if job is not None and ("job_description_path" not in request or job.kind != "job_description"):
        raise ValueError(f"Job Match input {job.kind!r}; expected a posting for the requested job target")
    for variant in variants:
        _validate_variant(variant)


def _validate_variant(variant: JobMatchVariant) -> None:
    if variant.context.kind != "context":
        raise ValueError(f"Job Match variant input {variant.context.kind!r}; expected 'context'")
    for result in (variant.ats, variant.technical):
        if result is not None and result.variant_id != variant.variant_id:
            raise ValueError(f"Observation variant {result.variant_id!r}; expected {variant.variant_id!r}")


def _unavailable(
    variant: JobMatchVariant, status: JobMatchStatus, limitations: tuple[str, ...],
) -> JobMatchChecks:
    scoring_status: ScoreStatus = "failed" if status == "failed" else "not_measured"
    rubric = {} if status == "not_applicable" else {
        criterion: Measurement(scoring_status) for criterion in _COVERAGE_CRITERIA.values()
    }
    return JobMatchChecks(
        variant.variant_id, status, "context", (), {}, {}, rubric, (), limitations,
    )


def _extra_technologies(
    variants: Sequence[JobMatchVariant], inventory: list[str],
) -> list[str]:
    return sorted({
        row.technology
        for variant in variants if variant.technical is not None
        for row in variant.technical.technologies or ()
        if row.career_level != "profile" and canonicalize_term(row.technology, inventory) is None
    })


def _prepare_posting(
    job: Extraction, canonical: dict[str, dict[str, object]], variants: Sequence[JobMatchVariant],
) -> _Posting:
    text = cast(str, job.text)
    groups = canonical_skill_groups(canonical["profile"])
    analysis = analyze_job(text, "supplied job description", "supplied-job", groups, canonical)
    profile = skill_inventory(groups)
    extra = _extra_technologies(variants, profile)
    inventory = [*profile, *extra]
    lines = posting_requirements(text, {"canonical": inventory})
    matched = {technology for line in lines for technology in line.technologies}
    rows = cast(list[dict[str, object]], analysis["matched_skill_evidence"])
    additional = [skill_evidence(skill, canonical, inventory) for skill in extra if skill in matched]
    return _Posting(job, analysis, (*rows, *additional), lines, inspect_requirements(text, groups))


def _metadata_key(field: str, value: object) -> object:
    if field in ("required", "preferred", "responsibilities"):
        return tuple(requirement_key(line) for line in cast(list[str], value))
    if field in ("matched_skills", "keywords"):
        return set(cast(list[str], value))
    if field == "matched_skill_evidence":
        return {
            (item["skill"], item["level"], frozenset(cast(list[str], item["source_ids"])))
            for item in cast(list[dict[str, object]], value)
        }
    return requirement_key(value) if isinstance(value, str) else value


def _metadata_mismatches(context: Extraction, analysis: dict[str, object]) -> tuple[str, ...]:
    job = context.context.get("job") if context.context is not None else None
    if not isinstance(job, dict):
        return ()
    fields = ("title", "company", "responsibilities", "required", "preferred", "matched_skills", "matched_skill_evidence", "keywords")
    return tuple(
        f"/job/{name}" for name in fields
        if name in job and _metadata_key(name, job[name]) != _metadata_key(name, analysis[name])
    )


def _fingerprint_agrees(ats: ATSChecks, extraction: Extraction) -> bool:
    if extraction.fingerprint is None:
        return True
    return any(
        item["kind"] == extraction.kind and item["sha256"] == extraction.fingerprint["sha256"]
        for item in ats.fingerprints
    )


def _technical_rows(technical: TechnicalChecks | None) -> dict[str, ResumeTechnology] | None:
    if technical is None or technical.technologies is None:
        return None
    return {item.technology: item for item in technical.technologies}


def _selected_level(links: tuple[EvidenceLink, ...]) -> str | None:
    return next((link.level for link in links if link.selected_record), None)


def _evidence_for(
    technology: str, analysis: dict[str, object],
    technical: dict[str, ResumeTechnology] | None, ats: ATSChecks | None,
) -> QualificationEvidence:
    row = None if technical is None else technical.get(technology)
    links = () if row is None else row.evidence
    locations = () if row is None else tuple(mention.location for mention in row.mentions)
    expected = None if technical is None else row is not None and row.visible
    rendered = None
    if (
        ats is not None and ats.skills.visible is not None
        and any(item.skill == technology for item in ats.skills.evidence)
    ):
        if ats.visibility_basis == "context" and expected is None:
            expected = technology in ats.skills.visible
        if ats.visibility_basis != "context":
            rendered = technology in ats.skills.visible
    return QualificationEvidence(
        technology, cast(str, analysis["level"]), tuple(cast(list[str], analysis["source_ids"])),
        _selected_level(links), expected, rendered, locations, links,
    )


def _evidence_map(
    posting: _Posting, technical: TechnicalChecks | None, ats: ATSChecks | None,
) -> dict[str, QualificationEvidence]:
    rows = _technical_rows(technical)
    return {
        technology: _evidence_for(technology, analysis, rows, ats)
        for analysis in posting.skill_rows
        if (technology := cast(str, analysis["skill"]))
    }


def _visible(item: QualificationEvidence, basis: VisibilityBasis) -> bool | None:
    return item.expected_text_visible if basis == "context" else item.rendered_text_visible


def _classification(
    requirement: PostingRequirement, evidence: tuple[QualificationEvidence, ...],
    basis: VisibilityBasis,
) -> RequirementStatus:
    supported = tuple(item for item in evidence if item.supported)
    if requirement.section == "unclassified" or "polarity" in requirement.qualifiers:
        return "unclear"
    if requirement.form == "semantic" or not requirement.complete_vocabulary:
        return "partially_supported" if supported else "unclear"
    if not supported:
        return "unsupported"
    seen = [_visible(item, basis) for item in supported]
    if requirement.form == "any_of":
        if True in seen:
            return "supported_and_visible"
    elif len(supported) != len(evidence) or (True in seen and False in seen):
        return "partially_supported"
    elif all(seen):
        return "supported_and_visible"
    return "unclear" if None in seen else "supported_but_omitted"


def _classify_lines(
    lines: tuple[PostingRequirement, ...], evidence: dict[str, QualificationEvidence],
    basis: VisibilityBasis, passages: tuple[_Passage, ...],
) -> tuple[RequirementObservation, ...]:
    rows = []
    for requirement in lines:
        matching = tuple(evidence[term] for term in requirement.technologies if term in evidence)
        rows.append(RequirementObservation(
            requirement,
            _classification(requirement, matching, basis),
            matching,
            _review_locations(requirement, passages),
        ))
    return tuple(rows)


def _entry_passages(section: str, index: int, entry: dict[str, object]) -> Iterator[_Passage]:
    fields = {"projects": "description", "education": "degree", "certifications": "name"}
    location = f"/{section}/{index}"
    name = fields.get(section)
    if name is not None and isinstance(text := entry.get(name), str) and text.strip():
        yield _Passage(f"{location}/{name}", section, text)
    for item_index, text in enumerate(cast(list[str], entry.get("highlights", []))):
        if text.strip():
            yield _Passage(f"{location}/highlights/{item_index}", section, text)


def _selected_passages(context: Extraction) -> tuple[_Passage, ...]:
    if context.context is None or context.status != "measured":
        return ()
    return tuple(
        passage
        for section in ("experiences", "projects", "education", "certifications")
        for index, entry in enumerate(cast(list[dict[str, object]], context.context[section]))
        for passage in _entry_passages(section, index, entry)
    )


def _review_locations(
    requirement: PostingRequirement, passages: tuple[_Passage, ...],
) -> tuple[str, ...]:
    if requirement.form != "semantic" or requirement.section == "unclassified":
        return ()
    sections = {
        section for qualifier, section in (("education", "education"), ("certification", "certifications"))
        if qualifier in requirement.qualifiers
    }
    signals = {"keywords": matched_keywords(requirement.wording)}
    tokens = text_tokens(requirement.wording)
    scored = [
        (highlight_score(item.text, list(requirement.technologies), signals, tokens), item.location)
        for item in passages if not sections or item.section in sections
    ]
    return tuple(location for score, location in sorted(scored, key=lambda row: -row[0]) if score > 0)[:3]


def _requirement_coverage(rows: tuple[RequirementObservation, ...]) -> dict[str, RequirementCoverage]:
    sections = ("required", "preferred", "responsibilities", "unclassified")
    counts = {
        section: _count_statuses([row.status for row in rows if row.requirement.section == section])
        for section in sections
    }
    counts["all"] = _count_statuses([row.status for row in rows])
    return counts


def _count_statuses(statuses: list[RequirementStatus]) -> RequirementCoverage:
    return RequirementCoverage(
        statuses.count("supported_and_visible"), len(statuses),
        statuses.count("unclear"), statuses.count("partially_supported"),
    )


def _ats_coverage(ats: ATSChecks | None, posting: _Posting) -> dict[str, Measurement]:
    if ats is None or ats.job != posting.ats_requirements or not _fingerprint_agrees(ats, posting.extraction):
        return {}
    return {
        criterion: ats.measurements[criterion]
        for criterion in _COVERAGE_CRITERIA.values() if criterion in ats.measurements
    }


def _eligible_coverage(
    posting: _Posting, measurements: dict[str, Measurement],
) -> dict[str, Measurement]:
    eligible: dict[str, Measurement] = {}
    for section, criterion in _COVERAGE_CRITERIA.items():
        lines = [line for line in posting.lines if line.section == section]
        observed = measurements.get(criterion, Measurement("not_measured"))
        if section == "preferred" and not lines:
            observed = _absent_preferred(posting)
        if _coverage_conflicts(section, lines, posting.ats_requirements):
            observed = Measurement("not_measured")
        eligible[criterion] = observed
    return eligible


def _absent_preferred(posting: _Posting) -> Measurement:
    unclassified = any(
        line.section == "unclassified" and (line.technologies or line.qualifiers)
        for line in posting.lines
    )
    if posting.ats_requirements.has_requirement_sections and not unclassified:
        return Measurement("not_applicable", numerator=0, denominator=0)
    return Measurement("not_measured", numerator=0, denominator=0)


def _coverage_conflicts(
    section: str, lines: list[PostingRequirement], ats_requirements: JobRequirements,
) -> bool:
    if any(line.technologies and not line.ats_compatible for line in lines):
        return True
    explicit = {technology for line in lines for technology in line.technologies}
    ats_group = ats_requirements.required if section == "required" else ats_requirements.preferred
    return explicit != ats_group.skills()


def _review_variant(variant: JobMatchVariant, posting: _Posting) -> JobMatchChecks:
    ats = variant.ats
    notes = (*variant.context.limitations, *posting.extraction.limitations)
    if ats is not None and not _fingerprint_agrees(ats, variant.context):
        ats = None
        notes += ("ATS context fingerprint is missing or differs; ATS observations were excluded.",)
    basis = ats.visibility_basis if ats is not None else "context"
    evidence = _evidence_map(posting, variant.technical, ats)
    rows = _classify_lines(posting.lines, evidence, basis, _selected_passages(variant.context))
    raw = _ats_coverage(ats, posting)
    if ats is not None and not raw:
        notes += ("ATS coverage for the supplied posting is unavailable; rubric measurements were withheld.",)
    if basis == "context":
        notes += ("Visibility refers to expected resume wording; rendered text was not checked.",)
    return JobMatchChecks(
        variant.variant_id, "completed", basis, rows, _requirement_coverage(rows), raw,
        _eligible_coverage(posting, raw), _metadata_mismatches(variant.context, posting.analysis), notes,
    )


def evaluate_job_match(
    request: dict[str, object], variants: Sequence[JobMatchVariant],
    canonical: dict[str, dict[str, object]], *, job: Extraction | None = None,
) -> tuple[JobMatchChecks, ...]:
    """Evaluate request variants against one posting, for example with job=extract_input(path, 'job_description')."""
    _validate_request(request, variants, job)
    if "job_description_path" not in request:
        return tuple(_unavailable(item, "not_applicable", ("No vacancy target was supplied.",)) for item in variants)
    if job is None or job.status != "measured" or not job.text or not job.text.strip():
        status: JobMatchStatus = "failed" if job is not None and job.status == "failed" else "not_measured"
        notes = () if job is None else job.limitations
        return tuple(_unavailable(item, status, (*notes, "Vacancy text is unavailable.")) for item in variants)
    posting = _prepare_posting(job, canonical, variants)
    return tuple(_review_variant(item, posting) for item in variants)
