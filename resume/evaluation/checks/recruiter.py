"""Observe recruiter-facing content without assigning qualitative scores."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal, cast

from resume.evaluation.checks import ReportObservation
from resume.evaluation.checks.extraction import Extraction
from resume.evaluation.scoring import Assessment, ScoreStatus
from resume.scripts.job.phrases import fold


_WORDS = re.compile(r"[^\W_]+(?:[’'\-][^\W_]+)*(?:[+#]+)?")
_DATE = re.compile(r"([0-9]{4})(?:-(0[1-9]|1[0-2]))?")
_AMOUNT = r"[0-9]+(?:(?:[.,][0-9]+)|(?:[ \u00a0\u202f][0-9]{3}))*"
_UNIT_PATTERNS = {
    "percentage": re.compile(rf"\b{_AMOUNT}\s*(?:%|(?:percent|por cento)\b)"),
    "currency": re.compile(rf"(?<!\w)(?:us\$|r\$|\$|€|£)\s*{_AMOUNT}\b"),
    "time": re.compile(
        rf"\b{_AMOUNT}\s*(?:ms|seconds?|segundos?|minutes?|minutos?|hours?|horas?|"
        r"days?|dias?|weeks?|semanas?|months?|mes(?:es)?|years?|anos?)\b"
    ),
    "count": re.compile(
        rf"\b{_AMOUNT}\s+(?:users?|usuari[oa]s?|customers?|clientes?|"
        r"records?|registros?|requests?|requisicoes?|transactions?|transacoes?|"
        r"projects?|projetos?|tests?|testes?)\b"
    ),
}
_RECRUITER_CRITERIA = ("opening_clarity", "scanability")
ChronologyKind = Literal[
    "unrecognized_date", "end_before_start", "current_with_end", "out_of_order"
]
ObservationValue = str | bool | int | None


@dataclass(frozen=True)
class TextLength:
    """Observed word and character counts, without the source text."""

    words: int
    characters: int


@dataclass(frozen=True)
class BulletLength:
    """Observed length with a pointer to the source content."""

    location: str
    length: TextLength


@dataclass(frozen=True)
class EntryBullets:
    """Lengths of the bullets expected from one structured resume entry."""

    location: str
    bullets: tuple[BulletLength, ...]


@dataclass(frozen=True)
class SectionContent:
    """Context section size in selected entries and words of observed content."""

    location: str
    entries: int
    words: int


@dataclass(frozen=True)
class Repetition:
    """Locations of repeated passages and the type of text match."""

    kind: Literal["exact", "normalized"]
    locations: tuple[str, ...]


@dataclass(frozen=True)
class ChronologyNote:
    """An observable date issue in the structured experience sequence."""

    kind: ChronologyKind
    location: str
    related_location: str | None = None


@dataclass(frozen=True)
class QuantitySignal:
    """Location and kinds of numeric expressions in achievement prose."""

    location: str
    kinds: tuple[str, ...]


@dataclass(frozen=True)
class RecruiterContent:
    """Context-based communication observations, separate from artifact extraction."""

    headline_present: bool
    summary_present: bool
    summary_length: TextLength
    sections: tuple[SectionContent, ...]
    bullets: tuple[EntryBullets, ...]
    chronology: tuple[ChronologyNote, ...]
    missing_fields: tuple[str, ...]
    repetitions: tuple[Repetition, ...]
    quantity_signals: tuple[QuantitySignal, ...]


@dataclass(frozen=True)
class RecruiterDocument:
    """Optional extracted-text observations with no inferred visual layout."""

    kind: Literal["pdf", "docx"]
    status: ScoreStatus
    length: TextLength | None
    repeated_lines: tuple[Repetition, ...] | None


@dataclass(frozen=True)
class RecruiterChecks:
    """Deterministic observations for a recruiter review of one variant."""

    variant_id: str
    context_status: ScoreStatus
    content: RecruiterContent | None
    document: RecruiterDocument | None
    limitations: tuple[str, ...]

    def rubric_assessments(self) -> dict[str, Assessment]:
        """Expose pending qualitative criteria such as 'opening_clarity'."""
        return {criterion: Assessment("not_measured") for criterion in _RECRUITER_CRITERIA}

    def report_observations(self) -> list[ReportObservation]:
        """Flatten recruiter counts and statuses into evaluation-report observations."""
        values: dict[str, ObservationValue] = {
            "recruiter.context_status": self.context_status
        }
        values.update(_opening_observations(self.content))
        values.update(_scanability_observations(self.content))
        if self.document is not None:
            values.update(_document_observations(self.document))
        return [
            {"variant_id": self.variant_id, "criterion": key, "value": value}
            for key, value in values.items()
        ]


@dataclass(frozen=True)
class _Passage:
    location: str
    text: str = field(repr=False)


def _opening_observations(content: RecruiterContent | None) -> dict[str, ObservationValue]:
    headline = None if content is None else content.headline_present
    summary = None if content is None else content.summary_present
    length = None if content is None else content.summary_length
    return {
        "opening_clarity.headline_present": headline,
        "opening_clarity.summary_present": summary,
        "opening_clarity.summary_words": None if length is None else length.words,
        "opening_clarity.summary_characters": None if length is None else length.characters,
    }


def _scanability_observations(content: RecruiterContent | None) -> dict[str, ObservationValue]:
    observations: dict[str, ObservationValue] = {
        "scanability.chronology_notes": None if content is None else len(content.chronology),
        "scanability.missing_fields": None if content is None else len(content.missing_fields),
        "scanability.repetitions": None if content is None else len(content.repetitions),
        "scanability.quantified_passages": (
            None if content is None else len(content.quantity_signals)
        ),
    }
    if content is None:
        return observations
    for section in content.sections:
        observations[f"scanability.entries:{section.location}"] = section.entries
        observations[f"scanability.words:{section.location}"] = section.words
    for entry in content.bullets:
        observations[f"scanability.bullets:{entry.location}"] = len(entry.bullets)
        for bullet in entry.bullets:
            observations.update({
                f"scanability.bullet_words:{bullet.location}": bullet.length.words,
                f"scanability.bullet_characters:{bullet.location}": bullet.length.characters,
            })
    return observations


def _document_observations(document: RecruiterDocument) -> dict[str, ObservationValue]:
    return {
        "scanability.document_kind": document.kind,
        "scanability.document_status": document.status,
        "scanability.document_words": None if document.length is None else document.length.words,
        "scanability.document_repeated_lines": (
            None if document.repeated_lines is None else len(document.repeated_lines)
        ),
    }


def _text(record: dict[str, object], key: str) -> str:
    value = record.get(key)
    return value.strip() if isinstance(value, str) else ""


def _length(text: str) -> TextLength:
    return TextLength(len(_WORDS.findall(text)), len(text))


def _records(context: dict[str, object], section: str) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], context[section])


def _highlights(entry: dict[str, object], location: str) -> tuple[_Passage, ...]:
    return tuple(
        _Passage(f"{location}/highlights/{index}", trimmed)
        for index, text in enumerate(cast(list[str], entry["highlights"]))
        if (trimmed := text.strip())
    )


def _quantities(passages: Iterable[_Passage]) -> tuple[QuantitySignal, ...]:
    signals: list[QuantitySignal] = []
    for passage in passages:
        kinds = quantity_kinds(passage.text)
        if kinds:
            signals.append(QuantitySignal(passage.location, kinds))
    return tuple(signals)


def quantity_kinds(text: str) -> tuple[str, ...]:
    """Identify numeric cues, for example a percentage in 'Reduced counts by 20%'."""
    normalized = fold(text)
    return tuple(kind for kind, regex in _UNIT_PATTERNS.items() if regex.search(normalized))


def _repetitions(passages: Iterable[_Passage]) -> tuple[Repetition, ...]:
    groups: dict[str, list[_Passage]] = {}
    for passage in passages:
        key = " ".join(_WORDS.findall(fold(passage.text)))
        if key:
            groups.setdefault(key, []).append(passage)
    return tuple(
        Repetition(
            "exact" if len({item.text for item in group}) == 1 else "normalized",
            tuple(item.location for item in group),
        )
        for group in groups.values()
        if len(group) > 1
    )


def _date_bounds(value: str) -> tuple[int, int] | None:
    match = _DATE.fullmatch(value)
    if match is None or match[1] == "0000":
        return None
    base = int(match[1]) * 12
    if match[2] is None:
        return base, base + 11
    month = base + int(match[2]) - 1
    return month, month


def _period_notes(
    entry: dict[str, object], location: str,
    start: tuple[int, int] | None, end: tuple[int, int] | None,
) -> list[ChronologyNote]:
    notes = [
        ChronologyNote("unrecognized_date", f"{location}/{key}")
        for key, bounds in (("start_date", start), ("end_date", end))
        if _text(entry, key) and bounds is None
    ]
    if start is not None and end is not None and end[1] < start[0]:
        notes.append(
            ChronologyNote("end_before_start", f"{location}/end_date", f"{location}/start_date")
        )
    if entry["current"] and _text(entry, "end_date"):
        notes.append(
            ChronologyNote("current_with_end", f"{location}/end_date", f"{location}/current")
        )
    return notes


def _chronology(experiences: list[dict[str, object]]) -> tuple[ChronologyNote, ...]:
    notes: list[ChronologyNote] = []
    earliest: tuple[int, str] | None = None
    for index, entry in enumerate(experiences):
        location = f"/experiences/{index}"
        start = _date_bounds(_text(entry, "start_date"))
        end = _date_bounds(_text(entry, "end_date"))
        notes.extend(_period_notes(entry, location, start, end))
        if start is None:
            continue
        start_location = f"{location}/start_date"
        if earliest is not None and start[0] > earliest[0]:
            notes.append(ChronologyNote("out_of_order", start_location, earliest[1]))
        if earliest is None or start[1] < earliest[0]:
            earliest = (start[1], start_location)
    return tuple(notes)


def _missing_fields(context: dict[str, object]) -> tuple[str, ...]:
    missing = [f"/{key}" for key in ("title", "summary") if not _text(context, key)]
    for index, entry in enumerate(_records(context, "experiences")):
        fields = ("role", "company", "start_date") if entry["current"] else (
            "role", "company", "start_date", "end_date"
        )
        missing.extend(f"/experiences/{index}/{key}" for key in fields if not _text(entry, key))
    for index, entry in enumerate(_records(context, "projects")):
        missing.extend(
            f"/projects/{index}/{key}" for key in ("name", "description") if not _text(entry, key)
        )
    return tuple(missing)


def _project_bullets(
    location: str, descriptions: tuple[_Passage, ...], highlights: tuple[_Passage, ...]
) -> tuple[_Passage, ...]:
    # The DOCX renderer combines project highlights into one bullet.
    if not highlights:
        return descriptions
    grouped_highlights = " ".join(item.text for item in highlights)
    return (*descriptions, _Passage(f"{location}/highlights", grouped_highlights))


def _entry_content(
    section: str, index: int, record: dict[str, object]
) -> tuple[EntryBullets, tuple[_Passage, ...]]:
    location = f"/{section}/{index}"
    highlights = _highlights(record, location)
    description = _text(record, "description") if section == "projects" else ""
    descriptions = (
        (_Passage(f"{location}/description", description),) if description else ()
    )
    lines = (
        _project_bullets(location, descriptions, highlights)
        if section == "projects" else highlights
    )
    bullets = tuple(BulletLength(item.location, _length(item.text)) for item in lines)
    return EntryBullets(location, bullets), (*descriptions, *highlights)


def _bullet_content(
    context: dict[str, object],
) -> tuple[tuple[EntryBullets, ...], tuple[_Passage, ...]]:
    entries = [
        _entry_content(section, index, record)
        for section in ("experiences", "projects")
        for index, record in enumerate(_records(context, section))
    ]
    return (
        tuple(entry for entry, _ in entries),
        tuple(passage for _, prose in entries for passage in prose),
    )


def _section_content(
    context: dict[str, object], passages: tuple[_Passage, ...],
) -> tuple[SectionContent, ...]:
    opening = {key: _text(context, key) for key in ("title", "summary")}
    sections = [
        SectionContent(f"/{key}", int(bool(text)), _length(text).words)
        for key, text in opening.items()
    ]
    fields = {
        "experiences": ("role", "company"),
        "education": ("degree", "institution"),
        "projects": ("name",),
        "certifications": ("name", "issuer"),
    }
    skills = [
        skill for group in _records(context, "skills")
        for skill in cast(list[str], group["items"]) if skill.strip()
    ]
    sections.append(
        SectionContent("/skills", len(skills), sum(_length(skill).words for skill in skills))
    )
    for key, names in fields.items():
        entries = _records(context, key)
        header_words = sum(
            _length(_text(entry, name)).words for entry in entries for name in names
        )
        prose_words = sum(
            _length(item.text).words for item in passages if item.location.startswith(f"/{key}/")
        )
        sections.append(SectionContent(f"/{key}", len(entries), header_words + prose_words))
    return tuple(sections)


def _inspect_context(context: dict[str, object]) -> RecruiterContent:
    bullets, passages = _bullet_content(context)
    title, summary = _text(context, "title"), _text(context, "summary")
    prose = (_Passage("/summary", summary), *passages)
    return RecruiterContent(
        headline_present=bool(title),
        summary_present=bool(summary),
        summary_length=_length(summary),
        sections=_section_content(context, passages),
        bullets=bullets,
        chronology=_chronology(_records(context, "experiences")),
        missing_fields=_missing_fields(context),
        repetitions=_repetitions((_Passage("/title", title), *prose)),
        quantity_signals=_quantities(prose),
    )


def _inspect_document(document: Extraction) -> RecruiterDocument:
    if document.kind not in ("pdf", "docx"):
        raise ValueError(f"Recruiter document is {document.kind!r}; expected 'pdf' or 'docx'")
    if document.status != "measured":
        return RecruiterDocument(document.kind, document.status, None, None)
    if document.text is None:
        return RecruiterDocument(document.kind, "not_measured", None, None)
    lines = (
        _Passage(f"{document.kind}:line:{index}", line.strip())
        for index, line in enumerate(document.text.splitlines(), 1)
    )
    return RecruiterDocument(
        document.kind, document.status, _length(document.text), _repetitions(lines)
    )


def evaluate_recruiter(
    variant_id: str, context: Extraction, *, document: Extraction | None = None,
) -> RecruiterChecks:
    """Inspect one variant in any mode, for example evaluate_recruiter('baseline', context)."""
    if context.kind != "context":
        raise ValueError(f"Recruiter context is {context.kind!r}; expected 'context'")
    context_status = context.status
    if context.context is None and context_status == "measured":
        context_status = "not_measured"
    content = (
        _inspect_context(context.context)
        if context.context is not None and context_status == "measured"
        else None
    )
    extracted = _inspect_document(document) if document is not None else None
    limitations = context.limitations
    if content is None:
        limitations += ("Validated resume context unavailable. Structured observations are unmeasured.",)
    if document is not None:
        limitations += tuple(f"{document.kind}: {note}" for note in document.limitations)
    return RecruiterChecks(variant_id, context_status, content, extracted, limitations)
