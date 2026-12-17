"""Check Makefile request construction and literal argument transport."""

import os
import subprocess
from unittest import TestCase
from unittest.mock import patch

from resume.evaluation.make_cli import request_for, review_command
from resume.evaluation.paths import BoundaryError, input_parts


class EvaluatorMakeTests(TestCase):
    def test_job_accepts_localized_path_and_requires_context(self):
        with patch.dict(os.environ, {"JOB": "resume/jobs/Vaga São Paulo.txt"}, clear=True):
            with self.assertRaisesRegex(ValueError, "Set CONTEXT"):
                request_for("job", "pt")
            self.assertEqual(input_parts(os.environ["JOB"], "job_description")[-1], "Vaga São Paulo.txt")
        with self.assertRaises(BoundaryError):
            input_parts("resume/jobs/../Vaga.txt", "job_description")

    def test_review_uses_individual_decisions_and_exact_apply_ids(self):
        variables = {"RUN_ID": "run", "DECISION": "approved", "PROPOSAL_ID": "one",
                     "VARIANT_ID": "en", "PROPOSAL_IDS": "one two"}
        with patch.dict(os.environ, variables, clear=True):
            self.assertEqual(review_command("review"), ["review", "decide", "--", "run", "one", "approved"])
            self.assertEqual(review_command("apply"), ["apply_proposals", "--", "run", "en", "one", "two"])

    def test_make_command_line_value_stays_literal(self):
        result = subprocess.run(
            ["make", "evaluate-default-en", "REQUEST=$(error expanded untrusted input)"],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("$(error expanded untrusted input)", result.stderr)
