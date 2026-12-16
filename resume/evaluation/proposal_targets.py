"""Resolve presentation targets and validate safe proposal content shapes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, cast

from resume.evaluation.evidence_resolver import ResolvedEvidence
from resume.scripts.context.build_context import CareerDataError, select_records
from resume.scripts.job.phrases import canonicalize_term, skill_evidence


FieldKind = Literal["prose", "bullet", "highlights", "skills", "groups", "records", "fact"]
_RECORD_FILES = {
    "experiences": "career/experience.yaml",
    "projects": "career/projects.yaml",
    "education": "career/education.yaml",
    "certifications": "career/certifications.yaml",
}
_FACT_FIELDS = {
    "experiences": {"id", "role", "company", "start_date", "end_date", "current", "employment_type"},
    "projects": {"id", "name", "type", "status"},
    "education": {"id", "institution", "degree", "start_date", "end_date", "field"},
    "certifications": {"id", "name", "issuer", "issue_date", "expiration_date", "resume_eligible"},
}
_ROOTS: dict[str, FieldKind] = {
    "title": "prose", "summary": "prose", "skills": "groups",
    "experiences": "records", "projects": "records", "education": "records",
    "certifications": "records",
}
_INDEX = re.compile(r"(?:0|[1-9][0-9]{0,5})\Z")
_OPERATIONS = {
    "prose": {"rewrite", "replace", "shorten", "clarify", "request_review"},
    "bullet": {"rewrite", "replace", "shorten", "clarify", "remove", "request_review"},
    "highlights": {"reorder", "add_supported", "remove", "request_review"},
    "skills": {"reorder", "add_supported", "remove", "request_review"},
    "groups": {"reorder", "request_review"},
    "records": {"reorder", "add_supported", "remove", "replace", "request_review"},
    "fact": {"request_review"},
}


class ProposalValidationError(ValueError):
    """A proposal violates the evaluation or presentation contract."""


@dataclass(frozen=True)
class ProposalTarget:
    """Approved location and contents compared against the original snapshot."""

    parts: tuple[str, ...]
    kind: FieldKind
    original: object = field(repr=False)
    record_id: str | None = None

    @property
    def file(self) -> str | None:
        """Return the canonical record collection's path, when applicable."""
        return _RECORD_FILES.get(self.parts[0])

    def conflict_scope(self, operation: str) -> tuple[str, ...]:
        """Treat a bullet removal like an edit to the indexed collection."""
        return self.parts[:-1] if self.kind == "bullet" and operation == "remove" else self.parts


def _location_parts(location: str) -> tuple[str, ...]:
    parts = tuple(location[1:].split("/")) if location.startswith("/") else ()
    if not parts or len(parts) > 4 or parts[0] not in _ROOTS or not all(parts):
        raise ProposalValidationError("Expected an approved context target, such as /summary.")
    return parts


def _item(items: object, index: str) -> object:
    if not isinstance(items, list) or not _INDEX.fullmatch(index) or int(index) >= len(items):
        raise ProposalValidationError("Expected an existing, zero-based context index.")
    return items[int(index)]


def _root_target(parts: tuple[str, ...], context: dict[str, object]) -> ProposalTarget:
    name = parts[0]
    kind = _ROOTS[name]
    value = context[name]
    if kind in {"groups", "records"}:
        value = [item["id"] for item in cast(list[dict[str, object]], value)]
    return ProposalTarget(parts, kind, value)


def _record_target(parts: tuple[str, ...], record: dict[str, object]) -> ProposalTarget:
    section, _, name, *rest = parts
    record_id = cast(str, record["id"])
    if section in {"experiences", "projects"} and name == "highlights":
        if rest:
            return ProposalTarget(parts, "bullet", _item(record[name], rest[0]), record_id)
        return ProposalTarget(parts, "highlights", record[name], record_id)
    if not rest and section == "projects" and name == "description":
        return ProposalTarget(parts, "prose", record[name], record_id)
    if not rest and name in _FACT_FIELDS[section] and name in record:
        return ProposalTarget(parts, "fact", record[name], record_id)
    raise ProposalValidationError("Expected a presentation field or approved factual review location.")


