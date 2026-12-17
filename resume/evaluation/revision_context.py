"""Apply only deterministic presentation changes to a detached context."""

from __future__ import annotations

from copy import deepcopy
from typing import cast

from resume.evaluation.evidence_resolver import CanonicalSnapshot
from resume.evaluation.proposal_targets import ProposalTarget, _localized_sources, resolve_target
from resume.scripts.job.build_job_context import validate_job_context


Row = dict[str, object]


class UnsupportedChange(ValueError):
    """A validated proposal still requires manual application or semantic review."""


def _canonical_text(
    target: ProposalTarget, proposal: Row, language: str, snapshot: CanonicalSnapshot,
) -> tuple[str, ...]:
    evidence = tuple(
        snapshot.resolve(ref, expected_revision=snapshot.revision)
        for ref in cast(list[Row], proposal["evidence_references"])
    )
    return _localized_sources(target, language, evidence)


def _selection(target: ProposalTarget, proposed: object, context: Row) -> list[Row]:
    records = cast(list[Row], context[target.parts[0]])
    lookup = {row["id"]: row for row in records}
    identifiers = cast(list[str], proposed)
    if len(records) != len(lookup) or any(ident not in lookup for ident in identifiers):
        raise UnsupportedChange("Adding a record or selecting ambiguous IDs requires manual review.")
    return [lookup[ident] for ident in identifiers]


def _replacement(
    target: ProposalTarget, proposal: Row, context: Row, snapshot: CanonicalSnapshot,
) -> object:
    operation, value = proposal["operation"], proposal["proposed_content"]
    if target.kind in {"records", "groups"} and operation in {"reorder", "remove"}:
        return _selection(target, value, context)
    if target.kind in {"highlights", "skills"} and operation in {"reorder", "remove"}:
        return value
    if target.kind == "bullet" and operation == "remove":
        return None
    if target.kind == "skills" and operation == "add_supported":
        return value
    if target.kind in {"prose", "bullet", "highlights"}:
        return _exact_wording(target, proposal, cast(str, context["language"]), snapshot)
    raise UnsupportedChange("This operation requires manual review or application.")


def _exact_wording(
    target: ProposalTarget, proposal: Row, language: str, snapshot: CanonicalSnapshot,
) -> object:
    operation, value = proposal["operation"], proposal["proposed_content"]
    sources = _canonical_text(target, proposal, language, snapshot)
    if target.kind == "highlights" and operation == "add_supported":
        added = set(cast(list[str], value)) - set(cast(list[str], target.original))
        if added <= set(sources):
            return value
    if target.kind in {"prose", "bullet"} and operation in {"rewrite", "replace", "shorten", "clarify"}:
        if value in sources:
            return value
    raise UnsupportedChange("Only complete verbatim localized canonical passages can be applied automatically.")


def _replace_at(context: Row, parts: tuple[str, ...], replacement: object) -> None:
    parent: object = context
    for part in parts[:-1]:
        parent = parent[int(part)] if isinstance(parent, list) else cast(Row, parent)[part]
    key = parts[-1]
    if isinstance(parent, list):
        if replacement is None:
            del parent[int(key)]
        else:
            parent[int(key)] = replacement
    else:
        cast(Row, parent)[key] = replacement


def revise_context(original: Row, proposals: list[Row], snapshot: CanonicalSnapshot) -> Row:
    """Apply a previously revalidated, nonoverlapping set to a new context copy."""
    revised = deepcopy(original)
    for proposal in proposals:
        target = resolve_target(cast(str, proposal["target"]), revised)
        if target.original != proposal["original_content"]:
            raise UnsupportedChange("The presentation target changed while assembling the revision.")
        replacement = _replacement(target, proposal, revised, snapshot)
        _replace_at(revised, target.parts, replacement)
    if "job" in revised:
        validate_job_context(revised)
    return revised
