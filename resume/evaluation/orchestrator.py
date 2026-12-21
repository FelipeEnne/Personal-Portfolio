"""Prepare, ingest, and finalize local evaluations without invoking agent runtimes."""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, cast
from uuid import uuid4

from resume.evaluation.agent_validation import AgentOutputError, validate_agent_output
from resume.evaluation.contracts import parse_json, validate_contract
from resume.evaluation.evidence_resolver import EvidenceResolutionError
from resume.evaluation.packets import SPECIALISTS, build_packet, redact, wire
from resume.evaluation.paths import BoundaryError, output_parts, read_output, write_output
from resume.evaluation.prepare import PreparedEvaluation, PreparedVariant, prepare_evaluation
from resume.evaluation.proposal_targets import ProposalValidationError
from resume.evaluation.proposals import validate_proposals
from resume.evaluation.report import render_json, write_reports
from resume.evaluation.scoring import Assessment, VariantAssessment, score_evaluation


Strategy = Literal["quick", "standard", "deep"]
Delivery = Literal["single_session", "subagents", "mocked"]
_STAGES = ("specialists", "improvement", "supervisor", "done")
_ROLES = (*SPECIALISTS, "improvement", "supervisor")


@dataclass(frozen=True)
class ExecutionPolicy:
    """Execution policy independent of resume evaluation mode."""

    strategy: Strategy = "quick"
    specialists: tuple[str, ...] = SPECIALISTS
    improvement: bool = False
    supervisor: bool = False
    delegation_available: bool = False
    max_packet_bytes: int = 32000
    max_result_bytes: int = 64000
    max_retries: int = 0
    max_rounds: int = 1

    def __post_init__(self) -> None:
        if self.strategy not in ("quick", "standard", "deep"):
            raise ValueError("Expected quick, standard, or deep execution strategy.")
        if len(set(self.specialists)) != len(self.specialists) or set(self.specialists) - set(SPECIALISTS):
            raise ValueError("Expected distinct known specialist roles.")
        limits = (
            (self.max_packet_bytes, 2048, 256000), (self.max_result_bytes, 1024, 256000),
            (self.max_retries, 0, 5), (self.max_rounds, 1, 6),
        )
        if any(type(value) is not int or not lower <= value <= upper for value, lower, upper in limits):
            raise ValueError("Expected bounded integer packet, result, retry, and round limits.")

    @property
    def attempts_per_role(self) -> int:
        """Return the maximum explicit attempts for any role and variant."""
        return min(self.max_rounds, self.max_retries + 1)


@dataclass
class _RoleState:
    status: str | None = None
    reason: str = ""
    attempts: int = 0
    deliveries: set[str] = field(default_factory=set)
    packet: dict[str, object] | None = field(default=None, repr=False)


def _execution_mode(deliveries: set[str]) -> str:
    if len(deliveries) > 1:
        return "mixed"
    return next(iter(deliveries), "deterministic")


def _role_stage(role: str) -> str:
    return "specialists" if role in SPECIALISTS else role


def _initial_state(prepared: PreparedEvaluation, policy: ExecutionPolicy, role: str) -> _RoleState:
    if role == "job_match" and prepared.target_mode != "job":
        return _RoleState("not_applicable", "No vacancy target.")
    if policy.strategy == "quick":
        return _RoleState("skipped", "Quick uses deterministic checks only.")
    if role in SPECIALISTS and role not in policy.specialists:
        return _RoleState("skipped", "Specialist excluded by execution policy.")
    if role not in SPECIALISTS and policy.strategy == "standard" and not getattr(policy, role):
        return _RoleState("skipped", "Optional role disabled by execution policy.")
    return _RoleState()


def _state_row(variant_id: str, role: str, state: _RoleState) -> dict[str, object]:
    row: dict[str, object] = {
        "variant_id": variant_id, "agent_role": role, "status": state.status or "skipped",
        "attempts": state.attempts,
    }
    if state.deliveries:
        row["execution_mode"] = _execution_mode(state.deliveries)
    if state.reason:
        row["reason"] = state.reason
    return row


