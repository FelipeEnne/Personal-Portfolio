"""Unit checks for portfolio career YAML validators."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from portfolio.scripts.context.career_values import (
    PortfolioDataError,
    localized_string,
    records_by_id,
    require_boolean,
    require_mapping,
    require_string,
    select_records,
    unique_string_list,
    validated_repo_file,
)


class CareerValuesTests(unittest.TestCase):
    def test_require_mapping_names_the_offending_value(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "42"):
            require_mapping(42, "profile")

    def test_require_string_rejects_blank_values(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "non-empty string"):
            require_string("   ", "profile.name")

    def test_require_boolean_rejects_truthy_non_bools(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "1"):
            require_boolean(1, "profile.show.phone")

    def test_unique_string_list_rejects_duplicates(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "Python"):
            unique_string_list(["Python", "Python"], "skills.include")

    def test_records_by_id_rejects_duplicate_ids(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "ada"):
            records_by_id(
                [{"id": "ada", "name": "A"}, {"id": "ada", "name": "B"}],
                "projects",
            )

    def test_localized_string_requires_the_requested_language(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "pt"):
            localized_string({"en": "Hello"}, "pt", "description")

    def test_select_records_preserves_include_order(self) -> None:
        records = {
            "first": {"id": "first"},
            "second": {"id": "second"},
        }
        selected = select_records(records, ["second", "first"], "projects.include")
        self.assertEqual([record["id"] for record in selected], ["second", "first"])

    def test_select_records_rejects_unknown_ids(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "missing"):
            select_records({"known": {"id": "known"}}, ["missing"], "projects.include")

    def test_validated_repo_file_allows_nullable_none(self) -> None:
        self.assertIsNone(validated_repo_file(None, "image", nullable=True))

    def test_validated_repo_file_rejects_absolute_paths(self) -> None:
        with self.assertRaisesRegex(PortfolioDataError, "relative"):
            validated_repo_file("/tmp/image.png", "image", nullable=False)

    def test_validated_repo_file_rejects_paths_outside_the_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with patch(
                "portfolio.scripts.context.career_values.REPOSITORY_ROOT",
                root,
            ):
                with self.assertRaisesRegex(PortfolioDataError, "inside the repository"):
                    validated_repo_file("../escape.png", "image", nullable=False)

    def test_validated_repo_file_accepts_an_existing_relative_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            asset = root / "assets" / "image.png"
            asset.parent.mkdir(parents=True)
            asset.write_bytes(b"png")
            with patch(
                "portfolio.scripts.context.career_values.REPOSITORY_ROOT",
                root,
            ):
                self.assertEqual(
                    validated_repo_file("assets/image.png", "image", nullable=False),
                    "assets/image.png",
                )

    def test_validated_repo_file_rejects_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with patch(
                "portfolio.scripts.context.career_values.REPOSITORY_ROOT",
                root,
            ):
                with self.assertRaisesRegex(PortfolioDataError, "does not exist"):
                    validated_repo_file("assets/missing.png", "image", nullable=False)


if __name__ == "__main__":
    unittest.main()
