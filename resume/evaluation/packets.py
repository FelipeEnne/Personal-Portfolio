"""Make bounded, contact-minimized Codex review packets."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from typing import cast

from resume.evaluation.evidence_resolver import EvidenceResolutionError
from resume.evaluation.prepare import PreparedEvaluation, PreparedVariant


ROLE_CRITERIA = {
    "ats": ("extractable_sections", "structured_fields"),
    "recruiter": ("opening_clarity", "scanability"),
    "technical": ("implementation_detail", "technical_scope"),
    "job_match": ("required_coverage", "preferred_coverage"),
    "evidence": ("claim_support", "evidence_level_alignment"),
    "improvement": (),
    "supervisor": (),
}
SPECIALISTS = tuple(ROLE_CRITERIA)[:5]
_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_URL = re.compile(r"(?:https?://|www\.|mailto:|file://)\S+", re.IGNORECASE)
_PHONE = re.compile(r"(?<!\w)(?:\+\s*)?(?:\(?\d{1,3}\)?[ .-]?)?\(?\d{2,3}\)?[ .-]?\d{4,5}[ .-]?\d{4}(?!\w)")
_PUBLIC_FIELDS = {
    "skills": ("items",),
    "experiences": ("role", "company", "start_date", "end_date", "current", "technologies", "highlights"),
    "projects": ("name", "description", "technologies", "concepts", "highlights"),
    "education": ("degree", "institution", "institution_short", "field", "start_date", "end_date", "topics", "description"),
    "certifications": ("name", "issuer", "issue_date", "expiration_date", "skills"),
}


def wire(value: object) -> bytes:
    """Serialize bounded evaluator data deterministically, e.g. wire(packet)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def redact(text: str, variant: PreparedVariant) -> str:
    """Remove known contact values and common contact patterns from packet text."""
    context = variant.context.context or {}
    contacts = cast(dict[str, object], context.get("contact", {}))
    identity = cast(dict[str, object], context.get("candidate", {}))
    values = (*contacts.values(), identity.get("name"))
    for value in values:
        if isinstance(value, str) and value:
            text = re.sub(re.escape(value), "[redacted]", text, flags=re.IGNORECASE)
    return _PHONE.sub("[redacted]", _URL.sub("[redacted]", _EMAIL.sub("[redacted]", text)))


def _clean(value: object, variant: PreparedVariant) -> object:
    if isinstance(value, str):
        return redact(value, variant)
    if isinstance(value, list):
        return [_clean(item, variant) for item in value]
    if isinstance(value, dict):
        return {key: _clean(item, variant) for key, item in value.items()}
    return value


def _resume_rows(variant: PreparedVariant) -> Iterable[dict[str, object]]:
    context = variant.context.context or {}
    for field in ("title", "summary"):
        yield {"location": f"/{field}", "content": context[field]}
    for section, fields in _PUBLIC_FIELDS.items():
        entries = cast(list[dict[str, object]], context.get(section, []))
        if not entries:
            yield {"location": f"/{section}", "content": []}
        for index, entry in enumerate(entries):
            yield {
                "location": f"/{section}/{index}",
                "content": {name: entry[name] for name in ("id", *fields) if name in entry},
            }


def _references(variant: PreparedVariant, role: str, findings: list[dict[str, object]]) -> Iterable[dict[str, object]]:
    for row in findings:
        finding = cast(dict[str, object], row["finding"])
        yield from cast(list[dict[str, object]], finding["evidence_references"])
    if role in {"technical", "evidence", "improvement"}:
        for technology in variant.technical.technologies or ():
            if technology.mentions:
                yield from (link.reference for link in technology.evidence if link.selected_record)
    if role in {"job_match", "improvement"}:
        for requirement in variant.job_match.requirements:
            for item in requirement.evidence:
                yield from (link.reference for link in item.canonical_links[:2])
    if role == "improvement":
        language = (variant.context.context or {})["language"]
        for name in ("title", "summary"):
            yield {"file": "career/profile.yaml", "record_id": None, "field_path": f"/profile/{name}/{language}"}


def _excerpts(
    run: PreparedEvaluation, references: Iterable[dict[str, object]],
) -> Iterable[dict[str, object]]:
    seen: set[bytes] = set()
    for reference in references:
        key = wire(reference)
        if key in seen:
            continue
        seen.add(key)
        try:
            resolved = run.snapshot.resolve(reference, expected_revision=run.snapshot.revision)
        except EvidenceResolutionError:
            continue
        yield {"reference": reference, "level": resolved.level, "excerpt": resolved.value}


