"""Deterministic tests for rubric loading and score calculations."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import yaml

from resume.evaluation.scoring import (
    DIMENSIONS,
    RUBRIC_PATH,
    Assessment,
    ScoringError,
    VariantAssessment,
    VariantResult,
    classify_score,
    load_rubric,
    score_evaluation,
)


class ScoringTests(TestCase):
    """Check score calculation independently of any agent runtime."""

    @classmethod
    def setUpClass(cls) -> None:
        """Load the checked-in rubric for tests such as the job-mode weight check."""
        cls.rubric = load_rubric()

    def score_variant(
        self, assessments: Mapping[str, Assessment], mode: str = "default",
        critical: tuple[str, ...] = ()
    ) -> VariantResult:
        """Score an assessment map, for example {'opening_clarity': Assessment('measured', 90)}."""
        variant = VariantAssessment("sample", assessments, critical)
        return score_evaluation(self.rubric, mode, [variant])["variants"][0]

    def test_rubric_weights_and_modes(self) -> None:
        expected = {
            "default": (25, 25, 25, 0, 15, 10),
            "profile": (20, 20, 30, 0, 20, 10),
            "job": (20, 15, 20, 25, 15, 5),
        }
        for mode, weights in expected.items():
            with self.subTest(mode=mode):
                self.assertEqual(tuple(self.rubric.weights[mode].values()), weights)
                self.assertEqual(sum(weights), 100)
                result = self.score_variant({}, mode)
                self.assertEqual(tuple(result["dimensions"]), DIMENSIONS)
                expected_status = "not_measured" if mode == "job" else "not_applicable"
                self.assertEqual(result["dimensions"]["job_compatibility"]["status"], expected_status)

    def test_invalid_rubric_weights(self) -> None:
        rubric_document = yaml.safe_load(RUBRIC_PATH.read_text(encoding="utf-8"))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "invalid-rubric.yaml"
            for weight in (-25, 15, float("nan"), float("inf"), True, "25"):
                with self.subTest(weight=weight), self.assertRaises(ScoringError):
                    rubric_document["weights"]["default"]["ats_compatibility"] = weight
                    path.write_text(yaml.safe_dump(rubric_document), encoding="utf-8")
                    load_rubric(path)

    def test_invalid_criterion_settings(self) -> None:
        rubric_document = yaml.safe_load(RUBRIC_PATH.read_text(encoding="utf-8"))
        criterion = rubric_document["dimensions"]["ats_compatibility"]["extractable_sections"]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "invalid-criterion.yaml"
            for weight in (0, -1, float("nan"), float("-inf")):
                with self.subTest(weight=weight), self.assertRaises(ScoringError):
                    criterion["weight"] = weight
                    path.write_text(yaml.safe_dump(rubric_document), encoding="utf-8")
                    load_rubric(path)

    def test_invalid_criterion_scores(self) -> None:
        cases = [
            Assessment("measured", score)
            for score in (-0.01, 100.01, float("nan"), float("inf"), True, None)
        ]
        cases.extend([Assessment("failed", 50), Assessment("not_applicable")])
        for assessment in cases:
            with self.subTest(assessment=assessment), self.assertRaises(ScoringError):
                self.score_variant({"opening_clarity": assessment})

    def test_rejects_unknown_mode_criterion_and_disabled_measurement(self) -> None:
        with self.assertRaisesRegex(ScoringError, "expected a known mode"):
            self.score_variant({}, "other")
        with self.assertRaisesRegex(ScoringError, "expected rubric IDs"):
            self.score_variant({"unknown": Assessment("measured", 50)})
        with self.assertRaisesRegex(ScoringError, "disabled criterion"):
            self.score_variant({"required_coverage": Assessment("measured", 50)})

    def test_weighted_complete_score(self) -> None:
        values = dict(zip(DIMENSIONS, (100, 80, 60, 0, 40, 20)))
        assessments = {
            name: Assessment("measured", values[item.dimension])
            for name, item in self.rubric.criteria.items()
            if item.dimension != "job_compatibility"
        }
        result = self.score_variant(assessments)
        self.assertEqual(result["overall_score"], 68)
        self.assertEqual(result["coverage"], 100)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["classification"], "needs_improvement")

    def test_partial_score_keeps_missing_and_failed_weights_in_coverage(self) -> None:
        result = self.score_variant(
            {
                "opening_clarity": Assessment("measured", 100),
                "scanability": Assessment("failed"),
                "a4_two_page_fit": Assessment("measured", 0),
                "layout_readability": Assessment("measured", 0),
            }
        )
        self.assertEqual(result["overall_score"], 55.56)
        self.assertEqual(result["coverage"], 22.5)
        self.assertEqual(result["status"], "partial")
        recruiter = result["dimensions"]["recruiter_impression"]
        self.assertEqual((recruiter["score"], recruiter["coverage"]), (100, 50))
        self.assertEqual(recruiter["criteria"]["scanability"]["status"], "failed")
        self.assertEqual(result["dimensions"]["technical_strength"]["status"], "not_measured")

    def test_allowed_inapplicability_reallocates_only_its_dimension_weight(self) -> None:
        result = self.score_variant(
            {
                "required_coverage": Assessment("measured", 75),
                "preferred_coverage": Assessment("not_applicable"),
            },
            "job",
        )
        self.assertEqual((result["overall_score"], result["coverage"]), (75, 25))
        job = result["dimensions"]["job_compatibility"]
        self.assertEqual(job["coverage"], 100)
        self.assertEqual(job["criteria"]["preferred_coverage"]["effective_weight"], 0)
        self.assertEqual(job["criteria"]["required_coverage"]["effective_weight"], 25)

    def test_no_measured_criteria_has_null_overall(self) -> None:
        result = self.score_variant({"structured_fields": Assessment("failed")})
        self.assertIsNone(result["overall_score"])
        self.assertIsNone(result["classification"])
        self.assertEqual(result["coverage"], 0)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["dimensions"]["ats_compatibility"]["status"], "failed")

    def test_critical_findings_block_approval_even_at_perfect_score(self) -> None:
        assessments = {
            name: Assessment("measured", 100)
            for name, item in self.rubric.criteria.items()
            if item.dimension != "job_compatibility"
        }
        result = self.score_variant(assessments, critical=("unsupported-metric",))
        self.assertEqual(result["overall_score"], 100)
        self.assertTrue(result["approval_blocked"])
        self.assertEqual(result["critical_finding_ids"], ["unsupported-metric"])

    def test_classification_thresholds_and_rounding(self) -> None:
        cases = (
            (0, "deficient"), (39.99, "deficient"), (40, "weak"),
            (59.99, "weak"), (60, "needs_improvement"), (69.99, "needs_improvement"),
            (70, "good"), (79.99, "good"), (80, "very_good"), (89.99, "very_good"),
            (89.994, "very_good"), (89.995, "excellent"), (90, "excellent"), (100, "excellent"),
        )
        for score, expected in cases:
            with self.subTest(score=score):
                self.assertEqual(classify_score(score), expected)
        result = self.score_variant({"opening_clarity": Assessment("measured", 89.995)})
        self.assertEqual((result["overall_score"], result["classification"]), (90, "excellent"))

    def test_aggregation_rounds_only_after_calculation(self) -> None:
        result = self.score_variant(
            {
                "opening_clarity": Assessment("measured", 80.004),
                "scanability": Assessment("measured", 80.005),
            }
        )
        recruiter = result["dimensions"]["recruiter_impression"]
        self.assertEqual(result["overall_score"], 80)
        self.assertEqual(recruiter["criteria"]["scanability"]["score"], 80.01)

    def test_comparison_uses_shared_measurements_and_reports_coverage_difference(self) -> None:
        baseline = VariantAssessment("baseline", {"required_coverage": Assessment("measured", 90)})
        candidate = VariantAssessment(
            "candidate",
            {"required_coverage": Assessment("measured", 70), "opening_clarity": Assessment("measured", 100)},
        )
        result = score_evaluation(self.rubric, "comparative", [baseline, candidate], target_mode="job")
        self.assertEqual(result["weight_mode"], "job")
        self.assertEqual(
            result["comparison"],
            {
                "shared_criteria": ["required_coverage"],
                "baseline_only_criteria": [],
                "candidate_only_criteria": ["opening_clarity"],
                "baseline_score": 90,
                "candidate_score": 70,
                "score_delta": -20,
                "coverage_delta": 7.5,
            },
        )

    def test_comparison_with_disjoint_measurements_has_no_delta(self) -> None:
        baseline = VariantAssessment("baseline", {"opening_clarity": Assessment("measured", 95)})
        candidate = VariantAssessment("candidate", {"scanability": Assessment("measured", 99)})
        result = score_evaluation(self.rubric, "comparative", [baseline, candidate])
        self.assertEqual(result["weight_mode"], "default")
        self.assertEqual(
            result["comparison"],
            {
                "shared_criteria": [],
                "baseline_only_criteria": ["opening_clarity"],
                "candidate_only_criteria": ["scanability"],
                "baseline_score": None,
                "candidate_score": None,
                "score_delta": None,
                "coverage_delta": 0,
            },
        )

    def test_comparison_reweights_inapplicability_on_a_common_basis(self) -> None:
        scores = {"required_coverage": Assessment("measured", 60)}
        baseline = VariantAssessment("baseline", {**scores, "preferred_coverage": Assessment("not_applicable")})
        candidate = VariantAssessment("candidate", {"required_coverage": Assessment("measured", 60)})
        result = score_evaluation(self.rubric, "comparative", [baseline, candidate], target_mode="job")
        self.assertEqual([item["coverage"] for item in result["variants"]], [25, 12.5])
        comparison = result["comparison"]
        assert comparison is not None
        self.assertEqual((comparison["score_delta"], comparison["coverage_delta"]), (0, -12.5))
