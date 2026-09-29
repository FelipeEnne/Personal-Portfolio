"""Checks for DOCX helpers that live beside the renderer."""

from __future__ import annotations

import unittest

from resume.scripts.docx.labels import format_date
from resume.scripts.docx.markup import RenderError, require_mapping
from resume.scripts.docx.sections import contact_parts


class DocxUnitTests(unittest.TestCase):
    def test_require_mapping_names_the_offending_value(self) -> None:
        with self.assertRaisesRegex(RenderError, "42"):
            require_mapping(42, "candidate")

    def test_format_date_rejects_an_impossible_month(self) -> None:
        with self.assertRaisesRegex(RenderError, "2020-13"):
            format_date("2020-13", "en")

    def test_format_date_uses_the_requested_language(self) -> None:
        self.assertEqual(format_date("2020-03", "pt"), "Março 2020")

    def test_contact_parts_keeps_text_before_links(self) -> None:
        parts = contact_parts(
            {
                "language": "en",
                "candidate": {"location": "Rio de Janeiro"},
                "contact": {"email": "ada@example.com", "phone": None},
                "links": {"github": "https://github.com/example"},
            }
        )
        self.assertEqual(
            parts,
            [
                ("text", "Rio de Janeiro", None),
                ("link", "ada@example.com", "mailto:ada@example.com"),
                ("link", "GitHub", "https://github.com/example"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
