"""Exercise local ATS input extraction with synthetic artifacts."""

from __future__ import annotations

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from resume.evaluation.checks.extraction import PopplerTools, extract_input
from resume.scripts.docx.markup import WORD_NS


class FakePoppler(PopplerTools):
    """Return canned Poppler responses without running a command."""

    def __init__(
        self, text: str | Exception | None, info: str | Exception | None = "Pages: 2",
    ) -> None:
        self.responses = {"pdftotext": text, "pdfinfo": info}
        self.snapshot_inputs: list[bytes] = []

    def run(self, program: str, *arguments: str) -> str | None:
        """Read the snapshot, then return the canned response for the named utility."""
        filename = arguments[-2] if program == "pdftotext" else arguments[-1]
        self.snapshot_inputs.append(Path(filename).read_bytes())
        response = self.responses[program]
        if isinstance(response, Exception):
            raise response
        return response


class ExtractionTests(TestCase):
    """Check successful and unavailable text and page-count extraction."""

    def setUp(self) -> None:
        """Create an isolated input directory for each test."""
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_pdf_uses_the_fingerprinted_snapshot_for_both_tools(self) -> None:
        content = b"%PDF-1.4\n% synthetic input"
        path = self.directory / "document.pdf"
        path.write_bytes(content)
        tools = FakePoppler("Habilidades Técnicas\nPython\f")
        result = extract_input(path, "pdf", tools=tools)
        self.assertEqual((result.status, result.pages.status, result.pages.value), ("measured", "measured", 2))
        self.assertEqual(result.text, "Habilidades Técnicas\nPython\f")
        self.assertEqual(result.fingerprint, {"kind": "pdf", "sha256": hashlib.sha256(content).hexdigest()})
        self.assertEqual(tools.snapshot_inputs, [content, content])
        self.assertEqual(path.read_bytes(), content)

    def test_pdf_tools_fail_independently_and_missing_tools_are_unmeasured(self) -> None:
        path = self.directory / "document.pdf"
        path.write_bytes(b"%PDF-1.4")
        cases = (
            (FakePoppler(None), "not_measured", "measured"),
            (FakePoppler("Text", None), "measured", "not_measured"),
            (FakePoppler(PermissionError("fake error")), "failed", "measured"),
            (FakePoppler("Text", "invalid metadata"), "measured", "failed"),
        )
        for tools, text_status, page_status in cases:
            with self.subTest(text=text_status, pages=page_status):
                result = extract_input(path, "pdf", tools=tools)
                self.assertEqual((result.status, result.pages.status), (text_status, page_status))
                self.assertTrue(result.limitations)

    def test_pdf_empty_text_is_observed_without_inventing_content(self) -> None:
        path = self.directory / "document.pdf"
        path.write_bytes(b"%PDF-1.4")
        result = extract_input(path, "pdf", tools=FakePoppler(" \n\f"))
        self.assertEqual(result.status, "measured")
        self.assertEqual(result.text, " \n\f")
        self.assertIn("Extraction returned no nonblank text.", result.limitations)

    def test_docx_paragraph_order_hyperlinks_tabs_and_hidden_runs(self) -> None:
        path = self.directory / "document.docx"
        body = (
            "<w:p><w:r><w:t>Technical Skills</w:t></w:r></w:p>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Python</w:t><w:tab/></w:r>"
            "<w:hyperlink><w:r><w:t>GraphQL</w:t></w:r></w:hyperlink>"
            "<w:r><w:rPr><w:vanish/></w:rPr><w:t>Hidden</w:t></w:r>"
            "<w:del><w:r><w:t>Deleted</w:t></w:r></w:del>"
            "</w:p></w:tc></w:tr></w:tbl>"
        )
        with ZipFile(path, "w") as archive:
            archive.writestr(
                "word/document.xml",
                f'<w:document xmlns:w="{WORD_NS}"><w:body>{body}</w:body></w:document>',
            )
        result = extract_input(path, "docx")
        self.assertEqual((result.status, result.text), ("measured", "Technical Skills\nPython\tGraphQL"))
        self.assertEqual(result.pages.status, "not_applicable")

    def test_missing_empty_and_malformed_inputs(self) -> None:
        path = self.directory / "unreadable"
        self.assertEqual(extract_input(path, "docx").status, "failed")
        self.assertIsNone(extract_input(self.directory, "pdf").fingerprint)
        path.write_bytes(b"")
        self.assertEqual(extract_input(path, "pdf").pages.status, "failed")
        path.write_bytes(b"bad")
        self.assertEqual(extract_input(path, "docx").status, "failed")
        self.assertEqual(extract_input(path, "pdf").status, "failed")
        self.assertEqual(extract_input(path, "context").status, "failed")
        with ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", "<invalid")
        self.assertEqual(extract_input(path, "docx").status, "failed")

    def test_structured_invalid_context_and_blank_posting_are_failed(self) -> None:
        path = self.directory / "document"
        path.write_text("{}", encoding="utf-8")
        context = extract_input(path, "context")
        self.assertEqual(context.status, "failed")
        self.assertIsNotNone(context.fingerprint)
        path.write_text(" \n", encoding="utf-8")
        self.assertEqual(extract_input(path, "job_description").status, "failed")

    def test_docx_rejects_document_type_declarations(self) -> None:
        path = self.directory / "document.docx"
        with ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", "<!DOCTYPE r [<!ENTITY e 'expanded'>]><r>&e;</r>")
        result = extract_input(path, "docx")
        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.text)