class EvaluationRun:
    """A bounded run driven by an external controller, such as an interactive Codex session."""

    def __init__(self, prepared: PreparedEvaluation, policy: ExecutionPolicy | None = None) -> None:
        self.prepared = prepared
        self.policy = policy or ExecutionPolicy()
        self.run_id = uuid4().hex
        self.stage = "done" if self.policy.strategy == "quick" else "specialists"
        self._sealed = False
        self._states = {
            (variant, role): _initial_state(prepared, self.policy, role)
            for variant in prepared.variants for role in _ROLES
        }
        self._baseline_findings = [
            cast(dict[str, object], row)
            for variant in prepared.variants.values() for row in variant.evidence.report_findings()
        ]
        self._findings = list(self._baseline_findings)
        self._assessments = {ident: variant.assessments() for ident, variant in prepared.variants.items()}
        self._proposals: list[dict[str, object]] = []
        self._summaries: dict[str, dict[str, object]] = {}
        self._notes: set[str] = set()

    def ready_roles(self) -> tuple[tuple[str, str], ...]:
        """List variant and role pairs eligible for the current pass."""
        if self._sealed:
            return ()
        return tuple(
            (variant, role) for (variant, role), state in self._states.items()
            if _role_stage(role) == self.stage and state.status in (None, "failed")
            and state.packet is None and state.attempts < self.policy.attempts_per_role
        )

    def packet(self, variant_id: str, role: str) -> dict[str, object]:
        """Issue one bound packet. A controller must run the role and return its output."""
        if (variant_id, role) not in self.ready_roles():
            raise ValueError("Role is unavailable, already issued, or at its execution limit.")
        self.prepared.assert_current()
        state = self._states[variant_id, role]
        prior = self._baseline_findings if role in SPECIALISTS else self._findings
        packet = build_packet(
            self.prepared, self.prepared.variants[variant_id], role,
            [row for row in prior if row["variant_id"] == variant_id],
            [row for row in self._proposals if row["variant_id"] == variant_id],
            [_state_row(ident, label, item) for (ident, label), item in self._states.items() if ident == variant_id],
            run_id=self.run_id, attempt=state.attempts + 1, max_bytes=self.policy.max_packet_bytes,
        )
        state.attempts += 1
        state.packet = packet
        return deepcopy(packet)

    def save_packet(self, variant_id: str, role: str) -> Path:
        """Issue and save a private packet, for example save_packet('baseline', 'technical')."""
        packet = self.packet(variant_id, role)
        filename = f"{variant_id}-{role}-{packet['attempt']}.packet.json"
        try:
            return write_output(self.prepared.root, self.run_id, filename, wire(packet))
        except BoundaryError:
            state = self._states[variant_id, role]
            state.packet = None
            state.attempts -= 1
            raise

    def result_path(self, variant_id: str, role: str) -> Path:
        """Return the private exchange filename for the outstanding packet."""
        state = self._states.get((variant_id, role))
        if state is None or state.packet is None:
            raise ValueError("No outstanding review packet for this role.")
        name = f"{variant_id}-{role}-{state.attempts}.result.json"
        return self.prepared.root.joinpath(*output_parts(self.run_id, name))

    def ingest_saved(
        self, variant_id: str, role: str, *, delivery: Delivery = "single_session",
    ) -> str:
        """Ingest an exchange file as data, without pasting agent output into Python."""
        name = self.result_path(variant_id, role).name
        try:
            payload = read_output(self.prepared.root, self.run_id, name, self.policy.max_result_bytes)
        except BoundaryError:
            payload = b""
        return self.ingest(variant_id, role, payload, delivery=delivery)

    def ingest(
        self, variant_id: str, role: str, payload: object, *, delivery: Delivery = "single_session",
    ) -> str:
        """Accept a role's result and the controller's actual delivery receipt."""
        state = self._states.get((variant_id, role))
        if self._sealed or state is None or state.packet is None or _role_stage(role) != self.stage:
            raise ValueError("No outstanding review packet for this role.")
        if delivery not in ("single_session", "subagents", "mocked") or (
            delivery == "subagents" and not self.policy.delegation_available
        ):
            raise ValueError("Independent execution requires a confirmed controller delegation capability.")
        self.prepared.assert_current()
        state.deliveries.add(delivery)
        try:
            self._consume(variant_id, role, state, payload)
        except (AgentOutputError, ProposalValidationError) as error:
            state.status = "failed"
            state.reason = str(error)
        finally:
            state.packet = None
        return cast(str, state.status)

    def _consume(self, variant_id: str, role: str, state: _RoleState, payload: object) -> None:
        variant = self.prepared.variants[variant_id]
        packet = cast(dict[str, object], state.packet)
        used = {cast(str, cast(dict, row["finding"])["id"]) for row in self._findings if row["variant_id"] == variant_id}
        result = validate_agent_output(
            payload, packet, self.prepared, variant, used, max_bytes=self.policy.max_result_bytes,
        )
        proposals = self._check_proposals(variant, packet, result.proposals)
        self._findings.extend({"agent_role": role, "variant_id": variant_id, "finding": row} for row in result.findings)
        self._assessments[variant_id].update(result.assessments)
        self._proposals.extend(proposals)
        if result.summary is not None:
            self._summaries[variant_id] = result.summary
        self._notes.update(f"{variant_id}/{role}: {note}" for note in result.limitations)
        state.status = result.status
        state.reason = "" if result.status == "completed" else "Role reported an incomplete review."

    def _check_proposals(
        self, variant: PreparedVariant, packet: dict[str, object], proposals: tuple[dict[str, object], ...],
    ) -> list[dict[str, object]]:
        if not proposals:
            return []
        offered = {wire(item["reference"]) for item in cast(list[dict], packet["evidence"])}
        for proposal in proposals:
            if proposal.get("variant_id") != variant.id:
                raise AgentOutputError("Proposal is outside the Improvement packet's variant.")
            refs = proposal.get("evidence_references")
            if not isinstance(refs, list) or any(wire(item) not in offered for item in refs):
                raise AgentOutputError("Proposal citation is outside the Improvement evidence packet.")
            for field in ("original_content", "proposed_content", "rationale"):
                value = proposal.get(field)
                items = value if isinstance(value, list) else [value]
                if any(isinstance(item, str) and redact(item, variant) != item for item in items):
                    raise AgentOutputError("Proposal includes private contact data or a link.")
        candidate = self._report()
        candidate["proposed_changes"] = [*self._proposals, *proposals]
        contexts = {ident: item.context for ident, item in self.prepared.variants.items()}
        approved_shape = validate_proposals(candidate, contexts, self.prepared.snapshot)
        return [item.proposal for item in approved_shape[len(self._proposals):]]

    def advance(self) -> str:
        """Close the current stage, labeling missing outputs, then advance once."""
        if self.stage == "done":
            return self.stage
        for (_, role), state in self._states.items():
            if _role_stage(role) != self.stage:
                continue
            if state.packet is not None:
                state.status, state.reason = "failed", "Issued packet returned no result."
                state.packet = None
            if state.status is None:
                state.status, state.reason = "skipped", "No role pass was requested."
        self.stage = _STAGES[_STAGES.index(self.stage) + 1]
        return self.stage

    def _critical_ids(self, variant: PreparedVariant) -> tuple[str, ...]:
        # Evidence findings with high severity are unresolved factual blockers.
        ids = list(variant.evidence.critical_finding_ids)
        for row in self._findings:
            finding = cast(dict[str, object], row["finding"])
            if row["variant_id"] == variant.id and row["agent_role"] == "evidence" and finding["severity"] == "high":
                ids.append(cast(str, finding["id"]))
        return tuple(dict.fromkeys(ids))

    def _consolidation(self, variant_id: str) -> dict[str, object]:
        duplicates: dict[bytes, list[str]] = defaultdict(list)
        for row in self._findings:
            if row["variant_id"] == variant_id:
                finding = cast(dict[str, object], row["finding"])
                signature = wire({name: value for name, value in finding.items() if name != "id"})
                duplicates[signature].append(cast(str, finding["id"]))
        summary = self._summaries.get(variant_id, {})
        duplicate_groups = {
            tuple(sorted(group)) for group in duplicates.values() if len(group) > 1
        }
        duplicate_groups.update(tuple(sorted(group)) for group in cast(list[list[str]], summary.get("duplicates", [])))
        critical = self._critical_ids(self.prepared.variants[variant_id])
        weaknesses = list(dict.fromkeys((*critical, *cast(list[str], summary.get("weaknesses", [])))))
        return {
            "variant_id": variant_id,
            "strengths": summary.get("strengths", []), "weaknesses": weaknesses,
            "duplicates": [list(group) for group in sorted(duplicate_groups)],
            "disagreements": summary.get("disagreements", []),
            "proposal_ids": [item["id"] for item in self._proposals if item["variant_id"] == variant_id],
        }

    def _report_metadata(self) -> dict[str, object]:
        target: dict[str, object] = {"kind": self.prepared.target_mode}
        if self.prepared.target_mode == "profile":
            target["label"] = self._report_text(self.prepared.profile["title"])
        if self.prepared.target_mode == "job":
            first = next(iter(self.prepared.variants.values()))
            target["requirements"] = [
                {"id": row.requirement.id, "wording": self._report_text(row.requirement.wording)}
                for row in first.job_match.requirements
            ]
        variants = [
            {"variant_id": row["id"], "label": self._report_text(row["label"])}
            for row in cast(list[dict[str, str]], self.prepared.request["variants"])
        ]
        return {"variants": variants, "target": target}

    def _report_text(self, value: str) -> str:
        for variant in self.prepared.variants.values():
            value = redact(value, variant)
        return value

    def _report(self) -> dict[str, object]:
        mode = cast(str, self.prepared.request["mode"])
        delivery = _execution_mode(set().union(*(state.deliveries for state in self._states.values())))
        variants = [
            VariantAssessment(ident, self._assessments[ident], self._critical_ids(item))
            for ident, item in self.prepared.variants.items()
        ]
        observations = [
            row for variant in self.prepared.variants.values()
            for checks in variant.checks().values() for row in checks.report_observations()
        ]
        return {
            **self._report_metadata(),
            "schema_version": "1.0.0", "run_id": self.run_id, "mode": mode,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "report_language": self.prepared.request["report_language"],
            "input_fingerprints": self.prepared.fingerprints(),
            "canonical_revision": self.prepared.snapshot.revision,
            "rubric_version": self.prepared.rubric.version,
            "execution_strategy": self.policy.strategy, "execution_mode": delivery,
            "agent_states": [_state_row(ident, role, state) for (ident, role), state in self._states.items()],
            "observations": observations, "validated_findings": self._findings,
            "proposed_changes": self._proposals, "limitations": self._limitations(delivery),
            "consolidation": [self._consolidation(ident) for ident in self.prepared.variants],
            "scoring": score_evaluation(
                self.prepared.rubric, mode, variants,
                target_mode=self.prepared.target_mode if mode == "comparative" else None,
            ),
        }

    def _limitations(self, delivery: str) -> list[str]:
        notes = set(self._notes)
        for variant in self.prepared.variants.values():
            for role, checks in variant.checks().items():
                notes.update(f"{variant.id}/{role}: {redact(note, variant)}" for note in checks.limitations)
        if self.policy.strategy == "quick":
            notes.add("Quick execution uses deterministic checks only. Qualitative scores remain unmeasured.")
        if self.policy.strategy == "deep" and delivery != "subagents":
            notes.add("Deep did not use independent subagents for every pass. See recorded delivery and role states.")
        return sorted(notes)

    def finalize(self) -> dict[str, object]:
        """Seal the run, preserving partial results and all approval blockers."""
        self.prepared.assert_current()
        while self.stage != "done":
            self.advance()
        report = self._report()
        validate_contract("evaluation-report", report)
        self._sealed = True
        return deepcopy(report)

    def save_report(self) -> Path:
        """Save both private reports and return the path to report.json."""
        return write_reports(self.prepared.root, self.finalize())[0]


def main() -> int:
    """Run standalone Quick evaluation from a JSON request on standard input."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--save", action="store_true", help="Write JSON and Markdown reports to the private run directory.")
    args = parser.parse_args()
    payload = sys.stdin.buffer.read(65537)
    try:
        if len(payload) > 65536:
            raise BoundaryError("Evaluation request exceeds 64 KiB.")
        run = EvaluationRun(prepare_evaluation(parse_json(payload)))
        if args.save:
            print(run.save_report())
        else:
            print(render_json(run.finalize()), end="")
    except (ValueError, OSError, RecursionError):
        print("Evaluation failed. Check the request, input locations, and canonical snapshot.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
