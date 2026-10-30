from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from resume.scripts.profiles.generate_profile import (
    ProfileBuildError,
    generate_profile,
    prepare_profile_context,
    profile_artifact_paths,
    profile_config_path,
)
from resume.scripts.profiles import generate_profile as profile_generator


class FakeDocxRenderer:
    calls: list[tuple[object, object, object, object]] = []

    @classmethod
    def render(
        cls, template: object, context: object, output: object, language: object
    ) -> None:
        cls.calls.append((template, context, output, language))


class FakePdfRenderer:
    calls: list[tuple[object, object]] = []

    @classmethod
    def convert(cls, source: object, destination: object) -> None:
        cls.calls.append((source, destination))


class GenerateProfileTests(unittest.TestCase):
    def test_profile_config_path_returns_known_profile_file(self) -> None:
        self.assertEqual(
            profile_config_path("frontend"),
            profile_generator.PROFILE_CONFIG_DIR / "frontend.yaml",
        )

    def test_profile_config_path_rejects_path_traversal(self) -> None:
        with self.assertRaisesRegex(ProfileBuildError, "expected a profile slug"):
            profile_config_path("../default")

    def test_profile_artifact_paths_rejects_unsupported_language(self) -> None:
        with self.assertRaisesRegex(ProfileBuildError, "expected 'en' or 'pt'"):
            profile_artifact_paths("frontend", "fr")

    def test_prepare_profile_context_applies_localized_presentation(self) -> None:
        context = {"title": "Full Stack Developer", "summary": "General summary"}
        metadata = {
            "id": "frontend",
            "title": {"en": "Frontend Developer", "pt": "Desenvolvedor Frontend"},
            "summary": {"en": "Frontend focus", "pt": "Foco frontend"},
        }

        result = prepare_profile_context(context, metadata, "frontend", "pt")

        self.assertEqual(result["title"], "Desenvolvedor Frontend")
        self.assertEqual(result["summary"], "Foco frontend")
        self.assertEqual(context["title"], "Full Stack Developer")

    def test_prepare_profile_context_rejects_mismatched_profile_id(self) -> None:
        metadata = {
            "id": "backend",
            "title": {"en": "Backend Developer", "pt": "Desenvolvedor Backend"},
            "summary": {"en": "Backend focus", "pt": "Foco backend"},
        }

        with self.assertRaisesRegex(ProfileBuildError, "does not match"):
            prepare_profile_context({}, metadata, "frontend", "en")

    def test_generate_profile_writes_separate_context_and_uses_renderers(self) -> None:
        with tempfile.TemporaryDirectory() as output_dir:
            output_root = Path(output_dir)
            FakeDocxRenderer.calls = []
            FakePdfRenderer.calls = []
            with (
                patch.object(profile_generator, "PROFILE_OUTPUT_DIR", output_root),
                patch.object(
                    profile_generator.docx_renderer,
                    "render_docx",
                    FakeDocxRenderer.render,
                ),
                patch.object(
                    profile_generator.pdf_renderer,
                    "convert_docx_to_pdf",
                    FakePdfRenderer.convert,
                ),
                patch.object(
                    profile_generator.pdf_renderer, "pdf_page_count", return_value=2
                ),
            ):
                context_path, docx_path, pdf_path = generate_profile("frontend", "en")

            context = profile_generator.json.loads(
                context_path.read_text(encoding="utf-8")
            )

        self.assertEqual(context["title"], "Frontend Developer")
        self.assertEqual(context_path.parent.name, "frontend")
        self.assertEqual(docx_path.suffix, ".docx")
        self.assertEqual(pdf_path.suffix, ".pdf")
        self.assertEqual(len(FakeDocxRenderer.calls), 1)
        self.assertEqual(len(FakePdfRenderer.calls), 1)

    def test_all_profile_configs_build_contexts_in_both_languages(self) -> None:
        for profile_id in ("full-stack", "frontend", "backend", "data-engineer"):
            for language in ("en", "pt"):
                with self.subTest(profile=profile_id, language=language):
                    context = profile_generator.build_profile_context(
                        profile_id, language
                    )
                    self.assertEqual(context["language"], language)
                    self.assertTrue(context["title"])
                    self.assertTrue(context["summary"])

    def test_profile_config_path_rejects_unknown_profile(self) -> None:
        with self.assertRaisesRegex(ProfileBuildError, "no config file"):
            profile_generator.load_profile_config("unknown-profile")


if __name__ == "__main__":
    unittest.main()
