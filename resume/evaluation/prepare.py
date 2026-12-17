"""Prepare one private evaluation snapshot and run existing deterministic checks."""

from __future__ import annotations

import hashlib
import re
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import yaml

from resume.evaluation.checks.ats import ATSChecks, evaluate_ats
from resume.evaluation.checks.evidence import EvidenceChecks, evaluate_evidence
from resume.evaluation.checks.extraction import Extraction, InputKind, extract_snapshot
from resume.evaluation.checks.job_match import JobMatchChecks, JobMatchVariant, evaluate_job_match
from resume.evaluation.checks.recruiter import RecruiterChecks, evaluate_recruiter
from resume.evaluation.checks.technical import TechnicalChecks, evaluate_technical
from resume.evaluation.contracts import validate_contract
from resume.evaluation.evidence_resolver import CanonicalSnapshot, _CanonicalYamlLoader, load_canonical_snapshot
from resume.evaluation.paths import BoundaryError
from resume.evaluation.revision_store import read_evaluation_input
from resume.evaluation.scoring import Assessment, Rubric, load_rubric


ROOT = Path(__file__).resolve().parents[2]
JOB_CRITERIA = {"required_coverage", "preferred_coverage"}


@dataclass(frozen=True)
class _Binding:
    path: str
    kind: str
    variant_id: str | None
    digest: str | None

    def fingerprint(self) -> dict[str, str] | None:
        if self.digest is None:
            return None
        result = {"kind": self.kind, "sha256": self.digest}
        if self.variant_id is not None:
            result["variant_id"] = self.variant_id
        return result


@dataclass(frozen=True, repr=False)
class PreparedVariant:
    """The local context and its deterministic specialist observations."""

    id: str
    context: Extraction
    pdf: Extraction | None
    docx: Extraction | None
    ats: ATSChecks
    recruiter: RecruiterChecks
    technical: TechnicalChecks
    evidence: EvidenceChecks
    job_match: JobMatchChecks

    def checks(self) -> dict[str, ATSChecks | RecruiterChecks | TechnicalChecks | EvidenceChecks | JobMatchChecks]:
        """Return the existing check objects by role, for example checks()['ats']."""
        return {
            "ats": self.ats, "recruiter": self.recruiter, "technical": self.technical,
            "evidence": self.evidence, "job_match": self.job_match,
        }

    def assessments(self) -> dict[str, Assessment]:
        """Collect deterministic scoring inputs without counting ATS job coverage twice."""
        result = {name: item for name, item in self.ats.rubric_assessments().items() if name not in JOB_CRITERIA}
        for role, checks in self.checks().items():
            if role != "ats":
                result.update(checks.rubric_assessments())
        return result


@dataclass(frozen=True, repr=False)
class PreparedEvaluation:
    """Private run inputs. Agents receive limited packets, never this object."""

    root: Path
    request: dict[str, object]
    target_mode: str
    profile: dict[str, str]
    snapshot: CanonicalSnapshot
    rubric: Rubric
    variants: dict[str, PreparedVariant]
    bindings: tuple[_Binding, ...]

    def fingerprints(self, variant_id: str | None = None) -> list[dict[str, str]]:
        """Return fresh report fingerprints, optionally scoped to one variant."""
        return [
            item for binding in self.bindings
            if (variant_id is None or binding.variant_id in (None, variant_id))
            and (item := binding.fingerprint()) is not None
        ]

    def assert_current(self) -> None:
        """Reject any changed source or canonical snapshot before using results."""
        load_canonical_snapshot(self.root / "career", expected_revision=self.snapshot.revision)
        for binding in self.bindings:
            payload = read_evaluation_input(self.root, binding.path, binding.kind, optional=True)
            digest = hashlib.sha256(payload).hexdigest() if payload is not None else None
            if digest != binding.digest:
                raise BoundaryError(f"Stale {binding.kind} input; prepare a new evaluation.")


def _load(
    root: Path, path: str, kind: str, variant: str | None, bindings: list[_Binding],
    *, optional: bool = False,
) -> bytes | None:
    payload = read_evaluation_input(root, path, kind, optional=optional)
    digest = hashlib.sha256(payload).hexdigest() if payload is not None else None
    bindings.append(_Binding(path, kind, variant, digest))
    return payload


def _extract(
    root: Path, path: str, kind: InputKind, variant: str | None, bindings: list[_Binding],
    *, optional: bool = False,
) -> Extraction:
    payload = _load(root, path, kind, variant, bindings, optional=optional)
    if payload is None:
        return Extraction(kind, "failed", limitations=(f"Requested {kind} artifact was missing.",))
    parsed = extract_snapshot(payload, kind)
    if not optional and parsed.status != "measured":
        raise BoundaryError(f"Required {kind} input could not be validated.")
    return parsed


