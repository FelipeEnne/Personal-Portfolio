"""Evaluate canonical consistency and surface unresolved approval blockers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, TypedDict, cast

from resume.evaluation.checks import ReportObservation
from resume.evaluation.checks.ats import ATSChecks
from resume.evaluation.checks.claim_verification import ClaimCheck, profile_claims, record_claims
from resume.evaluation.checks.evidence_technologies import technology_claims
from resume.evaluation.checks.extraction import Extraction
from resume.evaluation.checks.technical import evaluate_technical
from resume.evaluation.evidence_resolver import CanonicalReference, CanonicalSnapshot
from resume.evaluation.scoring import Assessment, ScoreStatus, VariantAssessment
from resume.scripts.job.phrases import SKILL_EVIDENCE_SOURCES


_VARIANT_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_ARTIFACT_FIELD = re.compile(r"/(?:title|summary|experiences/[0-9]+)")


class EvidenceFinding(TypedDict):
    id: str
    criterion: str
    severity: str
    rationale: str
    resume_location: str
    evidence_references: list[CanonicalReference]


class AttributedEvidenceFinding(TypedDict):
    agent_role: str
    variant_id: str
    finding: EvidenceFinding


@dataclass(frozen=True)
class EvidenceChecks:
    """Canonical claim results suitable for the report and scoring contracts."""

    variant_id: str
    canonical_revision: str
    context_status: ScoreStatus
    claims: tuple[ClaimCheck, ...]
    limitations: tuple[str, ...]

    @property
    def critical_finding_ids(self) -> tuple[str, ...]:
        """Identify unresolved critical claims for the existing approval gate."""
        return tuple(identifier for identifier, claim in self._numbered_claims() if claim.critical)

    def rubric_assessments(self) -> dict[str, Assessment]:
        """Provide deterministic claim_support and pending evidence_level_alignment."""
        matched, checked = _claim_counts(self.claims)
        if checked:
            support = Assessment("measured", 100 * matched / checked)
        else:
            support = Assessment("failed" if self.context_status == "failed" else "not_measured")
        return {"claim_support": support, "evidence_level_alignment": Assessment("not_measured")}

    def scoring_variant(
        self, other_assessments: Mapping[str, Assessment] | None = None,
        other_critical_ids: tuple[str, ...] = (),
    ) -> VariantAssessment:
        """Build a scoring input that retains this review's unresolved critical IDs."""
        assessments = self.rubric_assessments()
        assessments.update(
            (key, value) for key, value in (other_assessments or {}).items() if key != "claim_support"
        )
        return VariantAssessment(
            self.variant_id, assessments, tuple(dict.fromkeys((*other_critical_ids, *self.critical_finding_ids)))
        )

    def report_findings(self) -> list[AttributedEvidenceFinding]:
        """Export report-compatible findings without representing an agent execution."""
        return [
            {"agent_role": "evidence", "variant_id": self.variant_id, "finding": _finding(identifier, claim)}
            for identifier, claim in self._numbered_claims()
            if claim.status != "supported" or claim.basis == "presentation"
        ]

    def report_observations(self) -> list[ReportObservation]:
        """Expose exact denominators, unresolved states, and the scope of the check."""
        matched, checked = _claim_counts(self.claims)
        observed = self.context_status == "measured"
        values: dict[str, str | int | None] = {
            "evidence.context_status": self.context_status,
            "claim_support.numerator": matched if observed else None,
            "claim_support.denominator": checked if observed else None,
            "claim_support.unresolved": sum(
                claim.status in {"ambiguous", "not_verifiable", "partially_supported"} for claim in self.claims
            ) if observed else None,
            "evidence.critical_count": len(self.critical_finding_ids) if observed else None,
            "evidence.quantitative_claims": sum(claim.quantitative for claim in self.claims) if observed else None,
        }
        values.update({
            f"evidence.classification:{identifier}": claim.status
            for identifier, claim in self._numbered_claims()
            if claim.status != "supported" or claim.basis == "presentation"
        })
        return [{"variant_id": self.variant_id, "criterion": key, "value": value} for key, value in values.items()]

    def _numbered_claims(self) -> tuple[tuple[str, ClaimCheck], ...]:
        return tuple(
            (f"evidence-{self.variant_id}-{index}", claim)
            for index, claim in enumerate(self.claims, 1)
        )


def _claim_counts(claims: tuple[ClaimCheck, ...]) -> tuple[int, int]:
    decided = [
        claim.status for claim in claims
        if claim.status in {"supported", "unsupported", "contradicted"} and claim.basis != "artifact"
    ]
    return decided.count("supported"), len(decided)


