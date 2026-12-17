"""Apply one exact human-approved proposal set to a private resume revision."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from subprocess import TimeoutExpired
from typing import cast

from resume.evaluation.contracts import wire
from resume.evaluation.evidence_resolver import EvidenceResolutionError
from resume.evaluation.paths import BoundaryError, private_run_lock, write_immutable_json
from resume.evaluation.prepare import ROOT
from resume.evaluation.review import (
    Confirmation, DecisionRecord, ReviewError, ReviewSession, StaleReview,
    application_filename, bind_review, load_decision, load_report, read_request,
    terminal_confirmation, verify_decision,
)
from resume.evaluation.revision_context import UnsupportedChange, revise_context
from resume.evaluation.revision_render import PaginationFailure, render_revision, write_revision_context
from resume.evaluation.revision_store import publish_revision, sha256_bytes, staged_revision
from resume.scripts.docx.render_docx import RenderError
from resume.scripts.job.build_job_context import JobContextError
from resume.scripts.pdf.render_pdf import MAX_RESUME_PAGES, PdfRenderError


Row = dict[str, object]
_STALE_INPUT = (StaleReview, BoundaryError, EvidenceResolutionError)
_RENDER_FAILURE = (ValueError, OSError, RenderError, PdfRenderError, TimeoutExpired)


@dataclass(frozen=True, repr=False)
class _Application:
    run_id: str
    variant_id: str
    decisions: dict[str, DecisionRecord] = field(repr=False)

    @property
    def binding(self) -> Row:
        return next(iter(self.decisions.values())).decision

    @property
    def references(self) -> list[Row]:
        return [{"proposal_id": key, "sha256": record.sha256} for key, record in self.decisions.items()]

    @property
    def revision_id(self) -> str:
        return f"revision-{sha256_bytes(wire([self.run_id, self.variant_id, self.references]))}"


def _approved(
    root: Path, run_id: str, variant_id: str, identifiers: list[str],
) -> _Application:
    if not identifiers or len(set(identifiers)) != len(identifiers):
        raise ReviewError("Expected a nonempty list of distinct approved proposal IDs.")
    decisions = {}
    for proposal_id in sorted(identifiers):
        item = load_decision(root, run_id, proposal_id)
        if item is None or item.decision["decision"] != "approved" or item.decision["variant_id"] != variant_id:
            raise ReviewError("Each selected proposal needs an individual approval for this variant.")
        decisions[proposal_id] = item
    common = ("report_sha256", "context_sha256", "canonical_revision", "rubric_version")
    if any(len({row.decision[key] for row in decisions.values()}) != 1 for key in common):
        raise StaleReview("Approval records have different input fingerprints.")
    return _Application(run_id, variant_id, decisions)


def _approved_session(root: Path, application: _Application, request: object) -> ReviewSession:
    try:
        report = load_report(root, application.run_id)
    except (ValueError, OSError):
        raise StaleReview("The report used for approval is missing or invalid.") from None
    if report.sha256 != application.binding["report_sha256"]:
        raise StaleReview("The report changed after approval.")
    session = bind_review(root, application.run_id, request, report)
    actual = _session_approvals(session, application.variant_id)
    if actual != application.decisions:
        raise ReviewError("Expected exactly the current approved proposal set for this variant.")
    return session


def _session_approvals(session: ReviewSession, variant_id: str) -> dict[str, DecisionRecord]:
    approved = {}
    for key, proposal in session.source.proposals().items():
        if proposal["variant_id"] != variant_id:
            continue
        record = load_decision(session.root, session.run_id, key)
        if record is not None:
            verify_decision(record, session.source, proposal)
            if record.decision["decision"] == "approved":
                approved[key] = record
    return approved


def _manifest(application: _Application) -> Row:
    binding = application.binding
    return {
        "schema_version": "1.0.0", "revision_id": application.revision_id,
        "run_id": application.run_id, "variant_id": application.variant_id,
        "report_sha256": binding["report_sha256"], "rubric_version": binding["rubric_version"],
        "original_context_sha256": binding["context_sha256"], "canonical_revision": binding["canonical_revision"],
        "proposal_ids": list(application.decisions), "applied_proposal_ids": [],
        "decisions": application.references, "reevaluation_required": True,
        "rendering": {"docx": "not_attempted", "pdf": "not_attempted", "pdf_pages": None,
                      "page_limit": MAX_RESUME_PAGES},
    }


def _revised(session: ReviewSession, identifiers: list[str], variant_id: str, stage: Path) -> Row:
    source = cast(Row, session.contexts[variant_id].context)
    proposals = session.source.proposals()
    revised = revise_context(source, [proposals[key] for key in identifiers], session.snapshot)
    write_revision_context(stage, revised)
    return revised


def _attempt(
    root: Path, application: _Application, request: object, stage: Path, manifest: Row,
) -> tuple[str, str] | None:
    try:
        session = _approved_session(root, application, request)
    except _STALE_INPUT:
        return "stale", "input_changed"
    except ValueError:
        return "failed", "approved_set_changed"
    return _stage_checked_revision(root, application, request, session, stage, manifest)


def _stage_checked_revision(
    root: Path, application: _Application, request: object, session: ReviewSession,
    stage: Path, manifest: Row,
) -> tuple[str, str] | None:
    identifiers = list(application.decisions)
    try:
        revised = _revised(session, identifiers, application.variant_id, stage)
    except UnsupportedChange:
        return "failed", "unsupported_change"
    except (ValueError, OSError, JobContextError):
        return "failed", "context_validation_failed"
    try:
        state = cast(Row, manifest["rendering"])
        fingerprints = render_revision(root, stage, revised, state)
    except PaginationFailure:
        return "failed", "pagination_failed"
    except _RENDER_FAILURE:
        return "failed", "render_failed"
    try:
        _approved_session(root, application, request)
    except _STALE_INPUT:
        return "stale", "input_changed"
    except ValueError:
        return "failed", "approved_set_changed"
    manifest.update(status="applied", applied_proposal_ids=identifiers, artifact_fingerprints=fingerprints)
    return None


def _run_application(root: Path, application: _Application, request: object) -> Path:
    manifest = _manifest(application)
    with staged_revision(root, application.run_id) as stage:
        failure = _attempt(root, application, request, stage, manifest)
        if failure is None:
            return publish_revision(stage, root, manifest)
    manifest.update(status=failure[0], reason=failure[1])
    with staged_revision(root, application.run_id) as stage:
        return publish_revision(stage, root, manifest)


def apply_approved(
    root: Path, run_id: str, variant_id: str, proposal_ids: list[str], request: object,
    *, confirm: Confirmation = terminal_confirmation,
) -> Path:
    """Apply the confirmed approved set once and return the immutable outcome manifest."""
    root = root.absolute()
    application = _approved(root, run_id, variant_id, proposal_ids)
    try:
        _approved_session(root, application, request)
    except _STALE_INPUT:
        # Preserve a stale outcome when the human confirms an attempted application.
        pass
    summary = json.dumps(_manifest(application), ensure_ascii=True, indent=2)
    token = f"apply {application.revision_id}"
    if not confirm(summary, token):
        raise ReviewError("The exact approved set was not confirmed for application.")
    with private_run_lock(root, run_id):
        # A separate receipt prevents replay even if the renderer or process stops.
        write_immutable_json(root, run_id, application_filename(variant_id), wire(_manifest(application)))
        return _run_application(root, application, request)


def main() -> int:
    """Apply approved proposal IDs after confirmation on the local terminal."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("run_id")
    parser.add_argument("variant_id")
    parser.add_argument("proposal_ids", nargs="+")
    args = parser.parse_args()
    try:
        path = apply_approved(ROOT, args.run_id, args.variant_id, args.proposal_ids, read_request())
        print(path)
        outcome = json.loads(path.read_bytes())
        return 0 if outcome["status"] == "applied" else 1
    except (ValueError, OSError, StopIteration, RecursionError):
        print("Application stopped. Check the approvals, input fingerprints, and private revision files.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
