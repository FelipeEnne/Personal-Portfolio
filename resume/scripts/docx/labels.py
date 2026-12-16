"""Language labels and canonical date formatting for resume DOCX output."""

from __future__ import annotations

import re

from resume.scripts.docx.markup import RenderError, optional_string, require_string


# Paragraph indexes taken from the canonical DOCX templates.
TEMPLATE_PARAGRAPH_INDEX = {
    "name": 0,
    "title": 1,
    "contact": 2,
    "summary": 3,
    "top_spacer": 4,
    "skills_heading": 5,
    "skill": 6,
    "skills_spacer": 15,
    "experiences_heading": 16,
    "experience_header": 17,
    "experience_bullet": 18,
    "experience_spacer": 21,
    "education_heading": 43,
    "education_header": 44,
    "education_bullet": 45,
    "education_spacer": 46,
    "projects_heading": 50,
    "project_header": 51,
    "project_bullet": 52,
}
MIN_TEMPLATE_PARAGRAPHS = max(TEMPLATE_PARAGRAPH_INDEX.values()) + 1


LANGUAGE_LABELS = {
    "en": {
        "skills": "Technical Skills",
        "experiences": "Experience",
        "education": "Education",
        "projects": "Project Work",
        "certifications": "Certifications",
        "present": "Present",
        "links": "Links",
        "link_joiner": " and ",
        "skill_categories": {
            "languages": "Languages",
            "backend": "Backend",
            "frontend": "Frontend",
            "databases": "Databases",
            "cloud": "Cloud Platforms",
            "data_engineering": "Data Engineering",
            "data_visualization": "Data Visualization",
            "testing": "Testing",
            "devops": "DevOps/Tools",
            "code_quality": "Code Quality",
            "integrations": "Integrations",
            "artificial_intelligence": "Artificial Intelligence",
            "concepts": "Concepts",
        },
    },
    "pt": {
        "skills": "Habilidades Técnicas",
        "experiences": "Histórico Profissional",
        "education": "Formação Acadêmica",
        "projects": "Projetos",
        "certifications": "Certificações",
        "present": "Atual",
        "links": "Links",
        "link_joiner": " e ",
        "skill_categories": {
            "languages": "Linguagens",
            "backend": "Backend",
            "frontend": "Frontend",
            "databases": "Bancos de Dados",
            "cloud": "Plataformas de Nuvem",
            "data_engineering": "Engenharia de Dados",
            "data_visualization": "Visualização de Dados",
            "testing": "Testes",
            "devops": "DevOps/Ferramentas",
            "code_quality": "Qualidade de Código",
            "integrations": "Integrações",
            "artificial_intelligence": "Inteligência Artificial",
            "concepts": "Conceitos",
        },
    },
}

MONTHS = {
    "en": (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ),
    "pt": (
        "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
        "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
    ),
}


def language_labels(language: str) -> dict[str, object]:
    """Return the section labels for a supported resume language.

    Example:
        language_labels("pt")["skills"]
    """
    if language not in LANGUAGE_LABELS:
        raise RenderError(
            f"language is {language!r}; expected one of {sorted(LANGUAGE_LABELS)}"
        )
    return LANGUAGE_LABELS[language]


def format_date(value: str, language: str) -> str:
    """Render a canonical YYYY or YYYY-MM date in the resume language.

    Example:
        format_date("2020-03", "en")
    """
    match = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", value)
    if not match:
        return value
    year, month = match.groups()
    if month is None:
        return year
    month_number = int(month)
    if not 1 <= month_number <= 12:
        raise RenderError(
            f"date is {value!r}; expected YYYY or YYYY-MM with month 01-12"
        )
    return f"{MONTHS[language][month_number - 1]} {year}"


def period_end(record: dict[str, object], language: str, path: str) -> str | None:
    end_value = optional_string(record.get("end_date"), f"{path}.end_date")
    current = record.get("current", False)
    if not isinstance(current, bool):
        raise RenderError(
            f"{path}.current is {current!r}; expected a boolean"
        )
    if current:
        present = language_labels(language)["present"]
        if not isinstance(present, str):
            raise RenderError("present label must be a string")
        return present
    if end_value:
        return format_date(end_value, language)
    return None


def format_period(record: dict[str, object], language: str, path: str) -> str:
    """Join a canonical start and end into the resume period line.

    Example:
        format_period({"start_date": "2020-01", "current": True}, "en", "experiences[0]")
    """
    start = format_date(
        require_string(record.get("start_date"), f"{path}.start_date"), language
    )
    end = period_end(record, language, path)
    return f"{start} - {end}" if end else start


def title_case_identifier(identifier: str) -> str:
    return identifier.replace("_", " ").title()


def skill_category_label(language: str, identifier: str) -> str:
    categories = language_labels(language)["skill_categories"]
    if not isinstance(categories, dict):
        raise RenderError("skill_categories must be an object")
    label = categories.get(identifier, title_case_identifier(identifier))
    if not isinstance(label, str):
        raise RenderError(
            f"skill category {identifier!r} is {label!r}; expected a string"
        )
    return label