def _finding(identifier: str, claim: ClaimCheck) -> EvidenceFinding:
    severity = {
        "supported": "info", "partially_supported": "low", "unsupported": "medium",
        "contradicted": "medium", "ambiguous": "medium", "not_verifiable": "low",
    }
    return {
        "id": identifier, "criterion": "claim_support",
        "severity": "high" if claim.critical else severity[claim.status],
        "rationale": claim.rationale, "resume_location": claim.location,
        "evidence_references": list(claim.references),
    }


def _context_claims(
    context: dict[str, object], snapshot: CanonicalSnapshot, canonical: dict[str, dict[str, object]],
) -> tuple[ClaimCheck, ...]:
    language = cast(str, context["language"])
    checks = list(profile_claims(context, snapshot, language))
    for _, key, section, _ in SKILL_EVIDENCE_SOURCES:
        records = cast(list[dict[str, object]], canonical[key][section])
        by_id = {item["id"]: item for item in records}
        for index, record in enumerate(cast(list[dict[str, object]], context[section])):
            checks.extend(
                record_claims(key, record, by_id.get(record["id"]), f"/{section}/{index}", snapshot, language)
            )
    return tuple(checks)


def _document_claims(ats: ATSChecks | None) -> tuple[ClaimCheck, ...]:
    if ats is None:
        return ()
    rows = []
    for kind, comparison in ats.context_comparisons.items():
        if kind not in {"pdf", "docx"}:
            continue
        paths = (*comparison.missing_identity, *comparison.missing_fields)
        rows.extend(
            ClaimCheck(
                f"{kind}:{path}", "artifact", "not_verifiable", "artifact",
                "Expected resume wording was not recovered. Extraction alone cannot establish a factual difference.",
            )
            for path in paths if _ARTIFACT_FIELD.fullmatch(path)
        )
    if ats.visibility_basis in {"pdf", "docx"} and ats.skills.document_only:
        rows.append(ClaimCheck(
            f"{ats.visibility_basis}:text", "artifact", "not_verifiable", "artifact",
            "Extracted technology terms differ from the structured context. Inspect the source wording before making a claim.",
        ))
    return tuple(rows)


def _usable_ats(variant_id: str, context: Extraction, ats: ATSChecks | None) -> bool:
    if ats is None or ats.variant_id != variant_id or context.fingerprint is None:
        return False
    return any(
        item["kind"] == "context" and item.get("variant_id") == variant_id
        and item["sha256"] == context.fingerprint["sha256"]
        for item in ats.fingerprints
    )


def evaluate_evidence(
    variant_id: str, context: Extraction, snapshot: CanonicalSnapshot, *,
    expected_revision: str, ats: ATSChecks | None = None,
) -> EvidenceChecks:
    """Check a variant against its canonical revision, for example expected_revision=snapshot.revision."""
    snapshot.require_revision(expected_revision)
    if _VARIANT_ID.fullmatch(variant_id) is None:
        raise ValueError("Expected a resume variant ID using lowercase letters, digits, and hyphens.")
    if context.kind != "context":
        raise ValueError(f"Evidence input {context.kind!r}; expected 'context'.")
    if context.context is None or context.status != "measured":
        status = "not_measured" if context.status == "measured" else context.status
        return EvidenceChecks(variant_id, snapshot.revision, status, (),
                              (*context.limitations, "Validated resume context is unavailable."))
    canonical = snapshot.canonical_data()
    technical = evaluate_technical(variant_id, context, canonical)
    claims = _context_claims(context.context, snapshot, canonical)
    experiences = cast(list[dict[str, object]], canonical["experiences"]["experiences"])
    claims += tuple(
        technology_claims(technical, snapshot, cast(str, context.context["language"]), experiences)
    )
    verified_ats = ats if _usable_ats(variant_id, context, ats) else None
    limitations = _limitations(context, ats, verified_ats)
    return EvidenceChecks(variant_id, snapshot.revision, "measured", claims + _document_claims(verified_ats), limitations)


def _limitations(context: Extraction, ats: ATSChecks | None, verified_ats: ATSChecks | None) -> tuple[str, ...]:
    notes = (*context.limitations, "Canonical agreement does not independently verify real-world facts.")
    if ats is not None and verified_ats is None:
        return (*notes, "Artifact observations lack a matching context fingerprint and were excluded.")
    if verified_ats is None or not verified_ats.context_comparisons:
        return (*notes, "Factual checks use the structured context; rendered wording was not verified.")
    return notes
