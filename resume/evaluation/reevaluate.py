"""Prepare an original-versus-revised request without executing an evaluation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import cast

from resume.evaluation.contracts import validate_contract
from resume.evaluation.paths import OUTPUT
from resume.evaluation.prepare import ROOT
from resume.evaluation.review import ReviewError, StaleReview, bind_review, load_decision, read_request
from resume.evaluation.revision_store import ARTIFACTS, load_manifest, read_evaluation_input


Row = dict[str, object]


def _check_decisions(root: Path, run_id: str, manifest: Row) -> None:
    for reference in cast(list[Row], manifest["decisions"]):
        record = load_decision(root, run_id, cast(str, reference["proposal_id"]))
        if record is None or record.sha256 != reference["sha256"] or record.decision["decision"] != "approved":
            raise StaleReview("The revision's human decision records changed.")


def _revision_variant(root: Path, run_id: str, revision_id: str, original_id: str) -> dict[str, str]:
    ident = "revised" if original_id != "revised" else "revised-copy"
    variant = {"id": ident, "label": "Revised"}
    for kind, filename in ARTIFACTS.items():
        key = f"{kind}_path"
        path = "/".join((*OUTPUT, run_id, revision_id, filename))
        read_evaluation_input(root, path, kind)
        variant[key] = path
    return variant


def comparative_request(root: Path, run_id: str, revision_id: str, request: object) -> Row:
    """Return a validated comparison request pinned to the original target and rubric."""
    session = bind_review(root, run_id, request)
    report = session.source.report
    manifest = load_manifest(session.root, run_id, revision_id)
    if manifest["status"] != "applied":
        raise ReviewError("Only a successfully rendered revision can be reevaluated.")
    if manifest["report_sha256"] != session.source.sha256 or manifest["rubric_version"] != report["rubric_version"]:
        raise StaleReview("The revision no longer matches the original report and rubric.")
    _check_decisions(session.root, run_id, manifest)
    variant_id = cast(str, manifest["variant_id"])
    variants = cast(list[dict[str, str]], session.request["variants"])
    original = next((row for row in variants if row["id"] == variant_id), None)
    if original is None or session.contexts[variant_id].fingerprint["sha256"] != manifest["original_context_sha256"]:
        raise StaleReview("The revision no longer matches its original variant.")
    if session.snapshot.revision != manifest["canonical_revision"]:
        raise StaleReview("The revision's canonical snapshot is no longer current.")
    revised = _revision_variant(session.root, run_id, revision_id, variant_id)
    if session.request["report_language"] == "pt":
        revised["label"] = "Revisado"
    comparison = {**session.request, "mode": "comparative", "variants": [original, revised]}
    validate_contract("evaluation-request", comparison)
    return comparison


def main() -> int:
    """Emit a fresh comparative request for an existing private revision."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("run_id")
    parser.add_argument("revision_id")
    args = parser.parse_args()
    try:
        result = comparative_request(ROOT, args.run_id, args.revision_id, read_request())
        print(json.dumps(result, ensure_ascii=True, indent=2))
    except (ValueError, OSError, RecursionError):
        print("Comparison preparation failed. Check the original evaluation and private revision.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
