"""WordprocessingML helpers for filling an existing DOCX template.

Example:
    paragraph = make_bullet(prototype, "Built APIs")
"""

from __future__ import annotations

import re
from copy import deepcopy
from typing import cast
from xml.etree import ElementTree as ET


WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
XML_NS = "http://www.w3.org/XML/1998/namespace"
HYPERLINK_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
)

DOCUMENT_PATH = "word/document.xml"
DOCUMENT_RELS_PATH = "word/_rels/document.xml.rels"


def qn(namespace: str, name: str) -> str:
    """Build a Clark notation tag for an Open XML element.

    Example:
        qn(WORD_NS, "p")
    """
    return f"{{{namespace}}}{name}"


W_P = qn(WORD_NS, "p")
W_PPR = qn(WORD_NS, "pPr")
W_R = qn(WORD_NS, "r")
W_RPR = qn(WORD_NS, "rPr")
W_T = qn(WORD_NS, "t")
W_NUMPR = qn(WORD_NS, "numPr")
W_IND = qn(WORD_NS, "ind")
W_HYPERLINK = qn(WORD_NS, "hyperlink")
W_SECTPR = qn(WORD_NS, "sectPr")
R_ID = qn(REL_NS, "id")

# 9.5 pt. Portuguese copy is longer, so the body is one half-point under the
# 10 pt (20 half-points) template size.
PORTUGUESE_BODY_HALF_POINTS = 19
# 0.1 inch hanging indent for bullets that are not using Word numbering.
BULLET_HANGING_TWIPS = 144


class RenderError(ValueError):
    """Raised when a context or template cannot be rendered safely."""


def require_mapping(value: object, path: str) -> dict[str, object]:
    """Return value when it is a JSON object.

    Example:
        require_mapping({"name": "Ada"}, "candidate")
    """
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    raise RenderError(f"{path} is {value!r}; expected a JSON object")


def require_list(value: object, path: str) -> list[object]:
    """Return value when it is a JSON array.

    Example:
        require_list(["Python"], "skills[0].items")
    """
    if isinstance(value, list):
        return cast(list[object], value)
    raise RenderError(f"{path} is {value!r}; expected a JSON array")


def require_string(value: object, path: str) -> str:
    """Return a stripped non-empty string.

    Example:
        require_string("Ada", "candidate.name")
    """
    if isinstance(value, str) and value.strip():
        return value
    raise RenderError(f"{path} is {value!r}; expected a non-empty string")


def optional_string(value: object, path: str) -> str | None:
    """Return a string, or None when the field is JSON null.

    Example:
        optional_string(None, "contact.phone")
    """
    if value is None or isinstance(value, str):
        return value
    raise RenderError(f"{path} is {value!r}; expected a string or null")


def paragraph_text(paragraph: ET.Element) -> str:
    return "".join(node.text or "" for node in paragraph.iter(W_T))


def direct_runs(paragraph: ET.Element) -> list[ET.Element]:
    return [child for child in paragraph if child.tag == W_R]


def first_text_run(paragraph: ET.Element) -> ET.Element:
    """Return a run that can be cloned as the paragraph's text style."""
    for run in paragraph.iter(W_R):
        if paragraph_text(run).strip():
            return run
    for run in paragraph.iter(W_R):
        return run
    raise RenderError(
        "template paragraph has no w:r; expected a reusable text run"
    )


def hyperlink_run(paragraph: ET.Element) -> ET.Element:
    """Return the contact paragraph's hyperlink run prototype."""
    hyperlink = paragraph.find(W_HYPERLINK)
    if hyperlink is None:
        raise RenderError(
            "template contact paragraph has no w:hyperlink; "
            "expected a hyperlink prototype"
        )
    run = hyperlink.find(W_R)
    if run is None:
        raise RenderError(
            "template hyperlink has no w:r; expected a reusable run"
        )
    return run


def clear_paragraph(paragraph: ET.Element) -> None:
    for child in list(paragraph):
        if child.tag != W_PPR:
            paragraph.remove(child)


def clone_run_with_text(prototype: ET.Element, text: str) -> ET.Element:
    run = deepcopy(prototype)
    for child in list(run):
        if child.tag != W_RPR:
            run.remove(child)
    text_node = ET.SubElement(run, W_T)
    if text[:1].isspace() or text[-1:].isspace():
        text_node.set(qn(XML_NS, "space"), "preserve")
    text_node.text = text
    return run


def set_single_run_text(paragraph: ET.Element, text: str) -> ET.Element:
    prototype = first_text_run(paragraph)
    clear_paragraph(paragraph)
    paragraph.append(clone_run_with_text(prototype, text))
    return paragraph


def append_text(paragraph: ET.Element, prototype: ET.Element, text: str) -> None:
    paragraph.append(clone_run_with_text(prototype, text))


