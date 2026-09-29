from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from resume.scripts.context import build_context as base
from resume.scripts.job import build_job_context as jobs
from resume.scripts.job import build_job_resume as job_resume
from resume.scripts.job import expand_job_context as expansion
from resume.scripts.job import matching


class JobMatchingTests(unittest.TestCase):
    def test_third_project_must_clear_absolute_and_relative_gates(self) -> None:
        self.assertFalse(matching.qualifies_as_third_project(79, 100))
        self.assertTrue(matching.qualifies_as_third_project(80, 100))
        self.assertFalse(matching.qualifies_as_third_project(80, 200))
        self.assertTrue(matching.qualifies_as_third_project(120, 200))

    def test_commodity_skills_cannot_outrank_a_featured_stack_match(self) -> None:
        inventory = ["Python", "Git", "GitHub", "HTML5", "CSS3"]
        matched = set(inventory)
        job = "Python Git GitHub HTML CSS"
        tokens = matching.text_tokens(job)
        learning = {
            "id": "learning-app",
            "featured": False,
            "technologies": ["Git", "GitHub", "HTML5", "CSS3"],
            "concepts": [],
            "description": {"en": "A small page."},
            "highlights": {"en": ["Used Git and HTML."]},
        }
        featured = {
            "id": "stack-project",
            "featured": True,
            "technologies": ["Python"],
            "concepts": [],
            "description": {"en": "Pipelines."},
            "highlights": {"en": ["Built Python pipelines."]},
        }
        learning_score = matching.score_project(
            learning, 1, matched, tokens, inventory, job
        )[0]
        featured_score = matching.score_project(
            featured, 0, matched, tokens, inventory, job
        )[0]
        self.assertLessEqual(learning_score, 30)
        self.assertGreater(featured_score, learning_score)

    def test_token_overlap_alone_is_not_a_highly_relevant_experience(self) -> None:
        record = {
            "technologies": [],
            "concepts": [],
            "description": {"en": "data pipelines analytics warehouse models"},
            "highlights": {"en": ["data pipelines analytics warehouse models"]},
        }
        tokens = matching.text_tokens("data pipelines analytics warehouse models")
        score = matching.relevance_score(record, set(), tokens, [])
        self.assertLess(score, 100)
        self.assertFalse(matching.experience_is_highly_relevant(score))

    def test_one_technology_match_makes_an_experience_highly_relevant(self) -> None:
        record = {
            "technologies": ["Python"],
            "concepts": [],
            "description": {"en": "Services."},
            "highlights": {"en": ["Built services."]},
        }
        score = matching.relevance_score(record, {"Python"}, set(), ["Python"])
        self.assertGreaterEqual(score, 100)
        self.assertTrue(matching.experience_is_highly_relevant(score))

    def test_long_leading_line_is_not_a_job_title(self) -> None:
        long_title = "Software Engineer " + ("platform " * 20)
        self.assertGreater(len(long_title), 120)
        self.assertIsNone(matching.inferred_leading_title([long_title]))
        self.assertEqual(
            matching.inferred_leading_title(["Software Engineer"]),
            "Software Engineer",
        )

    def test_slugify_folds_accents_and_rejects_symbols(self) -> None:
        self.assertEqual(matching.slugify("Vaga Backend"), "vaga-backend")
        self.assertEqual(matching.slugify("São Paulo"), "sao-paulo")
        with self.assertRaises(matching.JobContextError):
            matching.slugify("!!!")

    def test_backend_keyword_can_support_testing_but_not_frontend(self) -> None:
        groups = {
            "languages": ["Python"],
            "testing": ["pytest"],
            "frontend": ["React"],
        }
        experiences = [{"technologies": ["pytest", "React"]}]
        selected = matching.filter_skill_groups(
            groups, ["Python"], experiences, ["backend"]
        )
        items = [item for group in selected for item in group["items"]]
        self.assertIn("pytest", items)
        self.assertNotIn("React", items)

    def test_data_keyword_can_support_data_engineering_but_not_frontend(self) -> None:
        groups = {
            "languages": ["Python"],
            "data_engineering": ["Databricks"],
            "frontend": ["React"],
        }
        experiences = [{"technologies": ["Databricks", "React"]}]
        selected = matching.filter_skill_groups(
            groups, ["Python"], experiences, ["data pipelines"]
        )
        items = [item for group in selected for item in group["items"]]
        self.assertIn("Databricks", items)
        self.assertNotIn("React", items)

    def test_job_description_must_be_a_nonempty_text_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(jobs.JobContextError, "not found"):
                jobs.read_job_description(root / "missing.txt")
            wrong_type = root / "job.md"
            wrong_type.write_text("hello", encoding="utf-8")
            with self.assertRaisesRegex(jobs.JobContextError, r"\.txt"):
                jobs.read_job_description(wrong_type)
            empty = root / "empty.txt"
            empty.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(jobs.JobContextError, "empty"):
                jobs.read_job_description(empty)
            oversized = root / "huge.txt"
            oversized.write_text("x" * 20, encoding="utf-8")
            with patch.object(jobs, "MAX_JOB_FILE_BYTES", 10):
                with self.assertRaisesRegex(jobs.JobContextError, "exceeds"):
                    jobs.read_job_description(oversized)
            valid = root / "role.txt"
            valid.write_text("Python", encoding="utf-8")
            self.assertEqual(jobs.read_job_description(valid), "Python")

    def test_title_label_strips_parenthetical_stack(self) -> None:
        self.assertEqual(
            job_resume.title_label("Backend Engineer (Python, AWS)", "ignored"),
            "Backend_Engineer",
        )

    def test_title_label_uses_slug_when_title_is_missing(self) -> None:
        self.assertEqual(
            job_resume.title_label(None, "data-engineer"), "data_engineer"
        )

    def test_title_label_rejects_a_blank_title(self) -> None:
        with self.assertRaises(job_resume.JobResumeError):
            job_resume.title_label("()", "data-engineer")

    def test_add_skill_creates_a_missing_group_without_duplicating(self) -> None:
        context = {"skills": [{"id": "languages", "items": ["Python"]}]}
        added = expansion.add_skill(context, "languages", "SQL")
        created = expansion.add_skill(added, "databases", "PostgreSQL")
        again = expansion.add_skill(created, "databases", "PostgreSQL")
        self.assertEqual(context["skills"][0]["items"], ["Python"])
        self.assertEqual(created["skills"][0]["items"], ["Python", "SQL"])
        self.assertEqual(created["skills"][1], {"id": "databases", "items": ["PostgreSQL"]})
        self.assertEqual(again["skills"][1]["items"], ["PostgreSQL"])

    def test_expansion_can_rank_a_highlight_that_is_not_first(self) -> None:
        canonical = base.load_yaml_files(jobs.CAREER_DIR)
        record = next(
            item
            for item in canonical["projects"]["projects"]
            if item["id"] == "wikipedia-live-analytics"
        )
        analysis = {
            "matched_skills": [],
            "keywords": [],
            "responsibilities": [],
            "required": [],
            "preferred": [],
        }
        built = expansion.project_context(
            record, "en", analysis, {"historical", "queries", "ranges"}
        )
        self.assertIn("historical", built["highlights"][0].lower())


if __name__ == "__main__":
    unittest.main()
