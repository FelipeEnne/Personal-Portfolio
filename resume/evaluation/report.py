"""Render validated evaluation reports without running evaluation logic."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from copy import deepcopy
from pathlib import Path
from typing import cast

from resume.evaluation.contracts import ContractError, validate_contract
from resume.evaluation.evidence_resolver import EvidenceResolutionError, validate_reference_scope
from resume.evaluation.paths import write_report_pair
from resume.evaluation.privacy import redact_private_text
from resume.evaluation.report_labels import EN, PT, TERMS


Row = dict[str, object]
_PUNCTUATION = str.maketrans({char: f"&#{ord(char)};" for char in "&<>[]()!|\\`*_~#{}$"})
_URL_TRIGGER = re.compile(r"[a-z][a-z0-9+.-]*://|www\.", re.IGNORECASE)
_OBSERVATION_GROUPS = {
    "ats_observations": ("pdf_", "docx_", "extractable_sections", "structured_fields", "essential_fields",
                         "visible_canonical_skill_coverage", "required_coverage", "preferred_coverage"),
    "recruiter_observations": ("recruiter.", "opening_clarity.", "scanability."),
    "technical_observations": ("technical.", "implementation_detail.", "technical_scope."),
    "job_observations": ("job_match.",),
    "evidence_observations": ("evidence.", "claim_support."),
}


def _rows(value: object) -> list[Row]:
    return cast(list[Row], value)


def _safe_text(text: str) -> str:
    text = "".join(" " if unicodedata.category(char) in {"Cc", "Cf"} else char for char in text)
    escaped = " ".join(text.split()).translate(_PUNCTUATION)
    # Escape raw URL triggers too. GFM recognizes URLs outside link syntax.
    return _URL_TRIGGER.sub(lambda match: match[0].replace(":", "&#58;").replace(".", "&#46;"), escaped)


def _redact_value(value: object) -> object:
    if isinstance(value, str):
        return redact_private_text(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    return value


def _redact_report(report: Row) -> None:
    for row in _rows(report.get("variants", [])):
        row["label"] = _redact_value(row["label"])
    target = cast(Row, report.get("target", {}))
    if "label" in target:
        target["label"] = _redact_value(target["label"])
    for row in _rows(target.get("requirements", [])):
        row["wording"] = _redact_value(row["wording"])
    for row in _rows(report["agent_states"]):
        if "reason" in row:
            row["reason"] = _redact_value(row["reason"])
    for row in _rows(report["observations"]):
        row["value"] = _redact_value(row["value"])
    for row in _rows(report["validated_findings"]):
        finding = cast(Row, row["finding"])
        finding["rationale"] = _redact_value(finding["rationale"])
    for proposal in _rows(report["proposed_changes"]):
        for key in ("original_content", "proposed_content", "proposed_change", "rationale"):
            if key in proposal:
                proposal[key] = _redact_value(proposal[key])
    report["limitations"] = _redact_value(report["limitations"])


def _validate_private_fields(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if redact_private_text(key) != key:
                raise ContractError("A report field name contains private content.")
            if key == "evidence_references":
                for reference in _rows(item):
                    validate_reference_scope(reference)
            _validate_private_fields(item)
    elif isinstance(value, list):
        for item in value:
            _validate_private_fields(item)
    elif isinstance(value, str) and redact_private_text(value) != value:
        # Digests are structural identifiers, not human-readable fields to redact.
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            raise ContractError("A report identifier or location contains private content.")


def _prepare_report(result: object) -> Row:
    validate_contract("evaluation-report", result)
    report = deepcopy(cast(Row, result))
    _redact_report(report)
    try:
        _validate_private_fields(report)
    except EvidenceResolutionError:
        raise ContractError("A report references a private or unapproved canonical field.") from None
    validate_contract("evaluation-report", report)
    return report


class _Markdown:
    """Display one validated and privacy-filtered report."""

    def __init__(self, report: Row) -> None:
        self.report = report
        self.pt = report["report_language"] == "pt"
        self.labels = PT if self.pt else EN
        self.lines: list[str] = []
        self.variants = {
            row["variant_id"]: row["label"] for row in _rows(report.get("variants", []))
        }
        self.findings = [
            {**cast(Row, row["finding"]), "variant_id": row["variant_id"], "agent_role": row["agent_role"]}
            for row in _rows(report["validated_findings"])
        ]
        self.finding_index = {(row["variant_id"], row["id"]): row for row in self.findings}
        self.scoring = cast(Row, report.get("scoring", {}))

    def label(self, key: str) -> str:
        return self.labels.get(key, key)

    def term(self, value: object) -> object:
        if isinstance(value, bool):
            value = str(value).lower()
        if isinstance(value, str) and value in TERMS:
            return TERMS[value][int(self.pt)]
        return value

    def text(self, value: object) -> str:
        if value is None:
            return self.label("unavailable")
        if isinstance(value, bool):
            return str(self.term(value))
        if isinstance(value, (int, float)):
            digits = str(value)
            return digits.replace(".", ",") if self.pt else digits
        return _safe_text(str(value))

    def named_variant(self, identifier: object) -> str:
        name = self.variants.get(identifier, identifier)
        return str(identifier) if name == identifier else f"{name} ({identifier})"

    def heading(self, title: str, level: int = 2) -> None:
        self.lines.extend([f"{'#' * level} {self.text(title)}", ""])

    def prose(self, value: object) -> None:
        self.lines.extend([self.text(value), ""])

    def table(self, columns: Iterable[object], rows: Iterable[Iterable[object]]) -> None:
        body = list(rows)
        if not body:
            return
        header = list(columns)
        self.lines.append(self._table_line(header))
        self.lines.append(self._table_line(["---"] * len(header)))
        self.lines.extend(self._table_line(row) for row in body)
        self.lines.append("")

    def _table_line(self, row: Iterable[object]) -> str:
        return "| " + " | ".join(self.text(item) for item in row) + " |"

    def percentage(self, value: object) -> str:
        return self.text(value) if value is None else f"{self.text(value)}%"

    def items(self, values: Iterable[object]) -> str:
        return ", ".join(str(value) for value in values) or self.label("none_recorded")

    def metadata(self) -> None:
        self.heading(self.label("metadata"))
        keys = ("run_id", "generated_at", "schema_version", "mode", "report_language", "rubric_version", "canonical_revision",
                "execution_strategy", "execution_mode")
        rows = [(self.label(key), self.term(self.report[key])) for key in keys if key in self.report]
        target = cast(Row, self.report.get("target", {}))
        kind = target.get("kind", self.scoring.get("weight_mode"))
        if kind is not None:
            label = target.get("label")
            key = "shared_target" if self.report["mode"] == "comparative" else "target"
            rows.append((self.label(key), f"{self.term(kind)} ({label})" if label else self.term(kind)))
        self.table((self.label("kind"), self.label("value")), rows)
        self.heading(self.label("fingerprints"), 3)
        self.table((self.label("kind"), self.label("variant"), self.label("sha256")), (
            (self.term(row["kind"]), self.named_variant(row["variant_id"]) if "variant_id" in row else None, row["sha256"])
            for row in _rows(self.report["input_fingerprints"])
        ))
        if self.report.get("execution_strategy") == "quick":
            self.prose(self.label("quick_note"))

    def overview(self) -> None:
        variants = _rows(self.scoring.get("variants", []))
        if not variants:
            return
        self.heading(self.label("summary_score"))
        self.table(
            [self.label("variant"), *(self.named_variant(row["variant_id"]) for row in variants)],
            [
                [self.label("summary_score"), *(row["overall_score"] for row in variants)],
                [self.label("classification"), *(self.term(row["classification"]) for row in variants)],
                [self.label("coverage"), *(self.percentage(row["coverage"]) for row in variants)],
                [self.label("scoring_status"), *(self.term(row["status"]) for row in variants)],
            ],
        )

    def score_details(self) -> None:
        for variant in _rows(self.scoring.get("variants", [])):
            dimensions = cast(dict[str, Row], variant["dimensions"])
            label = self.named_variant(variant["variant_id"])
            self.heading(f"{self.label('dimensions')} · {label}")
            self.table((self.label("dimension"), self.label("score"), self.label("coverage"), self.label("weight"), self.label("status")), (
                (self.term(name), row["score"], self.percentage(row["coverage"]), self.percentage(row["weight"]), self.term(row["status"]))
                for name, row in sorted(dimensions.items())
            ))
            self.heading(f"{self.label('criteria')} · {label}", 3)
            self.table((self.label("dimension"), self.label("criterion"), self.label("score"), self.label("weight"), self.label("status")), (
                (self.term(name), self.term(criterion), item["score"], self.percentage(item["effective_weight"]), self.term(item["status"]))
                for name, row in sorted(dimensions.items())
                for criterion, item in sorted(cast(dict[str, Row], row["criteria"]).items())
            ))

    def comparison(self) -> None:
        comparison = cast(Row | None, self.scoring.get("comparison"))
        if comparison is None:
            return
        baseline, candidate = (self.named_variant(row["variant_id"]) for row in _rows(self.scoring["variants"]))
        self.heading(self.label("comparison"))
        shared = cast(list[str], comparison["shared_criteria"])
        if not shared:
            self.prose(self.label("no_shared"))
        self.table((self.label("criterion"), baseline, candidate), (
            (self.label("shared_score"), comparison["baseline_score"], comparison["candidate_score"]),
        ))
        rows = [
            (self.label("shared_criteria"), self.items(self.term(item) for item in shared)),
            (self.label("coverage_delta"), comparison["coverage_delta"]),
        ]
        if shared and comparison["score_delta"] is not None:
            rows.insert(1, (self.label("score_delta"), comparison["score_delta"]))
        for key, variant in (("baseline_only", baseline), ("candidate_only", candidate)):
            criteria = cast(list[str], comparison[f"{key}_criteria"])
            if criteria:
                rows.append((f"{self.label(key)} · {variant}", self.items(self.term(item) for item in criteria)))
        self.table((self.label("observation"), self.label("value")), rows)

    def critical(self) -> None:
        rows = []
        for variant in _rows(self.scoring.get("variants", [])):
            for identifier in cast(list[str], variant["critical_finding_ids"]):
                finding = self.finding_index.get((variant["variant_id"], identifier))
                rationale = self.label("reference_only") if finding is None else finding["rationale"]
                rows.append((self.named_variant(variant["variant_id"]), identifier, rationale))
        if rows:
            self.heading(self.label("critical_blockers"))
            self.prose(self.label("blocked"))
            self.table((self.label("variant"), self.label("finding"), self.label("rationale")), rows)

    def executive(self) -> None:
        results = _rows(self.report.get("consolidation", []))
        rows = []
        for summary in results:
            for category in ("strengths", "weaknesses"):
                for identifier in cast(list[str], summary[category]):
                    item = self.finding_index.get((summary["variant_id"], identifier))
                    if item is not None:
                        rows.append((self.named_variant(item["variant_id"]), self.label(category),
                                     self.term(item["agent_role"]), item["id"], item["rationale"]))
        groups = [
            (self.named_variant(summary["variant_id"]), self.label(kind), self.items(group))
            for summary in results for kind in ("duplicates", "disagreements")
            for group in cast(list[list[str]], summary[kind])
        ]
        if rows or groups:
            self.heading(self.label("executive"))
            self.table((self.label("variant"), self.label("kind"), self.label("role"), self.label("finding"), self.label("rationale")), rows)
            self.table((self.label("variant"), self.label("kind"), self.label("findings")), groups)

    def agents(self) -> None:
        rows = _rows(self.report["agent_states"])
        if rows:
            self.heading(self.label("agents"))
            self.table((self.label("variant"), self.label("role"), self.label("status"),
                        self.label("attempts"), self.label("execution_mode"), self.label("reason")), (
                (self.named_variant(row["variant_id"]), self.term(row["agent_role"]), self.term(row["status"]),
                 row.get("attempts"), self.term(row.get("execution_mode")), row.get("reason")) for row in rows
            ))

    def requirements(self) -> None:
        target = cast(Row, self.report.get("target", {}))
        wording = {row["id"]: row["wording"] for row in _rows(target.get("requirements", []))}
        prefix = "job_match.requirement:"
        rows = [
            (self.named_variant(row["variant_id"]), key.removeprefix(prefix),
             wording.get(key.removeprefix(prefix)), self.term(row["value"]))
            for row in _rows(self.report["observations"])
            if (key := cast(str, row["criterion"])).startswith(prefix)
        ]
        if rows:
            self.heading(self.label("job_requirements"))
            self.table((self.label("variant"), self.label("requirement"), self.label("wording"), self.label("classification")), rows)

    def _observation_rows(self) -> dict[str, list[tuple[object, ...]]]:
        values: dict[tuple[object, str], Row] = {}
        for row in _rows(self.report["observations"]):
            name = cast(str, row["criterion"])
            if name.startswith("job_match.requirement:"):
                continue
            base, _, suffix = name.rpartition(".")
            key = (row["variant_id"], base if suffix in {"status", "numerator", "denominator"} else name)
            values.setdefault(key, {})[suffix if key[1] == base else "value"] = row["value"]
        result: dict[str, list[tuple[object, ...]]] = defaultdict(list)
        for (variant, name), item in values.items():
            group = next((key for key, prefixes in _OBSERVATION_GROUPS.items() if name.startswith(prefixes)), "observations")
            counts = (
                f"{self.text(item.get('numerator'))} / {self.text(item.get('denominator'))}"
                if "numerator" in item or "denominator" in item else None
            )
            value = item.get("value")
            result[group].append((self.named_variant(variant), self.term(name), self.term(value), self.term(item.get("status")), counts))
        return result

    def observations(self) -> None:
        groups = self._observation_rows()
        for group in (*_OBSERVATION_GROUPS, "observations"):
            if group in groups:
                self.heading(self.label(group))
                self.table((self.label("variant"), self.label("observation"), self.label("value"),
                            self.label("status"), self.label("counts")), groups[group])

    def finding_sections(self) -> None:
        groups = dict.fromkeys(cast(str, item["agent_role"]) for item in self.findings)
        for role in groups:
            key = f"{role}_findings"
            heading = self.labels[key] if key in self.labels else f"{self.term(role)} · {self.label('findings')}"
            self.heading(heading)
            self.table((self.label("variant"), self.label("finding"), self.label("criterion"), self.label("severity"),
                        self.label("location"), self.label("rationale")), (
                (self.named_variant(row["variant_id"]), row["id"], self.term(row["criterion"]), self.term(row["severity"]),
                 self.items(row[key] for key in ("resume_location", "requirement_id") if key in row), row["rationale"])
                for row in self.findings if row["agent_role"] == role
            ))

    def proposal_sections(self) -> None:
        proposals = _rows(self.report["proposed_changes"])
        if not proposals:
            return
        self.heading(self.label("proposals"))
        for proposal in proposals:
            self.heading(f"{self.named_variant(proposal['variant_id'])} · {proposal['id']}", 3)
            keys = ("status", "priority", "operation", "target", "rationale")
            rows = [
                (self.label("proposal_target" if key == "target" else key), self.term(proposal[key]))
                for key in keys if key in proposal
            ]
            links = cast(list[object], proposal.get("finding_ids", [proposal.get("finding_id")]))
            rows.append((self.label("linked_findings"), self.items(links)))
            if "affected_criteria" in proposal:
                rows.append((self.label("affected_criteria"), self.items(self.term(item) for item in cast(list, proposal["affected_criteria"]))))
            for name, key in (("original", "original_content"), ("proposed", "proposed_content"), ("proposed", "proposed_change")):
                if key in proposal:
                    value = proposal[key]
                    rows.append((self.label(name), self.items(value) if isinstance(value, list) else value))
            self.table((self.label("kind"), self.label("value")), rows)

    def references(self) -> None:
        rows = [
            (self.named_variant(row["variant_id"]), row["id"], ref["file"], ref["record_id"], ref["field_path"])
            for row in (*self.findings, *_rows(self.report["proposed_changes"]))
            for ref in _rows(row["evidence_references"])
        ]
        if rows:
            self.heading(self.label("evidence"))
            self.table((self.label("variant"), "ID", self.label("file"), self.label("record_id"),
                        self.label("field_path")), rows)

    def limitations(self) -> None:
        self.heading(self.label("limitations"))
        for value in (*cast(list[str], self.report["limitations"]), self.label("ats_limit")):
            self.lines.append(f"- {self.text(value)}")
        self.lines.append("")

    def render(self) -> str:
        self.heading(self.label("title"), 1)
        self.metadata()
        self.overview()
        self.critical()
        self.executive()
        self.comparison()
        self.score_details()
        self.agents()
        self.requirements()
        self.observations()
        self.finding_sections()
        self.proposal_sections()
        self.references()
        self.limitations()
        return "\n".join(self.lines)


def render_markdown(result: object) -> str:
    """Render a validated final evaluation result as localized Markdown."""
    return _Markdown(_prepare_report(result)).render()


def _encode_json(report: Row) -> str:
    return json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def render_json(result: object) -> str:
    """Render privacy-filtered evaluation JSON, for example render_json(run.finalize())."""
    return _encode_json(_prepare_report(result))


def write_reports(root: Path, result: object) -> tuple[Path, Path]:
    """Write report.json and report.md from the same validated evaluation."""
    report = _prepare_report(result)
    payload = _encode_json(report)
    markdown = _Markdown(report).render()
    return write_report_pair(root, cast(str, report["run_id"]), payload.encode("utf-8"), markdown.encode("utf-8"))
