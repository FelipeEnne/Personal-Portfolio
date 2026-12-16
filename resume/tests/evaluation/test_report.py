"""Test report presentation and private paired writes with synthetic results."""

from __future__ import annotations

import html
import json
import os
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from resume.evaluation.contracts import ContractError, validate_contract
from resume.evaluation.paths import BoundaryError
from resume.evaluation.report import render_json, render_markdown, write_reports
from resume.evaluation.scoring import Assessment, VariantAssessment, load_rubric, score_evaluation
from resume.tests.evaluation import test_evaluation_schemas as fixtures


def report_fixture(language: str = "en") -> dict[str, object]:
    """Supply a detached, partial report with a pending proposal and evidence."""
    report = deepcopy(fixtures.EvaluationSchemaTests.partial_report())
    report["report_language"] = language
    report["execution_strategy"] = "standard"
    report["variants"] = [{"variant_id": "baseline", "label": "Original"}]
    return report


def comparison_fixture(shared: bool) -> dict[str, object]:
    """Use the production scoring contract to construct a two-variant fixture."""
    report = report_fixture()
    rubric = load_rubric()
    baseline = VariantAssessment(
        "baseline", {"opening_clarity": Assessment("measured", 70), "technical_scope": Assessment("measured", 80)},
        (fixtures.SYNTHETIC_FINDING["id"],),
    )
    candidate_scores = {"implementation_detail": Assessment("measured", 90)}
    if shared:
        candidate_scores["opening_clarity"] = Assessment("measured", 60)
    candidate = VariantAssessment("candidate", candidate_scores)
    report.update({
        "mode": "comparative", "rubric_version": rubric.version,
        "scoring": score_evaluation(rubric, "comparative", (baseline, candidate), target_mode="job"),
        "target": {"kind": "job", "requirements": [{"id": "req-1", "wording": "Python or JavaScript"}]},
    })
    report["variants"].append({"variant_id": "candidate", "label": "Tailored"})
    report["observations"].append({
        "variant_id": "candidate", "criterion": "job_match.requirement:req-1", "value": "unclear",
    })
    return report


