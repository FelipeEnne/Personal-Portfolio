"""Tests for the private JobPilot career export contract."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from portfolio.scripts.integration import jobpilot_export
from portfolio.scripts.context.career_values import PortfolioDataError


def sample_career() -> dict[str, dict[str, object]]:
    description = {"en": "Sample description", "pt": "Descrição de exemplo"}
    return {
        "profile": {"profile": {"name": "Candidate", "title": {"en": "Engineer", "pt": "Engenheiro"}, "summary": {"en": "Summary", "pt": "Resumo"}, "location": "Remote", "contact": {"email": "private@example.com"}}, "skills": {"backend": ["Python"]}},
        "experiences": {"experiences": [{
            "id": "role-1", "company": "Example", "role": description,
            "employment_type": None, "location": None, "start_date": "2020",
            "end_date": None, "current": True, "technologies": ["Python"],
            "highlights": {"en": ["First point", "Second point"], "pt": ["Primeiro ponto"]},
            "source_notes": {"private": "omit"},
        }]},
        "projects": {"projects": [{
            "id": "project-1", "name": "Example", "type": "personal", "status": None,
            "featured": False, "description": description, "highlights": description,
            "technologies": [], "concepts": [], "sources": [],
            "links": {"github": None, "demo": None},
            "skill_evidence": {"professional": False, "project_based": True},
        }]},
        "education": {"education": [{
            "id": "degree-1", "institution": "Example", "degree": description,
            "field": description, "description": description, "level": None,
            "start_date": "2020", "end_date": None, "location": None, "topics": [],
        }]},
        "certifications": {"certifications": [{
            "id": "cert-1", "name": "Example", "issuer": "Example", "category": "course",
            "skills": [], "level": None, "issue_date": None, "expiration_date": None,
            "credential_url": None, "featured": False, "resume_eligible": False,
        }]},
    }


class JobPilotExportTests(unittest.TestCase):
    def test_build_export_keeps_career_records_and_omits_contact_details(self) -> None:
        with patch.object(jobpilot_export, "canonical_revision", return_value="a" * 64):
            result = jobpilot_export.build_export(sample_career(), "2026-11-19T12:00:00+00:00")

        self.assertEqual(result["schemaVersion"], "1.0.0")
        self.assertEqual(result["skills"], [{"category": "backend", "name": "Python"}])
        self.assertNotIn("contact", result["profile"])
        self.assertNotIn("source_notes", result["experiences"][0])

    def test_clean_records_rejects_non_list_shape(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "expected a list of records"):
            jobpilot_export.clean_records({"id": "record"}, "career.projects")

    def test_canonical_revision_hashes_filenames_and_file_contents(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            names = jobpilot_export.PRIVATE_SOURCE_FILES
            for name in names:
                (root / name).write_text(name, encoding="utf-8")
            with patch.object(jobpilot_export, "CAREER_DIR", root):
                actual = jobpilot_export.canonical_revision()

        expected = hashlib.sha256("".join(name + name for name in names).encode()).hexdigest()
        self.assertEqual(actual, expected)

    def test_main_writes_schema_validated_export_to_requested_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "career-profile.json"
            argv = ["jobpilot_export.py", "--output", str(output)]
            with patch("sys.argv", argv), patch.object(jobpilot_export, "load_canonical_data", return_value=sample_career()), patch.object(jobpilot_export, "canonical_revision", return_value="a" * 64):
                result = jobpilot_export.main()

            self.assertEqual(result, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["source"]["revision"], "a" * 64)
            self.assertEqual(payload["experiences"][0]["highlights"]["en"], "First point\nSecond point")
            self.assertEqual(payload["projects"][0]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
