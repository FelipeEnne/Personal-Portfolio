"""Project and certification paragraphs for a generated resume."""

from __future__ import annotations

from copy import deepcopy
from xml.etree import ElementTree as ET

from resume.scripts.docx.markup import (
    BULLET_HANGING_TWIPS,
    RelationshipWriter,
    RenderError,
    append_heading,
    append_hyperlink,
    append_optional_bullet,
    append_text,
    apply_portuguese_body_font,
    clear_paragraph,
    first_text_run,
    has_numbering,
    optional_string,
    require_list,
    require_mapping,
    require_string,
    set_paragraph_indent,
    set_single_run_text,
)


ParagraphList = list[ET.Element]
Prototypes = dict[str, ET.Element]


def project_links(project: dict[str, object], path: str) -> list[tuple[str, str]]:
    links = require_mapping(project.get("links"), f"{path}.links")
    result = []
    for key, label in (("github", "GitHub"), ("demo", "Demo")):
        target = optional_string(links.get(key), f"{path}.links.{key}")
        if target:
            result.append((label, target))
    return result


def link_prefix(paragraph: ET.Element) -> str:
    if has_numbering(paragraph):
        return ""
    set_paragraph_indent(
        paragraph, left=BULLET_HANGING_TWIPS, hanging=BULLET_HANGING_TWIPS
    )
    return "· "


def link_labels(labels: dict[str, object]) -> tuple[str, str]:
    links_label = labels["links"]
    joiner = labels["link_joiner"]
    if isinstance(links_label, str) and isinstance(joiner, str):
        return links_label, joiner
    raise RenderError(
        f"link labels are {(links_label, joiner)!r}; expected two strings"
    )


def write_project_links(
    paragraph: ET.Element,
    links: list[tuple[str, str]],
    labels: dict[str, object],
    relationships: RelationshipWriter,
    hyperlink_prototype: ET.Element,
    regular_run: ET.Element,
) -> None:
    links_label, joiner = link_labels(labels)
    append_text(paragraph, regular_run, f"{link_prefix(paragraph)}{links_label}: ")
    for index, (label, target) in enumerate(links):
        if index:
            append_text(paragraph, regular_run, joiner)
        append_hyperlink(
            paragraph, relationships, hyperlink_prototype, label, target
        )
    append_text(paragraph, regular_run, ".")


def append_project_link_paragraph(
    body_items: ParagraphList,
    bullet_prototype: ET.Element,
    links: list[tuple[str, str]],
    labels: dict[str, object],
    relationships: RelationshipWriter,
    hyperlink_prototype: ET.Element,
) -> None:
    if not links:
        return
    paragraph = deepcopy(bullet_prototype)
    regular_run = first_text_run(paragraph)
    clear_paragraph(paragraph)
    write_project_links(
        paragraph, links, labels, relationships, hyperlink_prototype, regular_run
    )
    body_items.append(paragraph)


def highlight_lines(project: dict[str, object], path: str) -> list[str]:
    values = require_list(project.get("highlights"), f"{path}.highlights")
    lines = []
    for index, highlight in enumerate(values):
        text = require_string(highlight, f"{path}.highlights[{index}]").strip()
        if text:
            lines.append(text)
    return lines


def append_project_header(
    items: ParagraphList, prototype: ET.Element, project: dict[str, object], path: str
) -> None:
    items.append(
        set_single_run_text(
            deepcopy(prototype),
            require_string(project.get("name"), f"{path}.name").upper(),
        )
    )


def append_project_copy(
    items: ParagraphList,
    prototype: ET.Element,
    project: dict[str, object],
    path: str,
    language: str,
) -> None:
    append_optional_bullet(
        items,
        prototype,
        optional_string(project.get("description"), f"{path}.description"),
        language,
    )
    lines = highlight_lines(project, path)
    if lines:
        append_optional_bullet(items, prototype, " ".join(lines), language)


def append_project_links(
    items: ParagraphList,
    prototypes: Prototypes,
    project: dict[str, object],
    path: str,
    labels: dict[str, object],
    relationships: RelationshipWriter,
    hyperlink_prototype: ET.Element,
    language: str,
) -> None:
    links_start = len(items)
    append_project_link_paragraph(
        items,
        prototypes["project_bullet"],
        project_links(project, path),
        labels,
        relationships,
        hyperlink_prototype,
    )
    if len(items) > links_start:
        apply_portuguese_body_font(items[-1], language)


def append_project(
    items: ParagraphList,
    prototypes: Prototypes,
    raw_project: object,
    index: int,
    project_count: int,
    labels: dict[str, object],
    relationships: RelationshipWriter,
    hyperlink_prototype: ET.Element,
    language: str,
) -> None:
    path = f"projects[{index}]"
    project = require_mapping(raw_project, path)
    append_project_header(items, prototypes["project_header"], project, path)
    append_project_copy(items, prototypes["project_bullet"], project, path, language)
    append_project_links(
        items,
        prototypes,
        project,
        path,
        labels,
        relationships,
        hyperlink_prototype,
        language,
    )
    if index < project_count - 1:
        items.append(deepcopy(prototypes["education_spacer"]))


def append_projects(
    items: ParagraphList,
    prototypes: Prototypes,
    context: dict[str, object],
    labels: dict[str, object],
    relationships: RelationshipWriter,
    hyperlink_prototype: ET.Element,
    language: str,
) -> None:
    items.append(deepcopy(prototypes["skills_spacer"]))
    append_heading(items, prototypes["projects_heading"], labels["projects"])
    projects = require_list(context.get("projects"), "projects")
    for index, raw_project in enumerate(projects):
        append_project(
            items,
            prototypes,
            raw_project,
            index,
            len(projects),
            labels,
            relationships,
            hyperlink_prototype,
            language,
        )


def certification_header(certification: dict[str, object], path: str) -> str:
    name = require_string(certification.get("name"), f"{path}.name")
    issuer = require_string(certification.get("issuer"), f"{path}.issuer")
    return f"{name} - {issuer}".upper()


def append_certification(
    items: ParagraphList, prototype: ET.Element, raw_certification: object, index: int
) -> None:
    path = f"certifications[{index}]"
    certification = require_mapping(raw_certification, path)
    items.append(
        set_single_run_text(deepcopy(prototype), certification_header(certification, path))
    )


def append_certifications(
    items: ParagraphList,
    prototypes: Prototypes,
    context: dict[str, object],
    labels: dict[str, object],
) -> None:
    certifications = require_list(context.get("certifications"), "certifications")
    if not certifications:
        return
    items.append(deepcopy(prototypes["skills_spacer"]))
    append_heading(items, prototypes["projects_heading"], labels["certifications"])
    for index, raw_certification in enumerate(certifications):
        append_certification(
            items, prototypes["education_header"], raw_certification, index
        )
