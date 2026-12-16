"""Deterministic ATS observations and rubric inputs for one resume variant."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from resume.evaluation.checks.extraction import Extraction
from resume.evaluation.checks.resume_text import (
    DocumentComparison,
    ResumeProjection,
    compare_document,
    project_context,
    recognized_headings,
)
from resume.evaluation.checks.skill_checks import (
    JobRequirements,
    SkillEvidence,
    classify_inventory,
    inspect_requirements,
)
from resume.evaluation.scoring import Assessment, ScoreStatus
from resume.scripts.docx.markup import RenderError
from resume.scripts.job.phrases import canonical_skill_groups, match_skills


_ARTIFACT_RUBRIC = ("extractable_sections", "structured_fields")
_JOB_RUBRIC = ("required_coverage", "preferred_coverage")
VisibilityBasis = Literal["context", "pdf", "docx"]


@dataclass(frozen=True)
class Measurement:
    """A typed observation. Missing and failed observations retain null values."""

    status: ScoreStatus
    value: int | float | bool | None = None
    numerator: int | None = None
    denominator: int | None = None


class ReportObservation(TypedDict):
    variant_id: str
    criterion: str
    value: int | float | str | bool | None


class ReportFingerprint(TypedDict):
    variant_id: NotRequired[str]
    kind: str
    sha256: str


@dataclass(frozen=True)
class SkillVisibility:
    """Canonical evidence and mentions for the selected input basis."""

    visible: tuple[str, ...] | None
    supported_but_omitted: tuple[str, ...] | None
    context_only: tuple[str, ...] | None
    document_only: tuple[str, ...] | None
    evidence: tuple[SkillEvidence, ...]


@dataclass(frozen=True)
class ATSChecks:
    """Read-only observations, private requirement details, and scoring inputs."""

    variant_id: str
    visibility_basis: VisibilityBasis
    measurements: dict[str, Measurement]
    headings: dict[str, tuple[str, ...]]
    context_comparisons: dict[str, DocumentComparison]
    skills: SkillVisibility
    job: JobRequirements | None
    limitations: tuple[str, ...]
    fingerprints: tuple[ReportFingerprint, ...]

    def rubric_assessments(self) -> dict[str, Assessment]:
        """Build v1 scoring inputs, for example checks.rubric_assessments()['structured_fields']."""
        return {
            key: Assessment(
                value.status, value.value if value.status == "measured" else None
            )
            for key in (*_ARTIFACT_RUBRIC, *_JOB_RUBRIC)
            if (value := self.measurements.get(key)) is not None
        }

    def report_observations(self) -> list[ReportObservation]:
        """Flatten values, statuses and counts into Phase 02 report observations."""
        return [
            {"variant_id": self.variant_id, "criterion": f"{key}{suffix}", "value": value}
            for key, measurement in self.measurements.items()
            for suffix, value in _observation_values(measurement)
        ]


def _observation_values(
    measurement: Measurement,
) -> list[tuple[str, int | float | str | bool | None]]:
    rows = [("", measurement.value), (".status", measurement.status)]
    if measurement.denominator is not None:
        rows.extend([
            (".numerator", measurement.numerator), (".denominator", measurement.denominator)
        ])
    return rows


def _ratio(numerator: int, denominator: int, empty: ScoreStatus = "not_measured") -> Measurement:
    if not denominator:
        return Measurement(empty, numerator=numerator, denominator=denominator)
    return Measurement("measured", 100 * numerator / denominator, numerator, denominator)


def _artifact_status(input_doc: Extraction | None) -> ScoreStatus:
    return input_doc.status if input_doc is not None else "not_applicable"


def _artifact_checks(key: str, input_doc: Extraction | None) -> dict[str, Measurement]:
    status = _artifact_status(input_doc)
    has_text = input_doc.has_text if input_doc is not None else None
    availability = {"measured": True, "not_measured": False}.get(status)
    return {
        f"{key}_extractor_available": Measurement(
            "measured" if availability is not None else status, availability
        ),
        f"{key}_has_extractable_text": Measurement(status, has_text),
    }


def _projection(context: Extraction) -> tuple[ResumeProjection | None, tuple[str, ...]]:
    if context.context is None:
        return None, ()
    try:
        return project_context(context.context), ()
    except RenderError:
        return None, ("Context fields could not be projected using the renderer's rules.",)


def _structure_checks(
    context: Extraction, projection: ResumeProjection | None, comparison: DocumentComparison | None,
    primary: Extraction | None,
) -> dict[str, Measurement]:
    if comparison is not None:
        return _compared_structure(comparison)
    status = primary.status if primary is not None and primary.status != "measured" else "not_measured"
    if projection is None and (context.status == "failed" or context.context is not None):
        status = "failed"
    counts = {} if projection is None else {
        "extractable_sections": len(projection.expected_sections()),
        "structured_fields": len(projection.structured),
    }
    measurements = {key: Measurement(status, denominator=counts.get(key)) for key in _ARTIFACT_RUBRIC}
    if projection is not None and primary is None:
        measurements["essential_fields"] = _ratio(
            sum(bool(value.strip()) for value in projection.identity.values()), len(projection.identity)
        )
    else:
        measurements["essential_fields"] = Measurement(status)
    return measurements


def _compared_structure(comparison: DocumentComparison) -> dict[str, Measurement]:
    fields = len(comparison.expected_fields)
    identity = len(comparison.expected_identity)
    return {
        "extractable_sections": _ratio(len(comparison.surviving_sections), len(comparison.expected_sections)),
        "structured_fields": _ratio(fields - len(comparison.missing_fields), fields),
        "essential_fields": _ratio(identity - len(comparison.missing_identity), identity),
    }


def _document_comparisons(
    artifacts: dict[str, Extraction | None], projection: ResumeProjection | None,
) -> dict[str, DocumentComparison]:
    if projection is None:
        return {}
    return {
        key: compare_document(item.text, projection) for key, item in artifacts.items()
        if item is not None and item.text is not None
    }


def _visible_input(
    primary: Extraction | None, context: Extraction, projection: ResumeProjection | None,
) -> tuple[VisibilityBasis, str | None, ScoreStatus]:
    if primary is not None:
        basis: VisibilityBasis = "pdf" if primary.kind == "pdf" else "docx"
        return basis, primary.text, primary.status
    if projection is None:
        return "context", None, "failed" if context.context is not None else context.status
    return "context", projection.text(), "measured"


def _mentions(text: str | None, groups: dict[str, list[str]]) -> set[str] | None:
    return None if text is None else set(match_skills(text, groups))


def _visibility(
    text: str | None, projection: ResumeProjection | None, basis: VisibilityBasis,
    groups: dict[str, list[str]], evidence: tuple[SkillEvidence, ...],
) -> SkillVisibility:
    visible = _mentions(text, groups)
    expected = _mentions(projection.text(), groups) if projection is not None and basis != "context" else None
    supported = {item.skill for item in evidence if item.level != "profile"}
    if visible is None:
        return SkillVisibility(None, None, None, None, evidence)
    return SkillVisibility(
        tuple(sorted(visible)), tuple(sorted(supported - visible)),
        None if expected is None else tuple(sorted(expected - visible)),
        None if expected is None else tuple(sorted(visible - expected)),
        evidence,
    )


def _skill_measurement(visibility: SkillVisibility, status: ScoreStatus) -> Measurement:
    supported = {item.skill for item in visibility.evidence if item.level != "profile"}
    if visibility.visible is None:
        return Measurement(status, denominator=len(supported))
    return _ratio(len(supported.intersection(visibility.visible)), len(supported))


def _job_measurement(
    recognized: set[str], supported: set[str], visible: tuple[str, ...] | None, status: ScoreStatus,
) -> Measurement:
    if not recognized:
        return _ratio(0, 0)
    if visible is None:
        return Measurement(status, denominator=len(recognized))
    return _ratio(len(recognized.intersection(supported, visible)), len(recognized))


def _job_checks(
    job: Extraction | None, groups: dict[str, list[str]], visibility: SkillVisibility,
    status: ScoreStatus,
) -> tuple[JobRequirements | None, dict[str, Measurement]]:
    if job is None:
        return None, {}
    if job.text is None:
        return None, {key: Measurement(job.status) for key in _JOB_RUBRIC}
    requirements = inspect_requirements(job.text, groups)
    supported = {item.skill for item in visibility.evidence if item.level != "profile"}
    required = _job_measurement(requirements.required.skills(), supported, visibility.visible, status)
    preferred = _job_measurement(requirements.preferred.skills(), supported, visibility.visible, status)
    group = requirements.preferred
    if requirements.has_requirement_sections and not group.recognized and not group.unresolved:
        preferred = _ratio(0, 0, "not_applicable")
    return requirements, {"required_coverage": required, "preferred_coverage": preferred}


def _fingerprints(
    variant_id: str, inputs: tuple[Extraction | None, ...],
) -> tuple[ReportFingerprint, ...]:
    rows: list[ReportFingerprint] = []
    for item in inputs:
        if item is None or item.fingerprint is None:
            continue
        fingerprint: ReportFingerprint = {
            "kind": item.kind, "sha256": item.fingerprint["sha256"]
        }
        if item.kind != "job_description":
            fingerprint["variant_id"] = variant_id
        rows.append(fingerprint)
    return tuple(rows)


def _limitations(
    inputs: tuple[Extraction | None, ...], basis: VisibilityBasis, projection: tuple[str, ...],
    requirements: JobRequirements | None,
) -> tuple[str, ...]:
    notes = [f"{item.kind}: {note}" for item in inputs if item is not None for note in item.limitations]
    notes.extend(projection)
    if basis == "context":
        notes.append("Context-only review measures expected content. PDF parsing and layout were not checked.")
    if requirements is not None:
        notes.append("Keyword matches cover recognized skill mentions only. Review unresolved requirements and qualifiers.")
    return tuple(notes)


def _artifact_observations(
    pdf: Extraction | None, docx: Extraction | None,
) -> dict[str, Measurement]:
    pages = pdf.pages if pdf is not None else None
    result = {**_artifact_checks("pdf", pdf), **_artifact_checks("docx", docx)}
    result["pdf_page_count"] = (
        Measurement(pages.status, pages.value) if pages is not None else Measurement("not_applicable")
    )
    return result


def evaluate_ats(
    variant_id: str, context: Extraction, canonical: dict[str, dict[str, object]],
    *, pdf: Extraction | None = None, docx: Extraction | None = None,
    job: Extraction | None = None,
) -> ATSChecks:
    """Evaluate one variant, for example evaluate_ats('baseline', context, canonical, pdf=pdf)."""
    groups = canonical_skill_groups(canonical["profile"])
    evidence = classify_inventory(groups, canonical)
    projection, notes = _projection(context)
    artifacts = {"pdf": pdf, "docx": docx}
    comparisons = _document_comparisons(artifacts, projection)
    primary = pdf if pdf is not None else docx
    basis, text, status = _visible_input(primary, context, projection)
    visibility = _visibility(text, projection, basis, groups, evidence)
    requirements, job_checks = _job_checks(job, groups, visibility, status)
    measurements = {
        **_artifact_observations(pdf, docx),
        **_structure_checks(context, projection, comparisons.get(basis), primary),
        "visible_canonical_skill_coverage": _skill_measurement(visibility, status),
        **job_checks,
    }
    headings = {key: recognized_headings(item.text) for key, item in artifacts.items()
                if item is not None and item.text is not None}
    inputs = (context, pdf, docx, job)
    return ATSChecks(variant_id, basis, measurements, headings, comparisons, visibility,
                     requirements, _limitations(inputs, basis, notes, requirements),
                     _fingerprints(variant_id, inputs))