def _profile_target(payload: bytes, profile_id: str, language: str) -> dict[str, str]:
    try:
        meta = yaml.load(payload, Loader=_CanonicalYamlLoader)["resume_profile"]
        if meta["id"] == profile_id:
            title, summary = meta["title"][language], meta["summary"][language]
            other = "pt" if language == "en" else "en"
            other_title, other_summary = meta["title"][other], meta["summary"][other]
            if all(isinstance(item, str) and item.strip() for item in (title, summary, other_title, other_summary)):
                return {"id": profile_id, "title": title, "summary": summary,
                        "other_language_title": other_title, "other_language_summary": other_summary}
    except (ValueError, TypeError, KeyError, yaml.YAMLError):
        pass
    raise BoundaryError("Expected an approved bilingual profile matching the requested ID.")


def _target(
    root: Path, request: dict[str, object], bindings: list[_Binding],
) -> tuple[str, Extraction | None, dict[str, str]]:
    if "job_description_path" in request:
        job = _extract(root, cast(str, request["job_description_path"]), "job_description", None, bindings)
        return "job", job, {}
    if "profile_id" in request:
        profile = cast(str, request["profile_id"])
        if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", profile) is None:
            raise BoundaryError("Expected a valid profile ID.")
        payload = _load(root, f"resume/config/profiles/{profile}.yaml", "profile_config", None, bindings)
        return "profile", None, _profile_target(cast(bytes, payload), profile, cast(str, request["report_language"]))
    return "default", None, {}


def _variant_inputs(
    root: Path, variant: dict[str, str], bindings: list[_Binding],
) -> tuple[Extraction, Extraction | None, Extraction | None]:
    ident = variant["id"]
    context = _extract(root, variant["context_path"], "context", ident, bindings)
    pdf = _extract(root, variant["pdf_path"], "pdf", ident, bindings, optional=True) if "pdf_path" in variant else None
    docx = _extract(root, variant["docx_path"], "docx", ident, bindings, optional=True) if "docx_path" in variant else None
    return context, pdf, docx


@dataclass(frozen=True, repr=False)
class _LocalChecks:
    context: Extraction
    pdf: Extraction | None
    docx: Extraction | None
    ats: ATSChecks
    technical: TechnicalChecks
    evidence: EvidenceChecks
    recruiter: RecruiterChecks


def _check_variant(
    ident: str, inputs: tuple[Extraction, Extraction | None, Extraction | None],
    canonical: dict[str, dict[str, object]], snapshot: CanonicalSnapshot, job: Extraction | None,
) -> _LocalChecks:
    context, pdf, docx = inputs
    ats = evaluate_ats(ident, context, canonical, pdf=pdf, docx=docx, job=job)
    return _LocalChecks(
        context, pdf, docx, ats, evaluate_technical(ident, context, canonical),
        evaluate_evidence(ident, context, snapshot, expected_revision=snapshot.revision, ats=ats),
        evaluate_recruiter(ident, context, document=pdf or docx),
    )


def _prepare_variants(
    root: Path, request: dict[str, object], bindings: list[_Binding],
    snapshot: CanonicalSnapshot, job: Extraction | None,
) -> dict[str, PreparedVariant]:
    canonical = snapshot.canonical_data()
    local = {
        row["id"]: _check_variant(row["id"], _variant_inputs(root, row, bindings), canonical, snapshot, job)
        for row in cast(list[dict[str, str]], request["variants"])
    }
    matches = evaluate_job_match(request, [
        JobMatchVariant(key, item.context, item.ats, item.technical)
        for key, item in local.items()
    ], canonical, job=job)
    return {
        key: PreparedVariant(
            key, item.context, item.pdf, item.docx, item.ats, item.recruiter,
            item.technical, item.evidence, match,
        )
        for (key, item), match in zip(local.items(), matches, strict=True)
    }


def prepare_evaluation(request: object, *, root: Path = ROOT) -> PreparedEvaluation:
    """Read approved inputs and run the deterministic phase of an evaluation."""
    validate_contract("evaluation-request", request)
    verified = deepcopy(cast(dict[str, object], request))
    ids = [row["id"] for row in cast(list[dict[str, str]], verified["variants"])]
    if len(ids) != len(set(ids)) or any(len(ident) > 64 or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", ident) is None for ident in ids):
        raise BoundaryError("Expected distinct safe variant IDs.")
    root = Path(root).absolute()
    snapshot = load_canonical_snapshot(root / "career")
    bindings: list[_Binding] = []
    target_mode, job, profile = _target(root, verified, bindings)
    variants = _prepare_variants(root, verified, bindings, snapshot, job)
    prepared = PreparedEvaluation(root, verified, target_mode, profile, snapshot, load_rubric(), variants, tuple(bindings))
    prepared.assert_current()
    return prepared