class RelationshipWriter:
    """Assigns fresh relationship ids for external hyperlinks."""

    def __init__(self, relationships: ET.Element) -> None:
        self.relationships = relationships
        self._drop_existing_hyperlinks()
        self.next_id = self._next_relationship_id()

    def _drop_existing_hyperlinks(self) -> None:
        for relationship in list(self.relationships):
            if relationship.get("Type") == HYPERLINK_REL_TYPE:
                self.relationships.remove(relationship)

    def _next_relationship_id(self) -> int:
        used_ids = [
            int(match.group(1))
            for relationship in self.relationships
            if (match := re.fullmatch(r"rId(\d+)", relationship.get("Id", "")))
        ]
        return max(used_ids, default=0) + 1

    def add(self, target: str) -> str:
        """Register an external hyperlink and return its rId.

        Example:
            writer.add("https://github.com/example")
        """
        relationship_id = f"rId{self.next_id}"
        self.next_id += 1
        relationship = ET.SubElement(
            self.relationships, qn(PACKAGE_REL_NS, "Relationship")
        )
        relationship.set("Id", relationship_id)
        relationship.set("Type", HYPERLINK_REL_TYPE)
        relationship.set("Target", target)
        relationship.set("TargetMode", "External")
        return relationship_id


def append_hyperlink(
    paragraph: ET.Element,
    relationships: RelationshipWriter,
    run_prototype: ET.Element,
    label: str,
    target: str,
) -> None:
    hyperlink = ET.Element(W_HYPERLINK)
    hyperlink.set(R_ID, relationships.add(target))
    hyperlink.append(clone_run_with_text(run_prototype, label))
    paragraph.append(hyperlink)


def has_numbering(paragraph: ET.Element) -> bool:
    properties = paragraph.find(W_PPR)
    return properties is not None and properties.find(W_NUMPR) is not None


def paragraph_properties(paragraph: ET.Element) -> ET.Element:
    properties = paragraph.find(W_PPR)
    if properties is not None:
        return properties
    properties = ET.Element(W_PPR)
    paragraph.insert(0, properties)
    return properties


def set_paragraph_flag(
    paragraph: ET.Element, name: str, enabled: bool = True
) -> None:
    properties = paragraph_properties(paragraph)
    flag = properties.find(qn(WORD_NS, name))
    if flag is None:
        flag = ET.SubElement(properties, qn(WORD_NS, name))
    flag.set(qn(WORD_NS, "val"), "1" if enabled else "0")


def set_paragraph_indent(paragraph: ET.Element, *, left: int, hanging: int) -> None:
    properties = paragraph_properties(paragraph)
    indent = properties.find(W_IND)
    if indent is None:
        indent = ET.SubElement(properties, W_IND)
    indent.set(qn(WORD_NS, "left"), str(left))
    indent.set(qn(WORD_NS, "hanging"), str(hanging))
    indent.attrib.pop(qn(WORD_NS, "firstLine"), None)


def set_run_size(properties: ET.Element, name: str, half_points: int) -> None:
    size = properties.find(qn(WORD_NS, name))
    if size is None:
        size = ET.SubElement(properties, qn(WORD_NS, name))
    size.set(qn(WORD_NS, "val"), str(half_points))


def set_paragraph_font_size(paragraph: ET.Element, half_points: int) -> None:
    for run in paragraph.iter(W_R):
        properties = run.find(W_RPR)
        if properties is None:
            properties = ET.Element(W_RPR)
            run.insert(0, properties)
        set_run_size(properties, "sz", half_points)
        set_run_size(properties, "szCs", half_points)


def apply_portuguese_body_font(paragraph: ET.Element, language: str) -> None:
    if language == "pt":
        set_paragraph_font_size(paragraph, PORTUGUESE_BODY_HALF_POINTS)


def make_bullet(prototype: ET.Element, text: str) -> ET.Element:
    """Clone a bullet paragraph, adding a hanging indent when unnumbered.

    Example:
        make_bullet(prototype, "Built APIs")
    """
    paragraph = deepcopy(prototype)
    numbered = has_numbering(paragraph)
    prefix = "" if numbered else "· "
    if not numbered:
        set_paragraph_indent(
            paragraph, left=BULLET_HANGING_TWIPS, hanging=BULLET_HANGING_TWIPS
        )
    return set_single_run_text(paragraph, prefix + text)


def append_heading(items: list[ET.Element], prototype: ET.Element, label: object) -> None:
    if not isinstance(label, str):
        raise RenderError(f"section label is {label!r}; expected a string")
    items.append(set_single_run_text(deepcopy(prototype), label))


def append_optional_bullet(
    items: list[ET.Element],
    prototype: ET.Element,
    text: str | None,
    language: str,
) -> None:
    if not text:
        return
    bullet = make_bullet(prototype, text)
    apply_portuguese_body_font(bullet, language)
    items.append(bullet)


def make_skill_paragraph(
    prototype: ET.Element, label: str, values: list[str]
) -> ET.Element:
    """Fill the template skill line with a category label and its values.

    Example:
        make_skill_paragraph(prototype, "Languages", ["Python"])
    """
    paragraph = deepcopy(prototype)
    runs = direct_runs(paragraph)
    if len(runs) < 2:
        raise RenderError(
            f"template skill paragraph has {len(runs)} direct runs; "
            "expected label and value runs"
        )
    label_run, value_run = runs[0], runs[1]
    clear_paragraph(paragraph)
    append_text(paragraph, label_run, f"{label}:")
    append_text(paragraph, value_run, f" {', '.join(values)}.")
    return paragraph
