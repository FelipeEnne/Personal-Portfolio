"""Checks for job-matching helpers that live beside the selector."""

from __future__ import annotations

import unittest

from resume.scripts.job.phrases import canonicalize_term, requirement_key, section_name
from resume.scripts.job.ranking import cap_commodity_only_score, featured_project_bonus
from resume.scripts.job.vocabulary import (
    COMMODITY_ONLY_PROJECT_SCORE_CAP,
    FEATURED_PROJECT_BOOST,
    GENERIC_PROJECT_SKILLS,
)


class JobUnitTests(unittest.TestCase):
    def test_section_name_recognizes_a_portuguese_heading(self) -> None:
        self.assertEqual(section_name("Requisitos obrigatórios:"), "required")
        self.assertIsNone(section_name("About the job"))

    def test_requirement_key_collapses_rest_aliases(self) -> None:
        self.assertEqual(requirement_key("RESTful API"), "rest-apis")
        self.assertEqual(requirement_key("back-end"), "backend")

    def test_alias_resolution_keeps_inventory_order(self) -> None:
        self.assertEqual(canonicalize_term("Node", ["Node.js", "Node"]), "Node.js")
        self.assertEqual(canonicalize_term("Node", ["Node", "Node.js"]), "Node")
        self.assertIsNone(canonicalize_term("unlisted", ["Node.js"]))

    def test_commodity_only_score_is_capped(self) -> None:
        capped = cap_commodity_only_score(90, set(GENERIC_PROJECT_SKILLS))
        self.assertEqual(capped, COMMODITY_ONLY_PROJECT_SCORE_CAP)

    def test_featured_bonus_needs_a_substantive_skill(self) -> None:
        record = {"featured": True}
        self.assertEqual(
            featured_project_bonus(record, {"Python"}), FEATURED_PROJECT_BOOST
        )
        self.assertEqual(featured_project_bonus(record, {"Git"}), 0)


if __name__ == "__main__":
    unittest.main()
