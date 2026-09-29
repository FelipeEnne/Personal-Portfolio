from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import yaml

from resume.scripts.context import build_context as base
from resume.scripts.docx import render_docx


WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def document_root(package: bytes) -> ET.Element:
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        return ET.fromstring(archive.read(render_docx.DOCUMENT_PATH))


def paragraph_text(paragraph: ET.Element) -> str:
    return "".join(node.text or "" for node in paragraph.iter(f"{WORD}t"))


def body_paragraphs(package: bytes) -> list[ET.Element]:
    body = document_root(package).find(f"{WORD}body")
    assert body is not None
    return [child for child in body if child.tag == f"{WORD}p"]


class RenderDocxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.canonical = base.load_yaml_files(base.CAREER_DIR)
        config = yaml.safe_load(base.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        cls.policy = config["default_resume"]

    def render(self, language: str) -> bytes:
        context = base.build_context(self.canonical, self.policy, language)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            context_path = root / "resume-context.json"
            output_path = root / "resume.docx"
            context_path.write_text(
                json.dumps(context, ensure_ascii=False), encoding="utf-8"
            )
            render_docx.render_docx(
                render_docx.TEMPLATE_DIR / f"template-{language}.docx",
                context_path,
                output_path,
                language,
            )
            self.context = context
            return output_path.read_bytes()

    def test_rendered_document_uses_canonical_name_and_section_labels(self) -> None:
        paragraphs = body_paragraphs(self.render("en"))
        self.assertEqual(paragraph_text(paragraphs[0]), self.context["candidate"]["name"])
        self.assertEqual(paragraph_text(paragraphs[1]), self.context["title"])
        self.assertEqual(paragraph_text(paragraphs[5]), "Technical Skills")
        company = self.context["experiences"][0]["company"].upper()
        experience_text = " ".join(paragraph_text(item) for item in paragraphs)
        self.assertIn(company, experience_text)

    def text_run_sizes(self, paragraph: ET.Element) -> set[str | None]:
        sizes: set[str | None] = set()
        for run in paragraph.iter(f"{WORD}r"):
            if not paragraph_text(run).strip():
                continue
            sizes.update(node.get(f"{WORD}val") for node in run.iter(f"{WORD}sz"))
        return sizes

    def test_portuguese_summary_uses_compact_body_font(self) -> None:
        paragraphs = body_paragraphs(self.render("pt"))
        self.assertEqual(self.text_run_sizes(paragraphs[3]), {"19"})
        self.assertEqual(paragraph_text(paragraphs[5]), "Habilidades Técnicas")

    def test_english_summary_keeps_the_template_font(self) -> None:
        summary = body_paragraphs(self.render("en"))[3]
        self.assertEqual(self.text_run_sizes(summary), {"20"})

    def test_unnumbered_bullet_uses_hanging_indent(self) -> None:
        paragraph = ET.Element(render_docx.W_P)
        run = ET.SubElement(paragraph, render_docx.W_R)
        ET.SubElement(run, render_docx.W_T).text = "prototype"
        bullet = render_docx.make_bullet(paragraph, "Built APIs")
        self.assertEqual(paragraph_text(bullet), "· Built APIs")
        indent = bullet.find(render_docx.W_PPR).find(render_docx.W_IND)
        self.assertIsNotNone(indent)
        self.assertEqual(indent.get(render_docx.qn(render_docx.WORD_NS, "left")), "144")
        self.assertEqual(
            indent.get(render_docx.qn(render_docx.WORD_NS, "hanging")), "144"
        )


if __name__ == "__main__":
    unittest.main()
