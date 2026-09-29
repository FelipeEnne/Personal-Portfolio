"""Assemble resume body paragraphs from a context and template prototypes."""

from __future__ import annotations

from copy import deepcopy
from xml.etree import ElementTree as ET

from resume.scripts.docx.history import append_education, append_experiences
from resume.scripts.docx.labels import (
    MIN_TEMPLATE_PARAGRAPHS,
    TEMPLATE_PARAGRAPH_INDEX,
    language_labels,
    skill_category_label,
)
from resume.scripts.docx.markup import (
    WORD_NS,
    W_P,
    W_SECTPR,
    RelationshipWriter,
    RenderError,
    append_heading,
    append_hyperlink,
    append_text,
    apply_portuguese_body_font,
    clear_paragraph,
    first_text_run,
    hyperlink_run,
    make_skill_paragraph,
    optional_string,
    qn,
    require_list,
    require_mapping,
    require_string,
    set_single_run_text,
)
from resume.scripts.docx.project_blocks import append_certifications, append_projects


ContactPart = tuple[str, str, str | None]
ParagraphList = list[ET.Element]
Prototypes = dict[str, ET.Element]


def document_body(document: ET.Element) -> ET.Element:
    body = document.find(qn(WORD_NS, "body"))
    if body is None:
        raise RenderError("template document has no body; expected a w:body element")
    return body


def prototype_paragraphs(body: ET.Element) -> Prototypes:
    paragraphs = [child for child in body if child.tag == W_P]
    if len(paragraphs) < MIN_TEMPLATE_PARAGRAPHS:
        raise RenderError(
            f"template has {len(paragraphs)} paragraphs; "
            f"expected at least {MIN_TEMPLATE_PARAGRAPHS}"
        )
    return {
        name: paragraphs[index] for name, index in TEMPLATE_PARAGRAPH_INDEX.items()
    }


def require_section_properties(body: ET.Element) -> ET.Element:
    section_properties = body.find(W_SECTPR)
    if section_properties is None:
        raise RenderError("template body has no sectPr; expected w:sectPr")
    return section_properties


def append_optional_text(parts: list[ContactPart], value: str | None) -> None:
    if value:
        parts.append(("text", value, None))


def profile_link_label(language: object, key: str) -> str:
    if key != "portfolio":
        return {"github": "GitHub", "linkedin": "LinkedIn", "medium": "Medium"}[key]
    return "Portfolio" if language == "en" else "Portfólio"


def append_profile_links(
    parts: list[ContactPart], links: dict[str, object], language: object
) -> None:
    for key in ("github", "linkedin", "medium", "portfolio"):
        target = optional_string(links.get(key), f"links.{key}")
        if target:
            parts.append(("link", profile_link_label(language, key), target))


def contact_parts(context: dict[str, object]) -> list[ContactPart]:
    """Collect the contact line as text and hyperlink parts.

    Example:
        contact_parts({"candidate": {"location": "Rio"}, "contact": {}, "links": {}, "language": "en"})
    """
    candidate = require_mapping(context.get("candidate"), "candidate")
    contact = require_mapping(context.get("contact"), "contact")
    links = require_mapping(context.get("links"), "links")
    parts: list[ContactPart] = []
    append_optional_text(
        parts, optional_string(candidate.get("location"), "candidate.location")
    )
    append_optional_text(parts, optional_string(contact.get("phone"), "contact.phone"))
    email = optional_string(contact.get("email"), "contact.email")
    if email:
        parts.append(("link", email, f"mailto:{email}"))
    append_profile_links(parts, links, context.get("language"))
    return parts


def write_contact_parts(
    paragraph: ET.Element,
    parts: list[ContactPart],
    regular_run: ET.Element,
    link_run: ET.Element,
    relationships: RelationshipWriter,
) -> None:
    for index, (kind, label, target) in enumerate(parts):
        if index:
            append_text(paragraph, regular_run, " • ")
        if kind == "link" and target:
            append_hyperlink(paragraph, relationships, link_run, label, target)
            continue
        append_text(paragraph, regular_run, label)