class EvaluationReportTests(TestCase):
    def setUp(self) -> None:
        """Create an isolated repository root for write tests."""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_render_and_write_valid_json_and_markdown(self) -> None:
        report = report_fixture()
        json_path, markdown_path = write_reports(self.root, report)
        self.assertEqual(json_path.relative_to(self.root).as_posix(), "generated/resumes/evaluation/synthetic-run/report.json")
        self.assertEqual(markdown_path, json_path.with_suffix(".md"))
        self.assertEqual(json_path.read_text(encoding="utf-8"), render_json(report))
        self.assertEqual(markdown_path.read_text(encoding="utf-8"), render_markdown(report))
        for path in (json_path, markdown_path):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        decoded = json.loads(json_path.read_bytes())
        validate_contract("evaluation-report", decoded)
        self.assertEqual(decoded, report)

    def test_localized_labels_preserve_finding_wording_and_attribution(self) -> None:
        report = report_fixture("pt")
        markdown = html.unescape(render_markdown(report))
        for value in (
            "# Avaliação de currículo", "Sessão sequencial", "Falhou", "Indisponível",
            "Achados técnicos", fixtures.SYNTHETIC_FINDING["rationale"], "Pendente de revisão",
            "Referências de evidência", "career/projects.yaml", "/technologies/0", "estimativas heurísticas",
        ):
            self.assertIn(value, markdown)
        self.assertNotIn("Resumo executivo", markdown)

    def test_strategy_metadata_and_quick_qualitative_boundary(self) -> None:
        cases = (
            ("quick", "deterministic", "Deterministic"),
            ("standard", "single_session", "Sequential session"),
            ("deep", "subagents", "Independent subagents"),
        )
        for strategy, delivery, label in cases:
            with self.subTest(strategy=strategy):
                report = report_fixture()
                report.update(execution_strategy=strategy, execution_mode=delivery)
                if strategy == "quick":
                    report.update(validated_findings=[], proposed_changes=[])
                    report["agent_states"][0]["status"] = "skipped"
                markdown = render_markdown(report)
                self.assertIn(label, markdown)
                if strategy == "quick":
                    self.assertIn("No qualitative agents were executed.", markdown)
                    self.assertIn("Skipped", markdown)
                    self.assertNotIn("Technical findings", markdown)

    def test_comparison_keeps_shared_scores_partial_coverage_and_blockers(self) -> None:
        report = comparison_fixture(True)
        markdown = html.unescape(render_markdown(report))
        for value in (
            "Original (baseline)", "Tailored (candidate)", "Shared evaluation target | Job",
            "Shared-criterion score delta | -10.0", "Measured only for baseline", "Measured only for candidate",
            "Coverage difference (percentage points)", "Partial", "Not measured", "Approval blocked",
            fixtures.SYNTHETIC_FINDING["id"], "Python or JavaScript | Unclear",
        ):
            self.assertIn(value, markdown)
        decoded = json.loads(render_json(report))
        self.assertEqual(decoded["scoring"], report["scoring"])
        self.assertEqual(decoded["proposed_changes"][0]["status"], "pending_review")
        self.assertEqual(render_markdown(decoded), render_markdown(report))

    def test_comparison_without_shared_measurements_has_no_score_delta(self) -> None:
        markdown = html.unescape(render_markdown(comparison_fixture(False)))
        self.assertIn("No shared measured criteria.", markdown)
        self.assertNotIn("Shared-criterion score delta", markdown)
        self.assertIn("Coverage difference (percentage points) | -7.5", markdown)

    def test_summary_uses_only_validated_attributed_findings(self) -> None:
        report = report_fixture()
        report["consolidation"] = [{
            "variant_id": "baseline", "strengths": [fixtures.SYNTHETIC_FINDING["id"]],
            "weaknesses": [], "duplicates": [], "disagreements": [], "proposal_ids": [],
        }]
        markdown = render_markdown(report)
        self.assertIn("Executive summary", markdown)
        self.assertIn("Strengths | Technical | technical-baseline-1", markdown)
        self.assertNotIn("Improvement opportunities", markdown)

    def test_escapes_untrusted_markdown_html_and_autolinks(self) -> None:
        report = report_fixture()
        injected = "<script>alert(1)</script>\n# Injected | ![img](https://evil.test/x) www.evil.test `cmd`"
        report["validated_findings"][0]["finding"]["rationale"] = injected
        report["variants"][0]["label"] = "Original\n## Spoofed"
        markdown = render_markdown(report)
        for active in ("<script>", "\n# Injected", "\n## Spoofed", "![", "https://evil.test", "www.evil.test", "`cmd`"):
            self.assertNotIn(active, markdown)
        self.assertIn(" ".join(injected.split()), html.unescape(markdown))
        self.assertEqual(json.loads(render_json(report))["validated_findings"][0]["finding"]["rationale"], injected)

    def test_redacts_private_prose_and_rejects_private_structure(self) -> None:
        report = report_fixture()
        secrets = ("fixture@example.test", "+55 21 99999-1234", "private-value", "source evaluation secret")
        report["limitations"] = [
            f"Contact {secrets[0]} or {secrets[1]}.",
            f"api_key={secrets[2]}",
            f"source_notes: {secrets[3]}",
        ]
        for payload in (render_json(report), render_markdown(report)):
            for secret in secrets:
                self.assertNotIn(secret, payload)
        self.assertIn(secrets[0], report["limitations"][0])
        report["validated_findings"][0]["finding"]["evidence_references"] = [{
            "file": "career/profile.yaml", "record_id": None, "field_path": "/profile/contact/email",
        }]
        with self.assertRaises(ContractError):
            write_reports(self.root, report)
        self.assertFalse((self.root / "generated").exists())

    def test_invalid_approval_or_structured_contact_is_rejected_before_writing(self) -> None:
        report = report_fixture()
        report["proposed_changes"][0]["status"] = "approved"
        with self.assertRaises(ContractError):
            write_reports(self.root, report)
        report = report_fixture()
        report["contact"] = {"email": "fixture@example.test"}
        with self.assertRaises(ContractError):
            write_reports(self.root, report)
        self.assertFalse((self.root / "generated").exists())

    def test_output_refuses_traversal_and_symlinked_run(self) -> None:
        report = report_fixture()
        with self.assertRaises(BoundaryError):
            write_reports(self.root, {**report, "run_id": "../outside"})
        output = self.root / "generated/resumes/evaluation"
        output.mkdir(parents=True)
        (output / "synthetic-run").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(BoundaryError):
            write_reports(self.root, report)
        self.assertFalse((self.root / "report.json").exists())
        self.assertFalse((self.root / "report.md").exists())

    def test_ats_observation_retains_status_and_explicit_counts(self) -> None:
        report = report_fixture()
        report["observations"].extend(
            {"variant_id": "baseline", "criterion": f"essential_fields{suffix}", "value": value}
            for suffix, value in (("", 50), (".status", "measured"), (".numerator", 1), (".denominator", 2))
        )
        markdown = render_markdown(report)
        self.assertIn("Essential fields | 50 | Measured | 1 / 2", markdown)

    def test_existing_pair_or_single_artifact_is_never_overwritten(self) -> None:
        report = report_fixture()
        paths = write_reports(self.root, report)
        before = [path.read_bytes() for path in paths]
        with self.assertRaises(BoundaryError):
            write_reports(self.root, {**report, "report_language": "pt"})
        self.assertEqual([path.read_bytes() for path in paths], before)
        existing = paths[0].parent.parent / "incomplete/report.md"
        existing.parent.mkdir()
        existing.write_bytes(b"keep")
        with self.assertRaises(BoundaryError):
            write_reports(self.root, {**report, "run_id": "incomplete"})
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertFalse(existing.with_suffix(".json").exists())

    def test_pair_is_rolled_back_when_second_publication_fails(self) -> None:
        original_link = os.link

        def fail_json(source: str, destination: str, **kwargs: object) -> None:
            if destination == "report.json":
                raise OSError("simulated link failure")
            original_link(source, destination, **kwargs)

        with mock.patch("resume.evaluation.paths.os.link", side_effect=fail_json):
            with self.assertRaises(BoundaryError):
                write_reports(self.root, report_fixture())
        directory = self.root / "generated/resumes/evaluation/synthetic-run"
        self.assertEqual(list(directory.iterdir()), [])
        self.assertEqual(len(write_reports(self.root, report_fixture())), 2)

    def test_second_staging_failure_leaves_no_reports_or_temporary_files(self) -> None:
        outcomes = (None, OSError("simulated staging failure"))
        with mock.patch("resume.evaluation.paths.os.fsync", side_effect=outcomes):
            with self.assertRaises(BoundaryError):
                write_reports(self.root, report_fixture())
        directory = self.root / "generated/resumes/evaluation/synthetic-run"
        self.assertEqual(list(directory.iterdir()), [])
