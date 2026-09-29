"""Unit checks for portfolio project selection and presentation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from portfolio.scripts.context.career_values import PortfolioDataError
from portfolio.scripts.context.project_entries import (
    build_projects,
    presentation_map,
    require_selected_presentation,
)


def sample_project(
    project_id: str,
    *,
    featured: bool = True,
    github: str | None = "https://github.com/example/repo",
    demo: str | None = None,
) -> dict[str, object]:
    return {
        "id": project_id,
        "name": project_id.replace("-", " ").title(),
        "featured": featured,
        "description": {"en": f"{project_id} en", "pt": f"{project_id} pt"},
        "technologies": ["Python", "Docker"],
        "links": {"github": github, "demo": demo},
    }


class ProjectEntriesTests(unittest.TestCase):
    def test_presentation_map_rejects_unknown_project_ids(self) -> None:
        records = {"known": sample_project("known")}
        policy = {"presentation": {"unknown": {"image": None}}}
        with self.assertRaisesRegex(PortfolioDataError, "unknown"):
            presentation_map(policy, records)

    def test_require_selected_presentation_rejects_missing_entries(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "selected"):
            require_selected_presentation(["alpha"], {"beta": {"image": None}})

    def test_build_projects_preserves_include_order_and_localized_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            image = root / "assets" / "alpha.png"
            image.parent.mkdir(parents=True)
            image.write_bytes(b"png")
            canonical = {
                "projects": [
                    sample_project("alpha", demo="https://example.com/demo"),
                    sample_project("beta", github=None),
                ]
            }
            policy = {
                "include": ["beta", "alpha"],
                "presentation": {
                    "alpha": {"image": "assets/alpha.png"},
                    "beta": {"image": None},
                },
            }
            warnings: list[str] = []
            with patch(
                "portfolio.scripts.context.career_values.REPOSITORY_ROOT",
                root,
            ):
                projects = build_projects(canonical, policy, "en", warnings)

        self.assertEqual([project["id"] for project in projects], ["beta", "alpha"])
        self.assertEqual(projects[0]["description"], "beta en")
        self.assertEqual(projects[0]["links"]["github"], None)
        self.assertEqual(projects[1]["links"]["demo"], "https://example.com/demo")
        self.assertEqual(projects[1]["image"], "assets/alpha.png")
        self.assertIn("project 'beta' has no presentation image configured", warnings)

    def test_build_projects_warns_when_a_selected_project_is_not_featured(self) -> None:
        canonical = {
            "projects": [sample_project("alpha", featured=False)],
        }
        policy = {
            "include": ["alpha"],
            "presentation": {"alpha": {"image": None}},
        }
        warnings: list[str] = []
        projects = build_projects(canonical, policy, "pt", warnings)
        self.assertEqual(projects[0]["description"], "alpha pt")
        self.assertFalse(projects[0]["featured"])
        self.assertIn("selected project 'alpha' is not marked featured", warnings)
        self.assertIn("project 'alpha' has no presentation image configured", warnings)


if __name__ == "__main__":
    unittest.main()
