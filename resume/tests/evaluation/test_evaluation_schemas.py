"""Exercise the evaluator's JSON contracts with synthetic inputs."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import TestCase

from jsonschema import Draft202012Validator, RefResolver, ValidationError

from resume.evaluation.contracts import ContractError, parse_json
from resume.evaluation.scoring import Assessment, VariantAssessment, load_rubric, score_evaluation


SCHEMA_DIR = Path(__file__).resolve().parents[2] / "evaluation" / "schemas"
SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"
VERSION = "1.0.0"
SYNTHETIC_VARIANT = {
    "id": "baseline",
    "label": "Baseline",
    "context_path": "synthetic/baseline.json",
    "pdf_path": "synthetic/baseline.pdf",
    "docx_path": "synthetic/baseline.docx",
}
SYNTHETIC_EVIDENCE = {
    "file": "career/projects.yaml",
    "record_id": "sample-project",
    "field_path": "/technologies/0",
}
SYNTHETIC_FINDING = {
    "id": "technical-baseline-1",
    "criterion": "technical_specificity",
    "severity": "low",
    "rationale": "The project describes a concrete technology.",
    "resume_location": "/projects/0/technologies/0",
    "evidence_references": [SYNTHETIC_EVIDENCE],
}
SYNTHETIC_PROPOSAL = {
    "id": "proposal-1",
    "variant_id": "baseline",
    "finding_id": SYNTHETIC_FINDING["id"],
    "target": "/projects/0/highlights",
    "proposed_change": "Move the technology highlight earlier.",
    "status": "pending_review",
    "evidence_references": [SYNTHETIC_EVIDENCE],
}
COMPLETED_RESULT = {
    "schema_version": VERSION,
    "agent_role": "technical",
    "variant_id": "baseline",
    "status": "completed",
    "findings": [SYNTHETIC_FINDING],
    "limitations": [],
    "evidence_references": [],
}


class LocalSchemaResolver(RefResolver):
    """Resolve only schemas loaded into the test store."""

    def resolve_remote(self, uri: str) -> object:
        """Reject an unloaded schema, for example an unknown HTTPS schema ID."""
        raise AssertionError(f"Unloaded schema URI {uri!r}; expected a local schema")


class EvaluationSchemaTests(TestCase):
    def test_json_rejects_overflow_and_unpaired_surrogates(self) -> None:
        for payload in (b'{"score": 1e999}', b'{"name": "\\ud800"}', b'{"\\udfff": "value"}'):
            with self.subTest(payload=payload), self.assertRaises(ContractError):
                parse_json(payload)
        self.assertEqual(parse_json(b'{"name": "\\ud83d\\ude00", "score": 1e2}'), {"name": "😀", "score": 100.0})

    """Validate schema definitions and behavior without a model runtime."""

    @classmethod
    def setUpClass(cls) -> None:
        """Load contract files, such as evaluation-request.schema.json."""
        cls.schemas = {
            path.name.removesuffix(".schema.json"): json.loads(
                path.read_text(encoding="utf-8")
            )
            for path in SCHEMA_DIR.glob("*.schema.json")
        }
        cls.schema_store = {schema["$id"]: schema for schema in cls.schemas.values()}

    def validate_contract(self, name: str, instance: dict[str, object]) -> None:
        """Validate a payload, for example an evaluation-request instance."""
        schema = self.schemas[name]
        resolver = LocalSchemaResolver.from_schema(schema, store=self.schema_store)
        Draft202012Validator(schema, resolver=resolver).validate(instance)

    def test_schemas_use_draft_2020_12(self) -> None:
        self.assertEqual(
            set(self.schemas),
            {"evaluation-request", "agent-result", "evaluation-report", "review-decision", "revision-manifest"},
        )
        for name, schema in self.schemas.items():
            with self.subTest(schema=name):
                self.assertEqual(schema["$schema"], SCHEMA_DRAFT)
                Draft202012Validator.check_schema(schema)

    def test_valid_requests_in_both_languages(self) -> None:
        comparison = {
            "id": "alternative",
            "label": "Alternative",
            "context_path": "b.json",
        }
        cases = [
            {"mode": "default"},
            {"mode": "profile", "profile_id": "backend"},
            {"mode": "job", "job_description_path": "synthetic/posting.txt"},
            {"mode": "comparative", "variants": [SYNTHETIC_VARIANT, comparison]},
        ]
        for language in ("en", "pt"):
            for case in cases:
                with self.subTest(language=language, mode=case["mode"]):
                    self.validate_contract(
                        "evaluation-request",
                        {
                            "schema_version": VERSION,
                            "report_language": language,
                            "variants": [SYNTHETIC_VARIANT],
                            **case,
                        },
                    )

    def test_rejects_invalid_request_modes_and_targets(self) -> None:
        variants = [SYNTHETIC_VARIANT, {**SYNTHETIC_VARIANT, "id": "alternative"}]
        cases = [
            {"mode": "portfolio"},
            {"mode": "profile"},
            {"mode": "job"},
            {"mode": "default", "profile_id": "backend"},
            {
                "mode": "comparative",
                "variants": variants,
                "profile_id": "backend",
                "job_description_path": "posting.txt",
            },
        ]
        for case in cases:
            with self.subTest(request=case), self.assertRaises(ValidationError):
                self.validate_contract(
                    "evaluation-request",
                    {
                        "schema_version": VERSION,
                        "report_language": "en",
                        "variants": [SYNTHETIC_VARIANT],
                        **case,
                    },
                )

    def test_comparative_requires_exactly_two_variants(self) -> None:
        variants = [
            {**SYNTHETIC_VARIANT, "id": f"variant-{index}"} for index in range(3)
        ]
        for count in (0, 1, 3):
            with self.subTest(count=count), self.assertRaises(ValidationError):
                self.validate_contract(
                    "evaluation-request",
                    {
                        "schema_version": VERSION,
                        "mode": "comparative",
                        "report_language": "en",
                        "variants": variants[:count],
                    },
                )

    def test_accepts_explicit_profile_field_reference(self) -> None:
        profile_field = {
            "file": "career/profile.yaml",
            "record_id": None,
            "field_path": "/skills/backend/0",
        }
        self.validate_contract(
            "agent-result",
            {**COMPLETED_RESULT, "evidence_references": [profile_field]},
        )

    def test_rejects_invalid_evidence_reference_shapes(self) -> None:
        for overrides in (
            {"file": "career/other.yaml"},
            {"record_id": None},
            {"field_path": "technologies.0"},
            {"field_path": "/technologies/~2"},
            {"file": "career/profile.yaml", "field_path": "/skills/backend/0"},
            {"file": "career/profile.yaml", "record_id": None, "field_path": "/other"},
        ):
            finding = {
                **SYNTHETIC_FINDING,
                "evidence_references": [{**SYNTHETIC_EVIDENCE, **overrides}],
            }
            with self.subTest(reference=overrides), self.assertRaises(ValidationError):
                self.validate_contract(
                    "agent-result", {**COMPLETED_RESULT, "findings": [finding]}
                )

    def test_incomplete_agent_results_cannot_include_findings(self) -> None:
        for status in ("failed", "skipped", "not_applicable"):
            partial = {
                **COMPLETED_RESULT,
                "status": status,
                "limitations": ["No review."],
            }
            with self.subTest(status=status):
                self.validate_contract("agent-result", {**partial, "findings": []})
                with self.assertRaises(ValidationError):
                    self.validate_contract("agent-result", partial)

    def test_finding_accepts_requirement_id_without_canonical_evidence(self) -> None:
        gap = {
            "id": "job-match-1",
            "criterion": "required_skill",
            "severity": "medium",
            "rationale": "The requirement has no known canonical evidence.",
            "requirement_id": "required-1",
            "evidence_references": [],
        }
        self.validate_contract(
            "agent-result",
            {**COMPLETED_RESULT, "agent_role": "job_match", "findings": [gap]},
        )

    def test_agent_result_rejects_malformed_fields(self) -> None:
        unlocated = {
            key: value
            for key, value in SYNTHETIC_FINDING.items()
            if key != "resume_location"
        }
        for invalid in (
            {**COMPLETED_RESULT, "agent_role": "unknown"},
            {**COMPLETED_RESULT, "findings": [unlocated]},
            {
                **COMPLETED_RESULT,
                "findings": [{**SYNTHETIC_FINDING, "severity": "urgent"}],
            },
        ):
            with self.subTest(result=invalid), self.assertRaises(ValidationError):
                self.validate_contract("agent-result", invalid)

    def test_partial_report_preserves_agent_states(self) -> None:
        report = self.partial_report()
        self.validate_contract("evaluation-report", report)
        self.validate_contract(
            "evaluation-report",
            {**report, "validated_findings": [], "proposed_changes": []},
        )

    def test_report_rejects_approved_and_applied_proposals(self) -> None:
        for status in ("approved", "applied"):
            proposal = {**SYNTHETIC_PROPOSAL, "status": status}
            with self.subTest(status=status), self.assertRaises(ValidationError):
                self.validate_contract(
                    "evaluation-report",
                    {**self.partial_report(), "proposed_changes": [proposal]},
                )

    def test_accepts_scoring_output_with_unresolved_factual_finding(self) -> None:
        rubric = load_rubric()
        critical_ids = (SYNTHETIC_FINDING["id"],)
        scores = score_evaluation(
            rubric, "default", [VariantAssessment("baseline", critical_finding_ids=critical_ids)]
        )
        report = {**self.partial_report(), "rubric_version": rubric.version, "scoring": scores}
        self.validate_contract("evaluation-report", report)
        scores["variants"][0]["approval_blocked"] = False
        with self.assertRaises(ValidationError):
            self.validate_contract("evaluation-report", report)

    def test_accepts_comparative_scoring_output_only_in_comparative_report(self) -> None:
        rubric = load_rubric()
        scores = score_evaluation(
            rubric,
            "comparative",
            [
                VariantAssessment("baseline", {"opening_clarity": Assessment("measured", 60)}),
                VariantAssessment("candidate", {"opening_clarity": Assessment("measured", 70)}),
            ],
        )
        report = {**self.partial_report(), "rubric_version": rubric.version, "scoring": scores}
        self.validate_contract("evaluation-report", {**report, "mode": "comparative"})
        with self.assertRaises(ValidationError):
            self.validate_contract("evaluation-report", report)

    @staticmethod
    def partial_report() -> dict[str, object]:
        """Return a report with a completed review and a failed ATS check."""
        variant = {"variant_id": "baseline"}
        return {
            "schema_version": VERSION,
            "run_id": "synthetic-run",
            "mode": "default",
            "report_language": "pt",
            "input_fingerprints": [{**variant, "kind": "context", "sha256": "a" * 64}],
            "canonical_revision": "b" * 64,
            "rubric_version": "test-fixture",
            "execution_mode": "single_session",
            "agent_states": [
                {**variant, "agent_role": "technical", "status": "completed"},
                {**variant, "agent_role": "ats", "status": "failed"},
            ],
            "observations": [{**variant, "criterion": "pdf_pages", "value": None}],
            "validated_findings": [
                {**variant, "agent_role": "technical", "finding": SYNTHETIC_FINDING}
            ],
            "proposed_changes": [SYNTHETIC_PROPOSAL],
            "limitations": ["PDF page count unavailable."],
        }
