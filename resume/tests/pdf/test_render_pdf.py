from __future__ import annotations

import unittest

from resume.scripts.pdf import render_pdf


class RenderPdfTests(unittest.TestCase):
    def test_page_count_warning_uses_the_two_page_target(self) -> None:
        self.assertIsNone(render_pdf.page_count_warning(1))
        self.assertIsNone(render_pdf.page_count_warning(2))
        self.assertEqual(
            render_pdf.page_count_warning(3),
            "Warning: generated PDF has 3 pages; the target is at most 2",
        )
        self.assertEqual(
            render_pdf.page_count_warning(None),
            "Warning: could not determine generated PDF page count",
        )


if __name__ == "__main__":
    unittest.main()
