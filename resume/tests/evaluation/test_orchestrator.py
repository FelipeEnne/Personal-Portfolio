"""Exercise evaluator preparation, manual role passes, and private output paths."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

import yaml

from resume.evaluation.contracts import ContractError
from resume.evaluation.evidence_resolver import EvidenceResolutionError
from resume.evaluation.orchestrator import EvaluationRun, ExecutionPolicy
from resume.evaluation.paths import BoundaryError, write_output
from resume.evaluation.prepare import prepare_evaluation
from resume.tests.evaluation import test_evidence, test_evidence_resolver
from resume.tests.publish.test_publish_default import write_pdf


def _result(
    packet: dict[str, object], *, finding: dict[str, object] | None = None,
    status: str = "completed", **payload: object,
) -> dict[str, object]:
    return {
        "binding": packet["binding"],
        "result": {
            "schema_version": "1.0.0", "agent_role": packet["agent_role"],
            "variant_id": packet["variant_id"], "status": status, "evidence_references": [],
            "findings": [] if finding is None else [finding],
            "limitations": [] if status == "completed" else ["Review unavailable."],
        },
        **payload,
    }


def _finding(identifier: str = "opening-1", **modifications: object) -> dict[str, object]:
    return {
        "id": identifier, "criterion": "opening_clarity", "severity": "medium",
        "rationale": "The opening could identify the technical focus.", "resume_location": "/summary",
        "evidence_references": [], **modifications,
    }


class EvaluationRunTests(TestCase):
    def setUp(self) -> None:
        """Create approved synthetic directories, localized contexts, and a vacancy."""
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        test_evidence_resolver.write_fixture(self.root / "career", test_evidence.evidence_documents())
        self.folder = self.root / "generated/resumes/default"
        self.folder.mkdir(parents=True)
        for language in ("en", "pt"):
            self.write_context(language, test_evidence.fixture_context(language))
        jobs = self.root / "resume/jobs"
        jobs.mkdir(parents=True)
        (jobs / "fixture.txt").write_text("Requisitos\nGraphQL\nDatabricks\n", encoding="utf-8")
        profiles = self.root / "resume/config/profiles"
        profiles.mkdir(parents=True)
        (profiles / "backend.yaml").write_text(yaml.safe_dump({
            "resume_profile": {"id": "backend", "title": {"en": "Backend", "pt": "Backend"},
                               "summary": {"en": "Service development.", "pt": "Desenvolvimento de serviços."}},
        }), encoding="utf-8")

    def write_context(self, language: str, content: dict[str, object]) -> None:
        """Write a synthetic structured resume into the approved input area."""
        (self.folder / f"{language}.json").write_text(json.dumps(content), encoding="utf-8")

    def request(self, mode: str = "default", *, comparative_job: bool = True) -> dict[str, object]:
        """Build an EN/PT evaluation request for an approved local target."""
        variants = [{"id": "en", "label": "English", "context_path": "generated/resumes/default/en.json"}]
        if mode == "comparative":
            variants.append({"id": "pt", "label": "Portuguese", "context_path": "generated/resumes/default/pt.json"})
        request = {"schema_version": "1.0.0", "mode": mode, "report_language": "pt", "variants": variants}
        if mode == "job" or (mode == "comparative" and comparative_job):
            request["job_description_path"] = "resume/jobs/fixture.txt"
        if mode == "profile":
            request["profile_id"] = "backend"
        return request

    def run_with(self, mode: str = "default", policy: ExecutionPolicy | None = None) -> EvaluationRun:
        """Prepare a run, defaulting to deterministic execution."""
        return EvaluationRun(prepare_evaluation(self.request(mode), root=self.root), policy)

    def test_quick_all_modes_are_partial_without_qualitative_scores(self) -> None:
        for mode in ("default", "profile", "job", "comparative"):
            with self.subTest(mode=mode):
                run = self.run_with(mode)
                self.assertEqual(run.ready_roles(), ())
                report = run.finalize()
                self.assertEqual((report["execution_strategy"], report["execution_mode"]), ("quick", "deterministic"))
                self.assertEqual(report["report_language"], "pt")
                self.assertTrue(all(item["status"] == "partial" for item in report["scoring"]["variants"]))
                score = report["scoring"]["variants"][0]["dimensions"]["recruiter_impression"]
                self.assertIsNone(score["score"])
                job_states = [row for row in report["agent_states"] if row["agent_role"] == "job_match"]
                self.assertTrue(all(row["status"] == ("skipped" if mode in {"job", "comparative"} else "not_applicable") for row in job_states))
                if mode == "comparative":
                    self.assertEqual(report["scoring"]["weight_mode"], "job")
                    self.assertEqual(list(run.prepared.variants), ["en", "pt"])
                path = run.save_report()
                saved = json.loads(path.read_bytes())
                self.assertEqual(saved["scoring"], report["scoring"])
                self.assertEqual(saved["input_fingerprints"], report["input_fingerprints"])
                self.assertEqual(saved["target"]["kind"], "job" if mode == "comparative" else mode)
                markdown = path.with_suffix(".md").read_text(encoding="utf-8")
                self.assertIn("Nenhum agente qualitativo foi executado.", markdown)
                if mode in {"job", "comparative"}:
                    self.assertIn("Classificação dos requisitos da vaga", markdown)
                    self.assertIn("GraphQL", markdown)
                if mode == "comparative":
                    self.assertIn("Portuguese", markdown)

    def test_standard_runs_selected_specialist_in_sequential_session(self) -> None:
        run = self.run_with(policy=ExecutionPolicy("standard", specialists=("recruiter", "job_match")))
        self.assertEqual(run.ready_roles(), (("en", "recruiter"),))
        packet = run.packet("en", "recruiter")
        self.assertNotIn("fixture@example.invalid", json.dumps(packet))
        score = {"opening_clarity": {"anchor": 50, "finding_ids": ["opening-1"]}}
        self.assertEqual(run.ingest("en", "recruiter", _result(packet, finding=_finding(), assessments=score)), "completed")
        self.assertEqual(run.ready_roles(), ())
        report = run.finalize()
        self.assertEqual(report["execution_mode"], "single_session")
        criteria = report["scoring"]["variants"][0]["dimensions"]["recruiter_impression"]["criteria"]
        self.assertEqual(criteria["opening_clarity"]["score"], 50)
        self.assertIsNone(criteria["scanability"]["score"])

    def test_private_exchange_keeps_envelopes_as_data(self) -> None:
        run = self.run_with(policy=ExecutionPolicy("standard", specialists=("recruiter",)))
        packet_path = run.save_packet("en", "recruiter")
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        result_path = run.result_path("en", "recruiter")
        self.assertEqual(packet_path.parent, result_path.parent)
        self.assertEqual(packet_path.stat().st_mode & 0o777, 0o600)
        result_path.write_text(json.dumps(_result(packet, finding=_finding())), encoding="utf-8")
        self.assertEqual(run.ingest_saved("en", "recruiter"), "completed")
        self.assertEqual(run.finalize()["execution_mode"], "single_session")

    def test_accepted_results_are_detached_and_not_sent_to_other_specialists(self) -> None:
        run = self.run_with(policy=ExecutionPolicy("standard", specialists=("recruiter", "technical")))
        packet = run.packet("en", "recruiter")
        finding = _finding()
        self.assertEqual(run.ingest("en", "recruiter", _result(packet, finding=finding)), "completed")
        finding["rationale"] = "Changed after validation."
        technical = run.packet("en", "technical")
        self.assertNotIn("opening-1", json.dumps(technical["findings"]))
        report = run.finalize()
        self.assertNotIn("Changed after validation.", json.dumps(report))

    def test_packet_redacts_known_location_secrets_and_private_notes(self) -> None:
        context = test_evidence.fixture_context("en")
        context["candidate"]["location"] = "Synthetic Private Location"
        context["summary"] = (
            "Built services in Synthetic Private Location. password=synthetic-secret\n"
            "Internal notes: synthetic-source-note"
        )
        self.write_context("en", context)
        job = self.root / "resume/jobs/fixture.txt"
        job.write_text("Requirements\nGraphQL\nAPI key: synthetic-posting-key\n", encoding="utf-8")
        canonical = test_evidence.evidence_documents()
        canonical["profile"]["profile"]["summary"]["en"] = "Canonical description. token=synthetic-canonical-token"
        test_evidence_resolver.write_fixture(self.root / "career", canonical)
        policy = ExecutionPolicy("standard", specialists=("recruiter",), improvement=True)
        run = self.run_with("job", policy)
        packet = run.packet("en", "recruiter")
        serialized = json.dumps(packet)
        for private in ("Synthetic Private Location", "synthetic-secret", "synthetic-source-note", "synthetic-posting-key"):
            self.assertNotIn(private, serialized)
        self.assertIn("Built services", serialized)
        self.assertIn("GraphQL", serialized)
        finding = _finding(rationale="password=synthetic-result-secret")
        self.assertEqual(run.ingest("en", "recruiter", _result(packet, finding=finding), delivery="mocked"), "failed")
        run.advance()
        excerpts = json.dumps(run.packet("en", "improvement")["evidence"])
        self.assertIn("Canonical description", excerpts)
        self.assertNotIn("synthetic-canonical-token", excerpts)
        self.assertNotIn("synthetic-result-secret", json.dumps(run.finalize()))

    def test_deep_fallback_and_mocked_delivery_tracking(self) -> None:
        fallback = self.run_with(policy=ExecutionPolicy("deep", specialists=("recruiter",)))
        packet = fallback.packet("en", "recruiter")
        with self.assertRaisesRegex(ValueError, "delegation capability"):
            fallback.ingest("en", "recruiter", _result(packet), delivery="subagents")
        fallback.ingest("en", "recruiter", _result(packet))
        self.assertEqual(fallback.advance(), "improvement")
        self.assertEqual(fallback.ready_roles(), (("en", "improvement"),))
        self.assertIn("Deep did not use independent", " ".join(fallback.finalize()["limitations"]))

        run = self.run_with(policy=ExecutionPolicy("deep", specialists=("technical", "evidence"), delegation_available=True))
        for role in ("technical", "evidence"):
            packet = run.packet("en", role)
            run.ingest("en", role, _result(packet), delivery="mocked")
        report = run.finalize()
        self.assertEqual(report["execution_mode"], "mocked")
        self.assertTrue(all(
            row["execution_mode"] == "mocked"
            for row in report["agent_states"] if row["status"] == "completed"
        ))

    def test_malformed_missing_and_explicit_failed_outputs_preserve_partial_results(self) -> None:
        run = self.run_with(policy=ExecutionPolicy("standard", specialists=("recruiter", "technical", "evidence")))
        run.packet("en", "recruiter")
        self.assertEqual(run.ingest("en", "recruiter", b"{"), "failed")
        packet = run.packet("en", "technical")
        self.assertEqual(run.ingest("en", "technical", _result(packet, status="failed")), "failed")
        run.packet("en", "evidence")
        report = run.finalize()
        states = {row["agent_role"]: row for row in report["agent_states"]}
        self.assertEqual(states["evidence"]["reason"], "Issued packet returned no result.")
        self.assertEqual(states["technical"]["status"], "failed")
        self.assertEqual(report["scoring"]["variants"][0]["status"], "partial")

    def test_validation_rejects_bad_citations_paths_anchors_and_stale_bindings(self) -> None:
        for case in ("reference", "path", "anchor", "binding", "requirement"):
            with self.subTest(case=case):
                run = self.run_with(policy=ExecutionPolicy("standard", specialists=("recruiter",)))
                packet = run.packet("en", "recruiter")
                finding = _finding()
                envelope = _result(packet, finding=finding)
                if case == "reference":
                    finding["evidence_references"] = [{
                        "file": "career/projects.yaml", "record_id": "nonexistent", "field_path": "/name",
                    }]
                elif case == "path":
                    finding["resume_location"] = "/contact/email"
                elif case == "anchor":
                    envelope["assessments"] = {"opening_clarity": {"anchor": 75, "finding_ids": ["opening-1"]}}
                elif case == "binding":
                    envelope["binding"] = "0" * 64
                else:
                    finding["requirement_id"] = "required-90"
                self.assertEqual(run.ingest("en", "recruiter", envelope), "failed")
                self.assertFalse(any(item["agent_role"] == "recruiter" for item in run.finalize()["validated_findings"]))

    def test_changed_inputs_and_snapshot_are_rejected_after_preparation(self) -> None:
        run = self.run_with(policy=ExecutionPolicy("standard"))
        packet = run.packet("en", "recruiter")
        changed = test_evidence.fixture_context()
        changed["summary"] = "Changed summary."
        self.write_context("en", changed)
        with self.assertRaisesRegex(BoundaryError, "Stale"):
            run.ingest("en", "recruiter", _result(packet))
        fresh = self.run_with()
        with (self.root / "career/profile.yaml").open("a", encoding="utf-8") as stream:
            stream.write("\n# changed\n")
        with self.assertRaisesRegex(EvidenceResolutionError, "Stale"):
            fresh.finalize()

    def test_one_explicit_retry_and_result_and_packet_limits(self) -> None:
        policy = ExecutionPolicy("standard", specialists=("recruiter",), max_rounds=2, max_retries=1, max_result_bytes=1024)
        run = self.run_with(policy=policy)
        first = run.packet("en", "recruiter")
        self.assertEqual(run.ingest("en", "recruiter", "x" * 1025), "failed")
        second = run.packet("en", "recruiter")
        self.assertNotEqual(first["binding"], second["binding"])
        self.assertEqual(run.ingest("en", "recruiter", _result(second)), "completed")
        self.assertEqual(run.ready_roles(), ())
        state = next(row for row in run.finalize()["agent_states"] if row["agent_role"] == "recruiter")
        self.assertEqual(state["attempts"], 2)
        bounded = self.run_with(policy=ExecutionPolicy("standard", max_packet_bytes=2048))
        packet = bounded.packet("en", "recruiter")
        self.assertTrue(packet["truncated"])
        self.assertLessEqual(len(json.dumps(packet, ensure_ascii=False).encode()), 2050)

    def test_duplicate_findings_kept_with_attribution_and_supervisor_disagreement(self) -> None:
        run = self.run_with(policy=ExecutionPolicy("deep", specialists=("evidence",)))
        packet = run.packet("en", "evidence")
        first = _finding("one", criterion="claim_support")
        second = {**first, "id": "two"}
        third = {**first, "id": "three", "rationale": "The claim may have a different interpretation."}
        result = _result(packet)
        result["result"]["findings"] = [first, second, third]
        self.assertEqual(run.ingest("en", "evidence", result), "completed")
        run.advance()
        run.advance()
        supervisor = run.packet("en", "supervisor")
        summary = {"strengths": [], "weaknesses": ["one"], "duplicates": [], "disagreements": [["one", "three"]], "proposal_ids": []}
        self.assertEqual(run.ingest("en", "supervisor", _result(supervisor, summary=summary)), "completed")
        report = run.finalize()
        consolidated = report["consolidation"][0]
        self.assertIn(["one", "two"], consolidated["duplicates"])
        self.assertEqual(consolidated["disagreements"], [["one", "three"]])
        self.assertEqual([row["agent_role"] for row in report["validated_findings"] if row["finding"]["id"] in {"one", "two", "three"}], ["evidence"] * 3)

    def test_duplicate_id_and_deterministic_override_rejected(self) -> None:
        for duplicate in (True, False):
            with self.subTest(duplicate=duplicate):
                run = self.run_with(policy=ExecutionPolicy("standard", specialists=("evidence",)))
                packet = run.packet("en", "evidence")
                row = _finding(criterion="claim_support")
                envelope = _result(packet, finding=row)
                if duplicate:
                    envelope["result"]["findings"].append(row)
                else:
                    envelope["assessments"] = {"claim_support": {"anchor": 100, "finding_ids": ["opening-1"]}}
                self.assertEqual(run.ingest("en", "evidence", envelope), "failed")

    def test_pending_review_preserves_critical_blocker_and_factually_valid_report(self) -> None:
        changed = test_evidence.fixture_context()
        changed["experiences"][0]["company"] = "Different Employer"
        self.write_context("en", changed)
        run = self.run_with(policy=ExecutionPolicy("deep", specialists=()))
        run.advance()
        packet = run.packet("en", "improvement")
        blockers = [row["finding"] for row in packet["findings"] if row["finding"]["severity"] == "high"]
        self.assertEqual(len(blockers), 1)
        proposal = {
            "id": "review-1", "variant_id": "en", "finding_ids": [blockers[0]["id"]],
            "operation": "request_review", "target": "/experiences/0/company",
            "original_content": "Different Employer", "proposed_content": None,
            "rationale": "Verify the company name.", "evidence_references": [],
            "priority": "critical", "affected_criteria": ["claim_support"],
            "input_fingerprints": packet["input_fingerprints"],
            "canonical_revision": packet["canonical_revision"], "status": "pending_review",
        }
        self.assertEqual(run.ingest("en", "improvement", _result(packet, proposals=[proposal])), "completed")
        run.advance()
        supervisor = run.packet("en", "supervisor")
        self.assertEqual(supervisor["pending_proposals"][0]["id"], "review-1")
        # Supervisor output cannot approve or overwrite the underlying proposals.
        self.assertEqual(run.ingest("en", "supervisor", _result(supervisor, proposals=[proposal])), "failed")
        report = run.finalize()
        self.assertTrue(report["scoring"]["variants"][0]["approval_blocked"])
        self.assertEqual(report["consolidation"][0]["weaknesses"][0], blockers[0]["id"])
        self.assertEqual(report["proposed_changes"][0]["status"], "pending_review")
        path = run.save_report()
        saved = json.loads(path.read_bytes())
        self.assertEqual(saved["proposed_changes"], report["proposed_changes"])
        markdown = path.with_suffix(".md").read_text(encoding="utf-8")
        self.assertIn("Bloqueios factuais críticos", markdown)
        self.assertIn("Pendente de revisão", markdown)

    def test_input_and_output_boundaries_reject_symlinks_and_overwrites(self) -> None:
        invalid = self.request()
        invalid["variants"][0]["context_path"] = "generated/resumes/../../career/profile.yaml"
        with self.assertRaises(BoundaryError):
            prepare_evaluation(invalid, root=self.root)
        link = self.folder / "linked.json"
        link.symlink_to(self.folder / "en.json")
        invalid["variants"][0]["context_path"] = "generated/resumes/default/linked.json"
        with self.assertRaises(BoundaryError):
            prepare_evaluation(invalid, root=self.root)
        with self.assertRaises(BoundaryError):
            write_output(self.root, "../outside", "report.json", b"{}")
        run = self.run_with()
        path = run.save_report()
        self.assertEqual(path.relative_to(self.root).parts[:3], ("generated", "resumes", "evaluation"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(BoundaryError):
            run.save_report()
        escape = path.parent.parent / "outside"
        escape.symlink_to(self.root / "career")
        with self.assertRaises(BoundaryError):
            write_output(self.root, "outside", "report.json", b"{}")
        self.assertFalse((self.root / "career/report.json").exists())

    def test_oversized_and_invalid_inputs_are_rejected_before_evaluation(self) -> None:
        with self.assertRaises(ContractError):
            prepare_evaluation({"mode": "invalid"}, root=self.root)
        (self.folder / "en.json").write_bytes(b"x" * (1024**2 + 1))
        with self.assertRaisesRegex(BoundaryError, "limit"):
            self.run_with()

    @skipUnless(shutil.which("pdfinfo") and shutil.which("pdftotext"), "Local Poppler is unavailable")
    def test_pdf_is_read_from_snapshot_without_creating_an_output_workspace(self) -> None:
        write_pdf(self.folder / "en.pdf", pages=2)
        request = self.request()
        request["variants"][0]["pdf_path"] = "generated/resumes/default/en.pdf"
        result = EvaluationRun(prepare_evaluation(request, root=self.root)).finalize()
        pages = next(row["value"] for row in result["observations"] if row["criterion"] == "pdf_page_count")
        self.assertEqual(pages, 2)
        self.assertFalse((self.root / "generated/resumes/evaluation").exists())
