"""Read proposals and record individual human decisions in a private run."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from resume.evaluation.checks.extraction import Extraction, extract_snapshot
from resume.evaluation.contracts import parse_json, validate_contract, wire
from resume.evaluation.evidence_resolver import CanonicalSnapshot, load_canonical_snapshot
from resume.evaluation.paths import private_run_lock, read_output, require_report_markdown, write_immutable_json
from resume.evaluation.prepare import ROOT
from resume.evaluation.privacy import redact_private_text
from resume.evaluation.proposals import validate_proposals
from resume.evaluation.revision_store import read_evaluation_input, sha256_bytes


Row = dict[str, object]
Confirmation = Callable[[str, str], bool]
DECISIONS = ("approved", "rejected", "deferred")
_REPORT_LIMIT = 8 * 1024 * 1024


class ReviewError(ValueError):
    """An approval violates the private review contract."""


class StaleReview(ReviewError):
    """A previously reviewed input has changed."""


@dataclass(frozen=True, repr=False)
class ReviewReport:
    """Validated report bytes and their exact on-disk digest."""

    report: Row
    sha256: str

    def proposals(self) -> dict[str, Row]:
        """Return proposals indexed by a unique stable ID."""
        rows = cast(list[Row], self.report["proposed_changes"])
        by_id = {cast(str, row["id"]): row for row in rows}
        if len(by_id) != len(rows):
            raise ReviewError("Expected unique proposal IDs in the evaluation report.")
        return by_id


@dataclass(frozen=True, repr=False)
class DecisionRecord:
    """An immutable decision and its exact on-disk digest."""

    decision: Row
    sha256: str


@dataclass(frozen=True, repr=False)
class ReviewSession:
    """An immutable report bound to validated current inputs."""

    root: Path
    run_id: str
    request: Row
    source: ReviewReport
    snapshot: CanonicalSnapshot
    contexts: dict[str, Extraction]


def load_report(root: Path, run_id: str) -> ReviewReport:
    """Load report.json for a run, for example load_report(root, 'run-123')."""
    payload = cast(bytes, read_output(root, run_id, "report.json", _REPORT_LIMIT))
    require_report_markdown(root, run_id, _REPORT_LIMIT * 4)
    report = parse_json(payload)
    validate_contract("evaluation-report", report)
    checked = cast(Row, report)
    if checked["run_id"] != run_id:
        raise StaleReview("Report run ID does not match its directory.")
    return ReviewReport(checked, sha256_bytes(payload))


def _request_inputs(request: Row) -> list[tuple[str, str | None, str]]:
    variants = cast(list[dict[str, str]], request["variants"])
    if len({row["id"] for row in variants}) != len(variants):
        raise ReviewError("Expected distinct variant IDs in the original evaluation request.")
    inputs = [
        (kind, variant["id"], variant[key])
        for variant in variants
        for key, kind in (("context_path", "context"), ("docx_path", "docx"), ("pdf_path", "pdf"))
        if key in variant
    ]
    if "job_description_path" in request:
        inputs.append(("job_description", None, cast(str, request["job_description_path"])))
    if "profile_id" in request:
        inputs.append(("profile_config", None, f"resume/config/profiles/{request['profile_id']}.yaml"))
    return inputs


def _current_contexts(root: Path, request: Row, report: Row) -> dict[str, Extraction]:
    expected = {(row["kind"], row.get("variant_id")): row["sha256"] for row in cast(list[Row], report["input_fingerprints"])}
    contexts: dict[str, Extraction] = {}
    for kind, variant, path in _request_inputs(request):
        payload = read_evaluation_input(root, path, kind, optional=kind in {"pdf", "docx"})
        digest = sha256_bytes(payload) if payload is not None else None
        if expected.pop((kind, variant), None) != digest:
            raise StaleReview("An original context, artifact, or evaluation target has changed.")
        if kind == "context" and payload is not None:
            contexts[cast(str, variant)] = extract_snapshot(payload, "context")
    if expected:
        raise StaleReview("The original request is missing one or more fingerprinted inputs.")
    return contexts


def bind_review(root: Path, run_id: str, request: object, source: ReviewReport | None = None) -> ReviewSession:
    """Check that the original request, report, and canonical snapshot still agree."""
    validate_contract("evaluation-request", request)
    original = deepcopy(cast(Row, request))
    root = root.absolute()
    source = source or load_report(root, run_id)
    report = source.report
    if report["run_id"] != run_id or any(original[key] != report[key] for key in ("mode", "report_language")):
        raise StaleReview("Use the original request and report for this evaluation run.")
    snapshot = load_canonical_snapshot(root / "career")
    if snapshot.revision != report["canonical_revision"]:
        raise StaleReview("Canonical data changed after evaluation.")
    contexts = _current_contexts(root, original, report)
    validate_proposals(report, contexts, snapshot)
    return ReviewSession(root, run_id, original, source, snapshot, contexts)


def _decision_filename(proposal_id: str) -> str:
    return f"decision-{sha256_bytes(proposal_id.encode('utf-8'))}.json"


def application_filename(variant_id: str) -> str:
    """Return the immutable receipt filename for one evaluated variant."""
    return f"application-{sha256_bytes(variant_id.encode('utf-8'))}.json"


def _proposal_binding(report: ReviewReport, proposal: Row) -> Row:
    variant = proposal["variant_id"]
    fingerprints = cast(list[Row], report.report["input_fingerprints"])
    context = next(
        (row["sha256"] for row in fingerprints if row["kind"] == "context" and row["variant_id"] == variant),
        None,
    )
    if context is None:
        raise StaleReview("The report has no original context fingerprint for this proposal.")
    return {
        "run_id": report.report["run_id"], "variant_id": variant, "proposal_id": proposal["id"],
        "proposal_sha256": sha256_bytes(wire(proposal)), "report_sha256": report.sha256,
        "context_sha256": context, "canonical_revision": report.report["canonical_revision"],
        "rubric_version": report.report["rubric_version"],
    }


def load_decision(root: Path, run_id: str, proposal_id: str) -> DecisionRecord | None:
    """Load a stored individual decision, returning None for an undecided proposal."""
    payload = read_output(root, run_id, _decision_filename(proposal_id), 8192, optional=True)
    if payload is None:
        return None
    decision = parse_json(payload)
    validate_contract("review-decision", decision)
    checked = cast(Row, decision)
    datetime.strptime(cast(str, checked["decided_at"]), "%Y-%m-%dT%H:%M:%SZ")
    if checked["run_id"] != run_id or checked["proposal_id"] != proposal_id:
        raise StaleReview("Decision belongs to a different proposal or run.")
    return DecisionRecord(checked, sha256_bytes(payload))


def verify_decision(record: DecisionRecord, report: ReviewReport, proposal: Row) -> None:
    """Check an immutable decision against the exact reviewed proposal and report."""
    if any(record.decision[key] != value for key, value in _proposal_binding(report, proposal).items()):
        raise StaleReview("Decision fingerprints no longer match the evaluated proposal or report.")


def _contact_values(context: Extraction) -> tuple[str, ...]:
    fields = context.context or {}
    contact = cast(Row, fields.get("contact", {}))
    candidate = cast(Row, fields.get("candidate", {}))
    return tuple(value for value in (*contact.values(), candidate.get("name")) if isinstance(value, str) and value)


def _display(value: object, context: Extraction) -> object:
    if isinstance(value, list):
        return [_display(item, context) for item in value]
    if isinstance(value, str):
        for private in _contact_values(context):
            value = re.sub(re.escape(private), "[redacted]", value, flags=re.IGNORECASE)
        return redact_private_text(value)
    return value


def pending_proposals(session: ReviewSession) -> list[Row]:
    """List report proposals with their independent local human decisions."""
    result = []
    for proposal_id, proposal in session.source.proposals().items():
        stored = load_decision(session.root, session.run_id, proposal_id)
        if stored is not None:
            verify_decision(stored, session.source, proposal)
        context = session.contexts[cast(str, proposal["variant_id"])]
        fields = ("id", "variant_id", "operation", "target", "original_content", "proposed_content", "rationale")
        result.append({
            **{key: _display(proposal[key], context) for key in fields},
            "decision": stored.decision["decision"] if stored else "undecided",
        })
    return result


def terminal_confirmation(message: str, token: str) -> bool:
    """Require an exact response from the local controlling terminal."""
    with open("/dev/tty", "w", encoding="utf-8") as output:
        print(message, f"Type {token} to confirm.", sep="\n", file=output, flush=True)
    with open("/dev/tty", encoding="utf-8") as terminal:
        return terminal.readline(1024).rstrip("\r\n") == token


def record_decision(
    session: ReviewSession, proposal_id: str, decision: str,
    *, notes: str | None = None, confirm: Confirmation = terminal_confirmation,
) -> Path:
    """Write a single confirmed decision; a decided proposal cannot be overwritten."""
    proposal = session.source.proposals().get(proposal_id)
    if proposal is None or decision not in DECISIONS:
        raise ReviewError("Expected a known proposal ID and approved, rejected, or deferred decision.")
    if load_decision(session.root, session.run_id, proposal_id) is not None:
        raise ReviewError("This proposal already has a decision; use a new evaluation to reconsider it.")
    binding = _proposal_binding(session.source, proposal)
    view = next(row for row in pending_proposals(session) if row["id"] == proposal_id)
    token = f"{decision} {proposal_id} {binding['proposal_sha256']}"
    if not confirm(json.dumps(view, ensure_ascii=True, indent=2), token):
        raise ReviewError("Human decision was not confirmed.")
    with private_run_lock(session.root, session.run_id):
        return _save_decision(session, binding, decision, notes)


def _save_decision(session: ReviewSession, binding: Row, decision: str, notes: str | None) -> Path:
    variant = cast(str, binding["variant_id"])
    claim = application_filename(variant)
    if read_output(session.root, session.run_id, claim, 262144, optional=True) is not None:
        raise ReviewError("This variant already has an application receipt; use a new evaluation.")
    current = bind_review(session.root, session.run_id, session.request)
    if current.source.sha256 != session.source.sha256:
        raise StaleReview("Report changed while awaiting the decision.")
    record = {"schema_version": "1.0.0", **binding, "decision": decision,
              "decided_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if notes is not None:
        record["notes"] = _display(notes, current.contexts[variant])
    validate_contract("review-decision", record)
    filename = _decision_filename(cast(str, binding["proposal_id"]))
    return write_immutable_json(session.root, session.run_id, filename, wire(record))


def read_request() -> object:
    """Read one bounded original evaluation request from standard input."""
    payload = sys.stdin.buffer.read(65537)
    if len(payload) > 65536:
        raise ReviewError("Expected an evaluation request of at most 64 KiB.")
    return parse_json(payload)


def main() -> int:
    """List proposals or record one explicit decision for a private evaluation."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list").add_argument("run_id")
    decide = commands.add_parser("decide")
    decide.add_argument("run_id")
    decide.add_argument("proposal_id")
    decide.add_argument("decision", choices=DECISIONS)
    decide.add_argument("--notes")
    args = parser.parse_args()
    try:
        session = bind_review(ROOT, args.run_id, read_request())
        if args.action == "list":
            print(json.dumps(pending_proposals(session), ensure_ascii=True, indent=2))
        else:
            print(record_decision(session, args.proposal_id, args.decision, notes=args.notes))
    except (ValueError, OSError, StopIteration, RecursionError):
        print("Review failed. Check the original request, run files, and terminal confirmation.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
