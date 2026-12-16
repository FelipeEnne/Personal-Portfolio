"""Validate untrusted Codex result envelopes against their issued review packet."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

from resume.evaluation.contracts import ContractError, parse_json, validate_contract
from resume.evaluation.evidence_resolver import EvidenceResolutionError
from resume.evaluation.packets import ROLE_CRITERIA, redact, wire
from resume.evaluation.prepare import PreparedEvaluation, PreparedVariant
from resume.evaluation.scoring import Assessment


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")
_INDEX = re.compile(r"0|[1-9][0-9]{0,6}")


class AgentOutputError(ValueError):
    """A role result could not be validated against its packet."""


@dataclass(frozen=True)
class AcceptedResult:
    """Validated role output plus optional scoring and downstream payloads."""

    status: str
    findings: tuple[dict[str, object], ...]
    assessments: dict[str, Assessment]
    limitations: tuple[str, ...]
    proposals: tuple[dict[str, object], ...]
    summary: dict[str, object] | None


def _read_payload(payload: object, maximum: int) -> dict[str, object]:
    try:
        if isinstance(payload, bytes):
            encoded = payload
        elif isinstance(payload, str):
            encoded = payload.encode("utf-8")
        else:
            encoded = wire(payload)
        if len(encoded) > maximum:
            raise AgentOutputError("Agent result exceeds the configured byte limit.")
        result = parse_json(encoded)
        if not isinstance(result, dict):
            raise AgentOutputError("Expected a JSON agent envelope.")
    except (TypeError, ValueError, RecursionError) as error:
        if isinstance(error, AgentOutputError):
            raise
        raise AgentOutputError("Agent result is not valid bounded JSON.") from None
    return result


def _approval_location(location: str, packet: dict[str, object]) -> bool:
    if not location.startswith("/") or len(location) > 180:
        return False
    for row in cast(list[dict[str, object]], packet["resume"]):
        field = cast(str, row["location"])
        if location == field:
            return True
        if location.startswith(field + "/"):
            return _inside(location[len(field) + 1:].split("/"), row["content"])
        if field.startswith(location + "/"):
            return True
    return False


def _inside(parts: list[str], value: object) -> bool:
    for token in parts:
        if isinstance(value, dict) and token in value and token not in {".", ".."}:
            value = value[token]
        elif isinstance(value, list) and _INDEX.fullmatch(token) and int(token) < len(value):
            value = value[int(token)]
        else:
            return False
    return True


def _artifact_location(location: str, variant: PreparedVariant, role: str) -> bool:
    if role not in {"ats", "evidence"}:
        return False
    kind, separator, value = location.partition(":")
    artifact = variant.pdf if kind == "pdf" else variant.docx if kind == "docx" else None
    if not separator or artifact is None or artifact.text is None or artifact.status != "measured":
        return False
    if value == "text":
        return True
    match = re.fullmatch(r"line:([1-9][0-9]{0,6})", value)
    return match is not None and int(match[1]) <= len(artifact.text.splitlines())


def _validate_references(
    refs: object, packet: dict[str, object], run: PreparedEvaluation,
) -> None:
    supplied = {wire(row["reference"]) for row in cast(list[dict[str, object]], packet["evidence"])}
    for ref in cast(list[dict[str, object]], refs):
        try:
            run.snapshot.resolve(ref, expected_revision=run.snapshot.revision)
        except EvidenceResolutionError:
            raise AgentOutputError("Agent citation is not an authentic canonical field.") from None
        if wire(ref) not in supplied:
            raise AgentOutputError("Agent citation is outside the packet's evidence scope.")


def _validate_findings(
    result: dict[str, object], packet: dict[str, object], run: PreparedEvaluation,
    variant: PreparedVariant, used_ids: set[str],
) -> tuple[dict[str, object], ...]:
    role = cast(str, packet["agent_role"])
    rows = cast(list[dict[str, object]], result["findings"])
    if role not in ROLE_CRITERIA or (role in {"supervisor", "improvement"} and rows):
        raise AgentOutputError("This role cannot introduce specialist findings.")
    requirements = {row["id"] for row in cast(list[dict[str, object]], packet["requirements"])}
    local_ids: set[str] = set()
    for row in rows:
        ident = cast(str, row["id"])
        if not _ID.fullmatch(ident) or ident in local_ids or ident in used_ids:
            raise AgentOutputError("Finding ID is invalid or duplicated in this variant.")
        local_ids.add(ident)
        _validate_finding(row, packet, run, variant, requirements)
    return tuple(rows)


def _validate_finding(
    row: dict[str, object], packet: dict[str, object], run: PreparedEvaluation,
    variant: PreparedVariant, requirements: set[object],
) -> None:
    role = cast(str, packet["agent_role"])
    if row["criterion"] not in ROLE_CRITERIA[role] or row["criterion"] not in run.rubric.criteria:
        raise AgentOutputError("Finding criterion is not assigned to this role.")
    location = cast(str, row.get("resume_location", ""))
    if role == "evidence" and not location:
        raise AgentOutputError("Evidence findings require a resume location.")
    if location and not (_approval_location(location, packet) or _artifact_location(location, variant, role)):
        raise AgentOutputError("Finding location is outside the reviewed resume scope.")
    if "requirement_id" in row and row["requirement_id"] not in requirements:
        raise AgentOutputError("Unknown or omitted posting requirement reference.")
    rationale = cast(str, row["rationale"])
    if redact(rationale, variant) != rationale or len(rationale) > 1600:
        raise AgentOutputError("Finding rationale contains private details or exceeds its limit.")
    _validate_references(row["evidence_references"], packet, run)


def _assess(
    values: object, findings: tuple[dict[str, object], ...], packet: dict[str, object], run: PreparedEvaluation,
) -> dict[str, Assessment]:
    if not isinstance(values, dict):
        raise AgentOutputError("Expected assessments keyed by qualitative rubric criterion.")
    results = {}
    links = {row["id"]: row["criterion"] for row in findings}
    for name, value in values.items():
        criterion = run.rubric.criteria.get(name)
        if name not in ROLE_CRITERIA[cast(str, packet["agent_role"])] or criterion is None or criterion.source != "qualitative":
            raise AgentOutputError("An agent cannot measure this criterion or replace a deterministic result.")
        if not isinstance(value, dict) or set(value) != {"anchor", "finding_ids"}:
            raise AgentOutputError("Expected an anchor and supporting finding IDs.")
        anchor, ids = value["anchor"], value["finding_ids"]
        if type(anchor) is not int or anchor not in criterion.anchors:
            raise AgentOutputError("Qualitative measurements must use an existing rubric anchor.")
        if not isinstance(ids, list) or not ids or any(not isinstance(item, str) or links.get(item) != name for item in ids):
            raise AgentOutputError("Each qualitative anchor requires a finding for that criterion.")
        results[name] = Assessment("measured", anchor)
    return results


def _downstream(
    envelope: dict[str, object], packet: dict[str, object],
) -> tuple[tuple[dict[str, object], ...], dict[str, object] | None]:
    role = packet["agent_role"]
    proposals = envelope.get("proposals", [])
    summary = envelope.get("summary")
    if not isinstance(proposals, list) or any(not isinstance(row, dict) for row in proposals):
        raise AgentOutputError("Expected proposal objects from the Improvement role.")
    if ("proposals" in envelope and role != "improvement") or (summary is not None and role != "supervisor"):
        raise AgentOutputError("Unexpected downstream payload for this role.")
    if summary is not None:
        _validate_summary(summary, packet)
    return tuple(proposals), cast(dict[str, object] | None, summary)


def _validate_summary(summary: object, packet: dict[str, object]) -> None:
    fields = {"strengths", "weaknesses", "duplicates", "disagreements", "proposal_ids"}
    if not isinstance(summary, dict) or set(summary) != fields:
        raise AgentOutputError("Expected a Supervisor summary of attributed IDs and groups.")
    ids = {row["finding"]["id"] for row in cast(list[dict], packet["findings"])}
    proposals = {row["id"] for row in cast(list[dict[str, object]], packet["pending_proposals"])}
    for key in ("strengths", "weaknesses", "proposal_ids"):
        _validate_ids(summary[key], proposals if key == "proposal_ids" else ids)
    for key in ("duplicates", "disagreements"):
        if not isinstance(summary[key], list):
            raise AgentOutputError("Expected Supervisor finding groups.")
        for group in summary[key]:
            _validate_ids(group, ids, minimum=2)


def _validate_ids(values: object, allowed: set[object], minimum: int = 0) -> None:
    if not isinstance(values, list) or len(values) < minimum or any(
        not isinstance(value, str) or value not in allowed for value in values
    ) or len(set(values)) != len(values):
        raise AgentOutputError("Supervisor summary cites unknown or duplicate identifiers.")


def _check_identity(
    payload: object, packet: dict[str, object], maximum: int,
) -> tuple[dict[str, object], dict[str, object]]:
    envelope = _read_payload(payload, maximum)
    if set(envelope) - {"binding", "result", "assessments", "proposals", "summary"} or envelope.get("binding") != packet["binding"]:
        raise AgentOutputError("Agent result does not bind to this evaluation packet.")
    result = envelope.get("result")
    try:
        validate_contract("agent-result", result)
    except ContractError as error:
        raise AgentOutputError(str(error)) from None
    result = cast(dict[str, object], result)
    if any(result[name] != packet[name] for name in ("agent_role", "variant_id")):
        raise AgentOutputError("Agent identity does not match the scheduled role and variant.")
    if result["status"] != "completed" and any(envelope.get(key) for key in ("assessments", "proposals", "summary")):
        raise AgentOutputError("An incomplete result cannot submit measurements or changes.")
    return envelope, result


def validate_agent_output(
    payload: object, packet: dict[str, object], run: PreparedEvaluation,
    variant: PreparedVariant, used_ids: set[str], *, max_bytes: int,
) -> AcceptedResult:
    """Validate a result envelope before adding it to the evaluation."""
    envelope, result = _check_identity(payload, packet, max_bytes)
    findings = _validate_findings(result, packet, run, variant, used_ids)
    _validate_references(result["evidence_references"], packet, run)
    assessments = _assess(envelope.get("assessments", {}), findings, packet, run)
    proposals, summary = _downstream(envelope, packet)
    limitations = tuple(redact(line, variant) for line in cast(list[str], result["limitations"]))
    return AcceptedResult(cast(str, result["status"]), findings, assessments, limitations, proposals, summary)
