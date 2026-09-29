"""Experience and education paragraphs for a generated resume."""

from __future__ import annotations

from copy import deepcopy
from xml.etree import ElementTree as ET

from resume.scripts.docx.labels import format_period
from resume.scripts.docx.markup import (
    append_heading,
    append_optional_bullet,
    apply_portuguese_body_font,
    make_bullet,
    optional_string,
    require_list,
    require_mapping,
    require_string,
    set_paragraph_flag,
    set_single_run_text,
)


ParagraphList = list[ET.Element]
Prototypes = dict[str, ET.Element]


def experience_header_text(record: dict[str, object], language: str, path: str) -> str:
    header = " - ".join(
        (
            require_string(record.get("role"), f"{path}.role"),
            require_string(record.get("company"), f"{path}.company"),
            format_period(record, language, path),
        )
    )
    return header.upper()


def append_experience_header(
    items: ParagraphList, prototype: ET.Element, header: str
) -> None:
    paragraph = set_single_run_text(deepcopy(prototype), header)
    set_paragraph_flag(paragraph, "keepNext")
    set_paragraph_flag(paragraph, "keepLines")
    items.append(paragraph)


def append_highlight_bullet(
    items: ParagraphList,
    prototype: ET.Element,
    highlight: object,
    path: str,
    highlight_index: int,
    keep_with_next: bool,
    language: str,
) -> None:
    bullet = make_bullet(
        prototype,
        require_string(highlight, f"{path}.highlights[{highlight_index}]"),
    )
    set_paragraph_flag(bullet, "keepLines")
    set_paragraph_flag(bullet, "keepNext", keep_with_next)
    apply_portuguese_body_font(bullet, language)
    items.append(bullet)


def append_experience_highlights(
    items: ParagraphList,
    prototype: ET.Element,
    record: dict[str, object],
    path: str,
    language: str,
) -> None:
    highlights = require_list(record.get("highlights"), f"{path}.highlights")
    for highlight_index, highlight in enumerate(highlights):
        append_highlight_bullet(
            items,
            prototype,
            highlight,
            path,
            highlight_index,
            highlight_index < len(highlights) - 1,
            language,
        )


def append_experience(
    items: ParagraphList,
    prototypes: Prototypes,
    raw_record: object,
    index: int,
    experience_count: int,
    language: str,
) -> None:
    path = f"experiences[{index}]"
    record = require_mapping(raw_record, path)
    append_experience_header(
        items,
        prototypes["experience_header"],
        experience_header_text(record, language, path),
    )
    append_experience_highlights(
        items, prototypes["experience_bullet"], record, path, language
    )
    if index < experience_count - 1:
        items.append(deepcopy(prototypes["experience_spacer"]))


def append_experiences(
    items: ParagraphList,
    prototypes: Prototypes,
    context: dict[str, object],
    labels: dict[str, object],
    language: str,
) -> None:
    append_heading(items, prototypes["experiences_heading"], labels["experiences"])
    experiences = require_list(context.get("experiences"), "experiences")
    for index, raw_record in enumerate(experiences):
        append_experience(
            items, prototypes, raw_record, index, len(experiences), language
        )


def education_institution(record: dict[str, object], path: str) -> str:
    short_name = optional_string(
        record.get("institution_short"), f"{path}.institution_short"
    )
    if short_name:
        return short_name
    return require_string(record.get("institution"), f"{path}.institution")


def education_header_text(record: dict[str, object], language: str, path: str) -> str:
    header = " - ".join(
        (
            require_string(record.get("degree"), f"{path}.degree"),
            education_institution(record, path),
            format_period(record, language, path),
        )
    )
    return header.upper()


def append_education_record(
    items: ParagraphList,
    prototypes: Prototypes,
    raw_record: object,
    index: int,
    education_count: int,
    language: str,
) -> None:
    path = f"education[{index}]"
    record = require_mapping(raw_record, path)
    items.append(
        set_single_run_text(
            deepcopy(prototypes["education_header"]),
            education_header_text(record, language, path),
        )
    )
    append_optional_bullet(
        items,
        prototypes["education_bullet"],
        optional_string(record.get("description"), f"{path}.description"),
        language,
    )
    if index < education_count - 1:
        items.append(deepcopy(prototypes["education_spacer"]))


def append_education(
    items: ParagraphList,
    prototypes: Prototypes,
    context: dict[str, object],
    labels: dict[str, object],
    language: str,
) -> None:
    items.append(deepcopy(prototypes["skills_spacer"]))
    append_heading(items, prototypes["education_heading"], labels["education"])
    education = require_list(context.get("education"), "education")
    for index, raw_record in enumerate(education):
        append_education_record(
            items, prototypes, raw_record, index, len(education), language
        )