def _details(variant: PreparedVariant, role: str) -> Iterable[dict[str, object]]:
    if role == "ats":
        for kind, headings in variant.ats.headings.items():
            yield {"artifact": kind, "section_order": headings}
        for kind, comparison in variant.ats.context_comparisons.items():
            yield {"artifact": kind, "expected_sections": comparison.expected_sections,
                   "surviving_sections": comparison.surviving_sections}
    if role in {"technical", "evidence", "improvement"}:
        for technology in variant.technical.technologies or ():
            if technology.mentions:
                yield {"technology": technology.technology, "career_level": technology.career_level,
                       "visible_record_level": technology.visible_record_level,
                       "locations": tuple(item.location for item in technology.mentions)}
    if role == "job_match":
        for row in variant.job_match.requirements:
            yield {"requirement_id": row.requirement.id, "review_locations": row.review_locations,
                   "technologies": [{"skill": item.technology, "career_level": item.career_level,
                                     "selected_record_level": item.selected_record_level,
                                     "expected_visible": item.expected_text_visible,
                                     "rendered_visible": item.rendered_text_visible} for item in row.evidence]}


def _append(
    packet: dict[str, object], name: str, rows: Iterable[object],
    variant: PreparedVariant, budget: int,
) -> None:
    collection = cast(list[object], packet[name])
    for row in rows:
        collection.append(_clean(row, variant))
        if len(wire(packet)) > budget:
            collection.pop()
            packet["truncated"] = True
            break


def build_packet(
    run: PreparedEvaluation, variant: PreparedVariant, role: str,
    findings: list[dict[str, object]], proposals: list[dict[str, object]],
    states: list[dict[str, object]], *, run_id: str, attempt: int, max_bytes: int,
) -> dict[str, object]:
    """Build one scope-limited packet carrying an exact result binding."""
    requirements = [
        {"id": item.requirement.id, "wording": item.requirement.wording,
         "section": item.requirement.section, "status": item.status}
        for item in variant.job_match.requirements
    ]
    criteria = {
        name: {"anchors": dict(run.rubric.criteria[name].anchors), "source": run.rubric.criteria[name].source,
               "measure": run.rubric.criteria[name].measure}
        for name in (ROLE_CRITERIA[role] or tuple(run.rubric.criteria))
    }
    packet: dict[str, object] = {
        "run_id": run_id, "agent_role": role, "variant_id": variant.id, "attempt": attempt,
        "mode": run.request["mode"], "target_mode": run.target_mode,
        "report_language": run.request["report_language"], "resume_language": (variant.context.context or {})["language"],
        "canonical_revision": run.snapshot.revision, "input_fingerprints": run.fingerprints(variant.id),
        "criteria": criteria, "truncated": False,
        "resume": [], "requirements": [], "observations": [], "findings": [],
        "evidence": [], "details": [], "pending_proposals": [], "states": [], "profile": [],
    }
    budget = max_bytes - 95  # Reserve the binding and its JSON key.
    if len(wire(packet)) > budget:
        raise ValueError("Packet budget is too small for the required binding and rubric metadata.")
    _append(packet, "findings", findings, variant, budget)
    if role == "supervisor":
        _append(packet, "states", states, variant, budget)
        _append(packet, "pending_proposals", ({"id": item["id"], "target": item["target"],
                 "operation": item["operation"], "rationale": item["rationale"]} for item in proposals), variant, budget)
    else:
        _append(packet, "profile", [run.profile] if run.profile else [], variant, budget)
        _append(packet, "resume", _resume_rows(variant), variant, budget)
        _append(packet, "requirements", requirements if role in {"ats", "recruiter", "technical", "job_match", "improvement"} else [], variant, budget)
        relevant = variant.checks()
        observations = relevant[role].report_observations() if role in relevant else []
        _append(packet, "observations", observations, variant, budget)
        _append(packet, "evidence", _excerpts(run, _references(variant, role, findings)), variant, budget)
        _append(packet, "details", _details(variant, role), variant, budget)
    packet["binding"] = hashlib.sha256(wire(packet)).hexdigest()
    return packet
