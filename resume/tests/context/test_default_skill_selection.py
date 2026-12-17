from __future__ import annotations

import copy
import unittest
from pathlib import Path

import yaml

from resume.scripts.context import build_context


ROOT = Path(__file__).resolve().parents[3]


class DefaultSkillSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.canonical = build_context.load_yaml_files(ROOT / "career")
        with (ROOT / "resume/config/default.yaml").open(encoding="utf-8") as stream:
            cls.policy = yaml.safe_load(stream)

    def build(self, policy: dict[str, object], language: str = "en") -> dict[str, object]:
        return build_context.build_context(
            self.canonical, policy["default_resume"], language
        )

    def test_configured_items_keep_order_and_match_across_languages(self) -> None:
        english = self.build(copy.deepcopy(self.policy), "en")
        portuguese = self.build(copy.deepcopy(self.policy), "pt")
        selected_en = next(
            group["items"] for group in english["skills"]
            if group["id"] == "artificial_intelligence"
        )
        selected_pt = next(
            group["items"] for group in portuguese["skills"]
            if group["id"] == "artificial_intelligence"
        )
        configured = self.policy["default_resume"]["skills"]["include_items"][
            "artificial_intelligence"
        ]
        self.assertEqual(selected_en, configured)
        self.assertEqual(selected_pt, configured)

    def test_missing_item_policy_preserves_all_canonical_skills(self) -> None:
        policy = copy.deepcopy(self.policy)
        policy["default_resume"]["skills"].pop("include_items")
        context = self.build(policy)
        selected = next(
            group["items"] for group in context["skills"]
            if group["id"] == "artificial_intelligence"
        )
        self.assertEqual(
            selected, self.canonical["profile"]["skills"]["artificial_intelligence"]
        )

    def test_unknown_and_unselected_categories_are_rejected(self) -> None:
        for category, expected in (
            ("missing_group", "unknown canonical categories"),
            ("data_engineering", "not selected by include_groups"),
        ):
            with self.subTest(category=category):
                policy = copy.deepcopy(self.policy)
                policy["default_resume"]["skills"]["include_items"] = {
                    category: ["Python"]
                }
                with self.assertRaisesRegex(build_context.CareerDataError, expected):
                    self.build(policy)

    def test_unknown_duplicate_and_empty_skills_are_rejected(self) -> None:
        cases = (
            (["Not Canonical"], "unknown canonical skills"),
            (["RAG", "RAG"], "duplicate skills"),
            ([], "must not be empty"),
        )
        for items, expected in cases:
            with self.subTest(items=items):
                policy = copy.deepcopy(self.policy)
                policy["default_resume"]["skills"]["include_items"][
                    "artificial_intelligence"
                ] = items
                with self.assertRaisesRegex(build_context.CareerDataError, expected):
                    self.build(policy)


if __name__ == "__main__":
    unittest.main()