def resolve_target(location: str, context: dict[str, object]) -> ProposalTarget:
    """Resolve an approved context location, for example /projects/0/description."""
    parts = _location_parts(location)
    root = parts[0]
    if len(parts) == 1:
        return _root_target(parts, context)
    if len(parts) < 3 or _ROOTS[root] == "prose":
        raise ProposalValidationError("Expected a complete context target.")
    entry = cast(dict[str, object], _item(context[root], parts[1]))
    if root == "skills":
        if len(parts) == 3 and parts[2] == "items":
            return ProposalTarget(parts, "skills", entry["items"], cast(str, entry["id"]))
        raise ProposalValidationError("Expected a skill group's items as the target.")
    return _record_target(parts, entry)


def _tidy(text: str) -> str:
    return " ".join(text.split())


def _localized_sources(
    target: ProposalTarget, language: str, evidence: tuple[ResolvedEvidence, ...],
) -> tuple[str, ...]:
    root = target.parts[0]
    if root in {"title", "summary"}:
        path = f"/profile/{root}/{language}"
        return tuple(
            item.value for item in evidence
            if item.reference["file"] == "career/profile.yaml"
            and item.reference["field_path"] == path and isinstance(item.value, str)
        )
    prefix = f"/{target.parts[2]}/{language}"
    return tuple(
        item.value for item in evidence
        if item.reference["file"] == target.file and item.reference["record_id"] == target.record_id
        and (
            item.reference["field_path"] == prefix
            or (target.parts[2] == "highlights" and item.reference["field_path"].startswith(prefix + "/"))
        )
        and isinstance(item.value, str)
    )


def _whole_sentence_excerpt(text: str, source: str) -> bool:
    # Keep complete sentences together so selection cannot splice a claim or its qualifiers.
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-Þ])", _tidy(source))
    selected = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-Þ])", _tidy(text))
    if len(selected) >= len(sentences):
        return False
    for index in range(len(sentences) - len(selected) + 1):
        if sentences[index:index + len(selected)] == selected:
            return True
    return False


def _validate_text(
    target: ProposalTarget, operation: str, proposed: object,
    evidence: tuple[ResolvedEvidence, ...], language: str,
) -> None:
    if operation == "remove" and target.kind == "bullet" and proposed is None:
        return
    if not isinstance(proposed, str) or not proposed.strip():
        raise ProposalValidationError("Expected nonblank proposed wording for this presentation field.")
    if operation == "shorten" and len(proposed.split()) >= len(cast(str, target.original).split()):
        raise ProposalValidationError("Expected shorter wording for the shorten operation.")
    sources = _localized_sources(target, language, evidence)
    if any(_tidy(proposed) == _tidy(item) for item in sources):
        return
    if target.parts != ("title",) and any(_whole_sentence_excerpt(proposed, item) for item in sources):
        return
    raise ProposalValidationError("Proposed wording requires a complete matching localized canonical passage or sentence excerpt.")


def _ordered_subset(part: list[str], whole: list[str]) -> bool:
    iterator = iter(whole)
    return all(any(item == candidate for candidate in iterator) for item in part)


def _check_collection_edit(
    original: list[str], proposed: list[str], operation: str,
) -> set[str]:
    added, removed = set(proposed) - set(original), set(original) - set(proposed)
    if operation == "reorder" and sorted(proposed) == sorted(original):
        return set()
    if operation == "remove" and len(proposed) < len(original) and _ordered_subset(proposed, original):
        return set()
    if operation == "add_supported" and added and _ordered_subset(original, proposed):
        return added
    if operation == "replace" and added and removed:
        return added
    raise ProposalValidationError("The selected items do not match the requested collection operation.")


