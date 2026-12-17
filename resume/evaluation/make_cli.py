"""Translate Makefile inputs into evaluator requests and existing CLI calls."""

from __future__ import annotations

import code
import os
import subprocess
import sys
from pathlib import Path

from resume.evaluation.contracts import parse_json, wire
from resume.evaluation.orchestrator import EvaluationRun, ExecutionPolicy
from resume.evaluation.prepare import prepare_evaluation
from resume.evaluation.paths import input_parts

DEFAULT = "generated/resumes"


def value(name: str, default: str = "") -> str:
    return os.environ.get(name) or default


def required(name: str) -> str:
    result = value(name)
    if not result:
        raise ValueError(f"Set {name}=<value> for this target. See make help.")
    return result


def variant(identifier: str, prefix: str = "", context: str = "") -> dict[str, str]:
    row = {"id": identifier, "label": identifier.title(),
           "context_path": value(prefix + "CONTEXT", context)}
    if not row["context_path"]:
        required(prefix + "CONTEXT")
    for kind in ("pdf", "docx"):
        if path := value(prefix + kind.upper()):
            row[f"{kind}_path"] = path
    return row


def request_for(mode: str, language: str) -> dict[str, object]:
    request = {"schema_version": "1.0.0", "mode": mode, "report_language": language}
    if mode == "comparative":
        request["variants"] = [variant("original", "ORIGINAL_"), variant("revised", "REVISED_")]
        return request
    context = ""
    if mode == "profile":
        profile = required("PROFILE")
        request["profile_id"] = profile
        context = f"{DEFAULT}/profiles/{profile}/resume-context-{language}.json"
    if mode == "job":
        request["job_description_path"] = required("JOB")
    if mode == "default":
        context = f"{DEFAULT}/resume-context-{language}.json"
    row = variant(language, context=context)
    if mode == "default" and not value("CONTEXT"):
        for kind in ("pdf", "docx"):
            path = f"{DEFAULT}/default/Felipe_Enne_Default_{language.upper()}.{kind}"
            if Path(path).is_file():
                row.setdefault(f"{kind}_path", path)
    input_parts(row["context_path"], "context")
    if not Path(row["context_path"]).is_file():
        raise ValueError(f"Context missing: {row['context_path']!r}. Supply CONTEXT or run the matching resume generation target explicitly.")
    request["variants"] = [row]
    return request


def request_bytes() -> bytes:
    with Path(required("REQUEST")).open("rb") as stream:
        payload = stream.read(65537)
    if len(payload) > 65536:
        raise ValueError("REQUEST must contain at most 64 KiB.")
    return payload


def review_command(action: str) -> list[str]:
    ident = required("RUN_ID")
    if action == "review":
        if decision := value("DECISION"):
            return ["review", "decide", "--", ident, required("PROPOSAL_ID"), decision]
        return ["review", "list", "--", ident]
    if action == "apply":
        return ["apply_proposals", "--", ident, required("VARIANT_ID"), *required("PROPOSAL_IDS").split()]
    return ["reevaluate", "--", ident, required("REVISION_ID")]


def prepare_interactive(payload: bytes) -> None:
    strategy = value("STRATEGY", "standard")
    if strategy not in {"standard", "deep"} or not sys.stdin.isatty():
        raise ValueError("Use a terminal with REQUEST=<json> and STRATEGY=standard or deep.")
    policy = ExecutionPolicy(strategy, max_retries=0, max_rounds=1)
    run = EvaluationRun(prepare_evaluation(parse_json(payload)), policy)
    code.interact(
        "Follow the evaluator README: run.ready_roles(), run.save_packet(), "
        "run.ingest_saved(), run.advance(), then run.save_report() in this session.",
        local={"run": run, "ExecutionPolicy": ExecutionPolicy},
    )


def main(target: str) -> int:
    action = target.removeprefix("evaluate-")
    if action in {"review", "apply", "reevaluate"}:
        module, *arguments = review_command(action)
        return subprocess.run(
            [sys.executable, "-B", "-m", f"resume.evaluation.{module}", *arguments],
            input=request_bytes(), check=False,
        ).returncode
    if action == "prepare":
        prepare_interactive(request_bytes())
        return 0
    mode = {"default-en": "default", "default-pt": "default", "compare": "comparative"}.get(action, action)
    language = action[-2:] if mode == "default" else value("RESUME_LANG", "en")
    if language not in {"en", "pt"} or value("STRATEGY", "quick") != "quick":
        raise ValueError("Use RESUME_LANG=en or pt and STRATEGY=quick, or make evaluate-prepare for qualitative execution.")
    payload = request_bytes() if value("REQUEST") else wire(request_for(mode, language))
    request = parse_json(payload)
    if not isinstance(request, dict) or request.get("mode") != mode or request.get("report_language") != language:
        raise ValueError(f"REQUEST must specify mode {mode} and report language {language}.")
    print(EvaluationRun(prepare_evaluation(request), ExecutionPolicy("quick")).save_report())
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1]))
    except (ValueError, OSError, RecursionError) as error:
        print(f"Evaluator: {error}", file=sys.stderr)
        raise SystemExit(2) from None
