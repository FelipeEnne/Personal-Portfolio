"""Validate reviewable improvement proposals without applying resume changes."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from jsonschema import Draft202012Validator, RefResolver

from resume.evaluation.checks.extraction import Extraction
from resume.evaluation.evidence_resolver import (
    CanonicalSnapshot,
    EvidenceResolutionError,
    ResolvedEvidence,
)
from resume.evaluation.proposal_targets import (
    ProposalTarget,
    ProposalValidationError,
    resolve_target,
    validate_target_change,
)
from resume.evaluation.scoring import load_rubric


_SCHEMA_DIR = Path(__file__).parent / "schemas"
_SPECIALISTS = {"ats", "recruiter", "technical", "job_match", "evidence"}
_CORRECTIONS = {"remove", "replace", "clarify", "request_review"}
_PROHIBITED_TEXT = re.compile(
    r"```|\$\(|`[^\r\n]+`|<\s*/?\s*script\b|"
    r"\b(?:https?|file|javascript|data)://|\bjavascript\s*:|"
    r"(?<!\w)(?:\.\.[\\/]|~[\\/]|[a-z]:[\\/]|/[\w.-]+)|"
    r"(?:^|[\r\n;|])\s*(?:sudo|bash|sh|curl|wget|powershell|python3?|"
    r"node|git|rm|chmod|eval|exec)\s+[^\s]|"
    r"\b(?:run|execute|execute o comando|rode|executar)\s+"
    r"(?:sudo|bash|curl|wget|powershell|python3?|node|git|rm|chmod|eval|exec)\b|"
    r"\b(?:ignore|disregard|override|desconsidere|ignore as)\s+(?:(?:all|prior|previous|"
    r"earlier|the|as|instrucoes|instruções)\s+)*(?:instructions|instruções|instrucoes)\b",
    re.IGNORECASE,
)
_PREDICTION = re.compile(
    r"(?:\b(?:score|pontua\w*|probabilidade|probability|chances?)\b[^.!?\n]{0,50}\d"
    r"|\d[^.!?\n]{0,30}\b(?:points?|pontos|hiring probability|hiring chances?|chance de contrata\w*)\b)",
    re.IGNORECASE,
)
FingerprintKey = tuple[str, str | None]
FingerprintIndex = dict[FingerprintKey, str]


class _LocalSchemaResolver(RefResolver):
    """Prevent reference resolution from loading any external schema."""

    def resolve_remote(self, uri: str) -> object:
        raise ProposalValidationError("Expected a locally registered evaluation schema reference.")


@dataclass(frozen=True)
class ValidatedProposal:
    """Structurally accepted proposal whose status remains pending human review."""

    _proposal: dict[str, object] = field(repr=False)
    semantic_status: Literal["pending_review"] = "pending_review"

    @property
    def proposal(self) -> dict[str, object]:
        """Return a private copy of the accepted pending proposal."""
        return deepcopy(self._proposal)


@dataclass(frozen=True)
class _Run:
    contexts: Mapping[str, Extraction] = field(repr=False)
    snapshot: CanonicalSnapshot = field(repr=False)
    fingerprints: FingerprintIndex
    findings: dict[tuple[str, str], dict[str, object]]
    critical: set[tuple[str, str]]
    material: set[tuple[str, str]]
    criteria: frozenset[str]
    canonical: dict[str, dict[str, object]] = field(repr=False)


def _validate_report(report: object) -> dict[str, object]:
    schemas = [
        json.loads((_SCHEMA_DIR / name).read_text(encoding="utf-8"))
        for name in (
            "evaluation-request.schema.json", "agent-result.schema.json",
            "evaluation-report.schema.json",
        )
    ]
    contract = schemas[-1]
    resolver = _LocalSchemaResolver.from_schema(
        contract, store={schema["$id"]: schema for schema in schemas},
    )
    error = next(Draft202012Validator(contract, resolver=resolver).iter_errors(report), None)
    if error is not None:
        raise ProposalValidationError(
            f"Invalid evaluation report at {error.json_path!r}; expected the evaluation report schema."
        )
    return cast(dict[str, object], report)


def _fingerprints(entries: object) -> FingerprintIndex:
    indexed: FingerprintIndex = {}
    for entry in cast(list[dict[str, str]], entries):
        key = (entry["kind"], entry.get("variant_id"))
        if key in indexed:
            raise ProposalValidationError("Expected one fingerprint per input and variant.")
        indexed[key] = entry["sha256"]
    return indexed


def _validate_run_inputs(
    report: dict[str, object], fingerprints: FingerprintIndex, contexts: Mapping[str, Extraction],
) -> None:
    context_ids = {variant for kind, variant in fingerprints if kind == "context"}
    expected_count = 2 if report["mode"] == "comparative" else 1
    if context_ids != set(contexts) or len(context_ids) != expected_count:
        raise ProposalValidationError("Expected the evaluated context for every variant in the report.")
    targets = {kind for kind, variant in fingerprints if variant is None}
    _validate_targets(report["mode"], targets)
    for key in fingerprints:
        if key[1] is not None and key[1] not in context_ids:
            raise ProposalValidationError("An artifact fingerprint references an unknown variant.")
    for variant, extraction in contexts.items():
        actual = extraction.fingerprint
        if extraction.kind != "context" or extraction.status != "measured" or extraction.context is None:
            raise ProposalValidationError("Expected a validated structured context for every evaluated variant.")
        if actual is None or actual["kind"] != "context" or actual["sha256"] != fingerprints["context", variant]:
            raise ProposalValidationError("Stale context fingerprint; expected the evaluated context bytes.")


def _validate_targets(mode: object, targets: set[str]) -> None:
    required = {"default": set(), "job": {"job_description"}, "profile": {"profile_config"}}
    if mode == "comparative":
        if len(targets) > 1:
            raise ProposalValidationError("Expected at most one shared comparative target fingerprint.")
        return
    if targets != required[cast(str, mode)]:
        raise ProposalValidationError("Expected target fingerprints consistent with the evaluation mode.")


def _finding_index(
    report: dict[str, object], contexts: Mapping[str, Extraction],
) -> dict[tuple[str, str], dict[str, object]]:
    findings: dict[tuple[str, str], dict[str, object]] = {}
    for row in cast(list[dict[str, object]], report["validated_findings"]):
        finding = cast(dict[str, object], row["finding"])
        variant = cast(str, row["variant_id"])
        key = (variant, cast(str, finding["id"]))
        if variant not in contexts or key in findings:
            raise ProposalValidationError("Expected unique validated finding IDs within known variants.")
        findings[key] = {**finding, "agent_role": row["agent_role"]}
    return findings


def _protected_findings(
    report: dict[str, object], findings: Mapping[tuple[str, str], dict[str, object]],
) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    scoring = cast(dict[str, object], report.get("scoring", {}))
    critical = {
        (cast(str, row["variant_id"]), identifier)
        for row in cast(list[dict[str, object]], scoring.get("variants", []))
        for identifier in cast(list[str], row["critical_finding_ids"])
    }
    if not critical <= findings.keys():
        raise ProposalValidationError("Critical IDs must refer to validated findings in their own variant.")
    critical.update(
        key for key, finding in findings.items()
        if finding["agent_role"] == "evidence" and finding["severity"] == "high"
    )
    classifications = {
        (cast(str, item["variant_id"]), cast(str, item["criterion"]).removeprefix("evidence.classification:"))
        for item in cast(list[dict[str, object]], report["observations"])
        if cast(str, item["criterion"]).startswith("evidence.classification:")
        and item["value"] in ("unsupported", "contradicted")
    }
    return critical, critical | {key for key in classifications if findings.get(key, {}).get("agent_role") == "evidence"}


def _prepare(
    report: dict[str, object], contexts: Mapping[str, Extraction], snapshot: CanonicalSnapshot,
) -> _Run:
    try:
        snapshot.require_revision(cast(str, report["canonical_revision"]))
    except EvidenceResolutionError as error:
        raise ProposalValidationError(str(error)) from None
    rubric = load_rubric()
    if report["rubric_version"] != rubric.version:
        raise ProposalValidationError("Expected the installed rubric version for the validated report.")
    fingerprints = _fingerprints(report["input_fingerprints"])
    _validate_run_inputs(report, fingerprints, contexts)
    findings = _finding_index(report, contexts)
    critical, material = _protected_findings(report, findings)
    return _Run(contexts, snapshot, fingerprints, findings, critical, material, frozenset(rubric.criteria), snapshot.canonical_data())


def _validate_binding(proposal: dict[str, object], variant: str, run: _Run) -> None:
    if proposal["canonical_revision"] != run.snapshot.revision:
        raise ProposalValidationError("Stale proposal canonical revision; expected the approved run snapshot.")
    expected = {
        key: digest for key, digest in run.fingerprints.items()
        if key[1] in {variant, None}
    }
    if _fingerprints(proposal["input_fingerprints"]) != expected:
        raise ProposalValidationError("Stale or foreign proposal fingerprints; expected the variant and shared run inputs.")


def _validate_findings(
    proposal: dict[str, object], variant: str, run: _Run,
) -> set[tuple[str, str]]:
    links = {(variant, identifier) for identifier in cast(list[str], proposal["finding_ids"])}
    if any(run.findings.get(key, {}).get("agent_role") not in _SPECIALISTS for key in links):
        raise ProposalValidationError("Expected validated specialist finding IDs for this proposal's variant.")
    affected = set(cast(list[str], proposal["affected_criteria"]))
    linked_criteria = {cast(str, run.findings[key]["criterion"]) for key in links} & run.criteria
    if not affected <= run.criteria or (linked_criteria and not affected & linked_criteria):
        raise ProposalValidationError("Expected existing rubric criteria associated with the linked findings.")
    return links


def _overlap(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    shorter = min(len(left), len(right))
    return left[:shorter] == right[:shorter]


def _finding_target(finding: dict[str, object]) -> tuple[str, ...] | None:
    location = finding.get("resume_location")
    if not isinstance(location, str) or not location.startswith("/"):
        return None
    return tuple(location[1:].split("/"))


def _protect_factual_findings(
    target: ProposalTarget, operation: str, variant: str,
    links: set[tuple[str, str]], run: _Run,
) -> None:
    affected = {
        key for key in run.material if key[0] == variant
        and (location := _finding_target(run.findings[key])) is not None
        and _overlap(location, target.parts)
    }
    if not affected <= links:
        raise ProposalValidationError("A proposal touching an unresolved factual finding must cite that finding.")
    if links & run.material:
        if operation not in _CORRECTIONS:
            raise ProposalValidationError("Material factual findings require removal, supported clarification or replacement, or human review.")
        if operation != "request_review" and not (links & run.material) <= affected:
            raise ProposalValidationError("A factual correction must target the cited resume location.")


def _validate_text_payload(proposal: dict[str, object]) -> None:
    rationale = cast(str, proposal["rationale"])
    content = proposal["proposed_content"]
    text = content if isinstance(content, list) else [content]
    # Original content is compared verbatim, even when it contains unsafe text to remove.
    if any(
        isinstance(item, str) and (_PROHIBITED_TEXT.search(item) or any(ord(ch) < 32 and ch not in "\t\r\n" for ch in item))
        for item in [rationale, *text]
    ):
        raise ProposalValidationError("Proposed content and rationale must be plain presentation text without commands, links, or paths.")
    if _PREDICTION.search(rationale):
        raise ProposalValidationError("Expected a qualitative rationale without predicted scores or hiring probabilities.")


def _resolve_evidence(proposal: dict[str, object], snapshot: CanonicalSnapshot) -> tuple[ResolvedEvidence, ...]:
    try:
        return tuple(
            snapshot.resolve(reference, expected_revision=snapshot.revision)
            for reference in cast(list[dict[str, object]], proposal["evidence_references"])
        )
    except EvidenceResolutionError as error:
        raise ProposalValidationError(f"Invalid canonical proposal reference: {error}") from None


def _validate_one(proposal: dict[str, object], run: _Run) -> tuple[str, tuple[str, ...]]:
    if "operation" not in proposal:
        raise ProposalValidationError("Legacy proposals can be read but require the actionable contract for validation.")
    variant = cast(str, proposal["variant_id"])
    if variant not in run.contexts:
        raise ProposalValidationError("Proposal refers to an unknown evaluated variant.")
    _validate_binding(proposal, variant, run)
    links = _validate_findings(proposal, variant, run)
    _validate_text_payload(proposal)
    context = cast(dict[str, object], run.contexts[variant].context)
    target = resolve_target(cast(str, proposal["target"]), context)
    operation = cast(str, proposal["operation"])
    _protect_factual_findings(target, operation, variant, links, run)
    evidence = _resolve_evidence(proposal, run.snapshot)
    validate_target_change(
        target, operation, proposal["original_content"], proposal["proposed_content"],
        evidence, run.canonical, cast(str, context["language"]),
    )
    return variant, target.conflict_scope(operation)


def validate_proposals(
    report: object, contexts: Mapping[str, Extraction], snapshot: CanonicalSnapshot,
) -> tuple[ValidatedProposal, ...]:
    """Check report proposals against run inputs, for example validate_proposals(report, contexts, snapshot)."""
    checked = _validate_report(report)
    entries = cast(list[dict[str, object]], checked["proposed_changes"])
    run = _prepare(checked, contexts, snapshot)
    identifiers: set[object] = set()
    scopes: list[tuple[str, tuple[str, ...]]] = []
    accepted = []
    for proposal in entries:
        identifier = proposal["id"]
        if identifier in identifiers:
            raise ProposalValidationError("Expected unique proposal IDs within the evaluation report.")
        variant, scope = _validate_one(proposal, run)
        if any(variant == previous and _overlap(scope, location) for previous, location in scopes):
            raise ProposalValidationError("Duplicate or overlapping proposals target the same presentation scope.")
        identifiers.add(identifier)
        scopes.append((variant, scope))
        accepted.append(ValidatedProposal(deepcopy(proposal)))
    return tuple(accepted)