def _check_added_skills(
    added: set[str], original: list[str], group_id: str, evidence: tuple[ResolvedEvidence, ...],
    canonical: dict[str, dict[str, object]],
) -> None:
    groups = cast(dict[str, list[str]], canonical["profile"]["skills"])
    available = groups.get(group_id, [])
    present = {canonicalize_term(term, available) for term in original}
    for skill in sorted(added):
        resolved = canonicalize_term(skill, available)
        if resolved is not None and resolved in present:
            raise ProposalValidationError("Added skills must not duplicate a selected skill or its alias.")
        matching_ref = any(
            isinstance(item.value, str) and item.level != "profile"
            and item.reference["field_path"].split("/")[1] in ("technologies", "concepts", "topics", "skills")
            and canonicalize_term(item.value, [skill]) == skill
            for item in evidence
        )
        if skill not in available or not matching_ref or skill_evidence(skill, canonical, [skill])["level"] == "profile":
            raise ProposalValidationError("Each added skill needs a canonical group entry and record-backed technology evidence.")


def _check_additions(
    target: ProposalTarget, added: set[str], evidence: tuple[ResolvedEvidence, ...],
    canonical: dict[str, dict[str, object]], language: str,
) -> None:
    if target.kind == "skills":
        _check_added_skills(
            added, cast(list[str], target.original), cast(str, target.record_id),
            evidence, canonical,
        )
        return
    if target.kind == "highlights":
        allowed = {_tidy(item) for item in _localized_sources(target, language, evidence)}
        if all(_tidy(item) in allowed for item in added):
            return
    if target.kind == "records":
        allowed_ids = {
            item.reference["record_id"] for item in evidence
            if item.reference["file"] == target.file and item.reference["field_path"] == "/id"
        }
        if added <= allowed_ids:
            return
    raise ProposalValidationError("Each addition requires exact canonical evidence in the same collection or record.")


def _validate_collection(
    target: ProposalTarget, operation: str, proposed: object,
    evidence: tuple[ResolvedEvidence, ...], canonical: dict[str, dict[str, object]],
    language: str,
) -> None:
    if not isinstance(proposed, list) or not all(isinstance(item, str) and item.strip() for item in proposed):
        raise ProposalValidationError("Expected a list of nonblank items for the collection target.")
    original = cast(list[str], target.original)
    if any(proposed.count(item) > max(1, original.count(item)) for item in set(proposed)):
        raise ProposalValidationError("The proposed collection introduces duplicate items.")
    if operation in {"add_supported", "replace"} and target.kind == "records" and target.parts[0] not in {"experiences", "projects"}:
        raise ProposalValidationError("Record additions are limited to canonical experiences and projects.")
    _validate_selected_ids(target, proposed, canonical)
    added = _check_collection_edit(original, proposed, operation)
    if added:
        _check_additions(target, added, evidence, canonical, language)


def _validate_selected_ids(
    target: ProposalTarget, proposed: list[str], canonical: dict[str, dict[str, object]],
) -> None:
    if target.kind == "groups" and not set(proposed) <= canonical["profile"]["skills"].keys():
        raise ProposalValidationError("Expected canonical skill group IDs.")
    if target.kind != "records":
        return
    root = target.parts[0]
    records = cast(list[dict[str, object]], canonical[root][root])
    try:
        select_records(records, {"include": proposed, "exclude": []}, root)
    except CareerDataError:
        raise ProposalValidationError("Expected distinct selected canonical IDs in the same collection.") from None


def validate_target_change(
    target: ProposalTarget, operation: str, original: object, proposed: object,
    evidence: tuple[ResolvedEvidence, ...], canonical: dict[str, dict[str, object]],
    language: str,
) -> None:
    """Validate one presentation proposal without applying it."""
    if operation not in _OPERATIONS[target.kind]:
        raise ProposalValidationError("The operation cannot change this target.")
    if type(original) is not type(target.original) or original != target.original:
        raise ProposalValidationError("Original content does not match the evaluated context target.")
    if operation == "request_review":
        if proposed is not None:
            raise ProposalValidationError("A review request must have null proposed content.")
        return
    if original == proposed:
        raise ProposalValidationError("The proposal does not change the evaluated content.")
    if target.kind in {"prose", "bullet"}:
        _validate_text(target, operation, proposed, evidence, language)
    else:
        _validate_collection(target, operation, proposed, evidence, canonical, language)
