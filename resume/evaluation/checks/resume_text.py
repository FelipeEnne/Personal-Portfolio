"""Project the renderable context and check extracted text against it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from resume.scripts.docx.history import education_header_text, experience_header_text
from resume.scripts.docx.labels import LANGUAGE_LABELS, skill_category_label
from resume.scripts.docx.project_blocks import certification_header
from resume.scripts.docx.sections import profile_link_label
from resume.scripts.job.phrases import fold, phrase_position


_HEADING_ALIASES = {
    "summary": ("Professional Summary", "Summary", "Resumo Profissional", "Resumo"),
    "skills": ("Skills", "Habilidades", "Competências Técnicas"),
    "experiences": ("Professional Experience", "Work Experience", "Experiência Profissional"),
    "education": ("Academic Background", "Formação", "Educação"),
    "projects": ("Projects", "Selected Projects", "Projetos Selecionados"),
    "certifications": ("Certificates", "Certificados"),
}
_DASHES = str.maketrans({"–": "-", "—": "-", "−": "-", "\u00ad": None})


@dataclass(frozen=True)
class ResumeProjection:
    """Expected main-body text from a validated context."""

    identity: dict[str, str]
    structured: dict[str, str]
    sections: dict[str, tuple[str, ...]]

    def text(self) -> str:
        """Return expected visible text, such as the summary and skill items."""
        sections = (line for lines in self.sections.values() for line in lines)
        return "\n".join((*self.identity.values(), *sections))

    def expected_sections(self) -> tuple[str, ...]:
        """List configured sections that contain renderable text."""
        return tuple(
            key for key, lines in self.sections.items() if any(line.strip() for line in lines)
        )


@dataclass(frozen=True)
class DocumentComparison:
    """Observation identifiers only, without expected or extracted contact values."""

    headings: tuple[str, ...]
    expected_sections: tuple[str, ...]
    surviving_sections: tuple[str, ...]
    expected_identity: tuple[str, ...]
    missing_identity: tuple[str, ...]
    expected_fields: tuple[str, ...]
    missing_fields: tuple[str, ...]


def _records(context: dict[str, object], section: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], context[section])


def _strings(record: dict[str, object], key: str) -> list[str]:
    return cast(list[str], record[key])


def _skill_lines(context: dict[str, object], language: str) -> tuple[str, ...]:
    groups = _records(context, "skills")
    return tuple(
        f"{skill_category_label(language, str(group['id']))}: {', '.join(_strings(group, 'items'))}"
        for group in groups if group["items"]
    )


def _contact_fields(context: dict[str, object]) -> dict[str, str]:
    # Link labels are rendered. Profile URL targets are not visible text.
    candidate = cast(dict[str, object], context["candidate"])
    contact = cast(dict[str, object], context["contact"])
    links = cast(dict[str, object], context["links"])
    fields = {
        "/candidate/location": candidate["location"],
        "/contact/phone": contact["phone"],
        "/contact/email": contact["email"],
    }
    visible = {path: value for path, value in fields.items() if isinstance(value, str) and value.strip()}
    visible.update({
        f"/links/{key}": profile_link_label(context["language"], key)
        for key in ("github", "linkedin", "medium", "portfolio")
        if links[key]
    })
    return visible


def _experience_text(
    records: list[dict[str, object]], language: str,
) -> tuple[tuple[str, ...], dict[str, str]]:
    headers = {
        f"/experiences/{index}": experience_header_text(record, language, f"experiences[{index}]")
        for index, record in enumerate(records)
    }
    lines = tuple(
        line for header, record in zip(headers.values(), records)
        for line in (header, *_strings(record, "highlights"))
    )
    return lines, headers


def _sections(context: dict[str, object], language: str, experience: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    return {
        "skills": _skill_lines(context, language),
        "experiences": experience,
        "education": tuple(
            education_header_text(record, language, f"education[{index}]")
            for index, record in enumerate(_records(context, "education"))
        ),
        "projects": tuple(
            line for record in _records(context, "projects")
            for line in (str(record["name"]), str(record["description"]), *_strings(record, "highlights"))
        ),
        "certifications": tuple(
            certification_header(record, f"certifications[{index}]")
            for index, record in enumerate(_records(context, "certifications"))
        ),
    }


def project_context(context: dict[str, object]) -> ResumeProjection:
    """Project rendered fields from the validated context returned by extract_input()."""
    language = str(context["language"])
    candidate = cast(dict[str, object], context["candidate"])
    identity = {
        "/candidate/name": str(candidate["name"]),
        "/title": str(context["title"]),
        "/summary": str(context["summary"]),
    }
    experience, periods = _experience_text(_records(context, "experiences"), language)
    return ResumeProjection(
        identity, {**_contact_fields(context), **periods}, _sections(context, language, experience)
    )


def _normalized_line(line: str) -> str:
    return " ".join(fold(line).strip().rstrip(":").split())


def _heading_names() -> dict[str, str]:
    names = {fold(alias): key for key, aliases in _HEADING_ALIASES.items() for alias in aliases}
    names.update(
        {fold(str(labels[key])): key for labels in LANGUAGE_LABELS.values() for key in _HEADING_ALIASES if key in labels}
    )
    return names


def _section_bodies(text: str) -> tuple[tuple[str, ...], dict[str, str]]:
    names = _heading_names()
    bodies: dict[str, list[str]] = {}
    order: list[str] = []
    current = ""
    for line in text.splitlines():
        heading = names.get(_normalized_line(line))
        if heading is not None:
            current = heading
            order.append(heading)
        else:
            bodies.setdefault(current, []).append(line)
    return tuple(order), {key: "\n".join(lines) for key, lines in bodies.items()}


def _contains(text: str, sample: str) -> bool:
    return bool(sample.strip()) and phrase_position(text.translate(_DASHES), sample.translate(_DASHES)) is not None


def compare_document(text: str, projection: ResumeProjection) -> DocumentComparison:
    """Compare extracted text with the expected projection, without recording contact values."""
    headings, bodies = _section_bodies(text)
    expected = projection.expected_sections()
    surviving = tuple(
        key for key in expected if key in headings
        and any(_contains(bodies.get(key, ""), sample) for sample in projection.sections[key])
    )
    return DocumentComparison(
        headings, expected, surviving, tuple(projection.identity),
        tuple(key for key, sample in projection.identity.items() if not _contains(text, sample)),
        tuple(projection.structured),
        tuple(key for key, sample in projection.structured.items() if not _contains(text, sample)),
    )


def recognized_headings(text: str) -> tuple[str, ...]:
    """Return heading IDs in text order, for example recognized_headings('Formação Acadêmica')."""
    return _section_bodies(text)[0]