def build_contact_paragraph(
    prototype: ET.Element,
    context: dict[str, object],
    relationships: RelationshipWriter,
) -> ET.Element:
    """Rebuild the contact line from candidate, contact, and link fields.

    Example:
        build_contact_paragraph(prototype, context, relationships)
    """
    paragraph = deepcopy(prototype)
    regular_run = first_text_run(paragraph)
    link_run = hyperlink_run(paragraph)
    clear_paragraph(paragraph)
    write_contact_parts(
        paragraph, contact_parts(context), regular_run, link_run, relationships
    )
    return paragraph



def skill_values(group: dict[str, object], index: int) -> list[str]:
    values = require_list(group.get("items"), f"skills[{index}].items")
    return [
        require_string(value, f"skills[{index}].items[{value_index}]")
        for value_index, value in enumerate(values)
    ]


def append_skill_group(
    items: ParagraphList,
    prototypes: Prototypes,
    raw_group: object,
    index: int,
    language: str,
) -> None:
    group = require_mapping(raw_group, f"skills[{index}]")
    values = skill_values(group, index)
    if not values:
        return
    identifier = require_string(group.get("id"), f"skills[{index}].id")
    paragraph = make_skill_paragraph(
        prototypes["skill"], skill_category_label(language, identifier), values
    )
    apply_portuguese_body_font(paragraph, language)
    items.append(paragraph)


def append_skills(
    items: ParagraphList,
    prototypes: Prototypes,
    context: dict[str, object],
    labels: dict[str, object],
    language: str,
) -> None:
    append_heading(items, prototypes["skills_heading"], labels["skills"])
    for index, raw_group in enumerate(require_list(context.get("skills"), "skills")):
        append_skill_group(items, prototypes, raw_group, index, language)
    items.append(deepcopy(prototypes["skills_spacer"]))


def append_name_and_title(
    items: ParagraphList, prototypes: Prototypes, context: dict[str, object]
) -> None:
    candidate = require_mapping(context.get("candidate"), "candidate")
    items.append(
        set_single_run_text(
            deepcopy(prototypes["name"]),
            require_string(candidate.get("name"), "candidate.name"),
        )
    )
    items.append(
        set_single_run_text(
            deepcopy(prototypes["title"]),
            require_string(context.get("title"), "title"),
        )
    )


def append_summary(
    items: ParagraphList, prototypes: Prototypes, context: dict[str, object], language: str
) -> None:
    summary = set_single_run_text(
        deepcopy(prototypes["summary"]),
        require_string(context.get("summary"), "summary"),
    )
    apply_portuguese_body_font(summary, language)
    items.append(summary)
    items.append(deepcopy(prototypes["top_spacer"]))


def append_identity(
    items: ParagraphList,
    prototypes: Prototypes,
    context: dict[str, object],
    relationships: RelationshipWriter,
    language: str,
) -> None:
    append_name_and_title(items, prototypes, context)
    items.append(build_contact_paragraph(prototypes["contact"], context, relationships))
    append_summary(items, prototypes, context, language)


def replace_body(
    body: ET.Element, items: ParagraphList, section_properties: ET.Element
) -> None:
    for child in list(body):
        body.remove(child)
    for item in items:
        body.append(item)
    body.append(deepcopy(section_properties))


def render_body(
    document: ET.Element,
    relationships: RelationshipWriter,
    context: dict[str, object],
    language: str,
) -> None:
    """Replace the template body with paragraphs built from the resume context.

    Example:
        render_body(document, relationships, context, "en")
    """
    body = document_body(document)
    prototypes = prototype_paragraphs(body)
    items = assembled_paragraphs(prototypes, relationships, context, language)
    replace_body(body, items, require_section_properties(body))


def assembled_paragraphs(
    prototypes: Prototypes,
    relationships: RelationshipWriter,
    context: dict[str, object],
    language: str,
) -> ParagraphList:
    labels = language_labels(language)
    hyperlink_prototype = deepcopy(hyperlink_run(prototypes["contact"]))
    items: ParagraphList = []
    append_identity(items, prototypes, context, relationships, language)
    append_skills(items, prototypes, context, labels, language)
    append_experiences(items, prototypes, context, labels, language)
    append_education(items, prototypes, context, labels, language)
    append_projects(
        items, prototypes, context, labels, relationships, hyperlink_prototype, language
    )
    append_certifications(items, prototypes, context, labels)
    return items
