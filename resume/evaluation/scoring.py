"""Load the evaluator rubric and aggregate supplied criterion assessments."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Literal, TypedDict, cast

import yaml


RUBRIC_PATH = Path(__file__).parent / "config" / "rubric-v1.yaml"
WEIGHT_MODES = ("default", "profile", "job")
DIMENSIONS = (
    "ats_compatibility",
    "recruiter_impression",
    "technical_strength",
    "job_compatibility",
    "evidence_quality",
    "formatting",
)
STATUS_VALUES = ("measured", "not_measured", "not_applicable", "failed")
ScoreStatus = Literal["measured", "not_measured", "not_applicable", "failed"]
ScoreSource = Literal["deterministic", "qualitative"]


class ScoringError(ValueError):
    """An invalid rubric, score, or evaluation input."""


@dataclass(frozen=True)
class Criterion:
    """Rubric settings for one criterion, such as 'opening_clarity'."""

    dimension: str
    weight: Fraction
    source: ScoreSource
    allow_not_applicable: bool
    measure: str
    anchors: Mapping[int, str]


@dataclass(frozen=True)
class Rubric:
    """A versioned rubric with one weight policy per target mode."""

    version: str
    weights: Mapping[str, Mapping[str, Fraction]]
    criteria: Mapping[str, Criterion]


@dataclass(frozen=True)
class Assessment:
    """A supplied status and optional score, such as Assessment('measured', 90)."""

    status: ScoreStatus
    score: int | float | None = None


@dataclass(frozen=True)
class VariantAssessment:
    """Criterion assessments and unresolved factual finding IDs for one variant."""

    variant_id: str
    assessments: Mapping[str, Assessment] = field(default_factory=dict)
    critical_finding_ids: tuple[str, ...] = ()


class CriterionResult(TypedDict):
    status: ScoreStatus
    score: float | None
    effective_weight: float


class DimensionResult(TypedDict):
    weight: float
    status: ScoreStatus
    score: float | None
    coverage: float
    criteria: dict[str, CriterionResult]


class VariantResult(TypedDict):
    variant_id: str
    dimensions: dict[str, DimensionResult]
    overall_score: float | None
    classification: str | None
    coverage: float
    status: Literal["complete", "partial"]
    critical_finding_ids: list[str]
    approval_blocked: bool


class _ComparableScores(TypedDict):
    shared_criteria: list[str]
    baseline_only_criteria: list[str]
    candidate_only_criteria: list[str]
    baseline_score: float | None
    candidate_score: float | None
    score_delta: float | None


class ComparisonResult(_ComparableScores):
    coverage_delta: float


class ScoringResult(TypedDict):
    weight_mode: str
    variants: list[VariantResult]
    comparison: ComparisonResult | None


@dataclass(frozen=True)
class _CriterionScore:
    status: ScoreStatus
    value: Fraction | None = None


@dataclass(frozen=True)
class _Totals:
    applicable: Fraction
    measured: Fraction
    points: Fraction

    @property
    def average(self) -> Fraction | None:
        """Return the exact measured mean, for example Fraction(85)."""
        return self.points / self.measured if self.measured else None

    @property
    def coverage(self) -> Fraction:
        """Return the exact coverage percentage, or zero when none applies."""
        return 100 * self.measured / self.applicable if self.applicable else Fraction()


def _mapping(value: object, label: str) -> dict[object, object]:
    if not isinstance(value, dict):
        raise ScoringError(f"{label} is {value!r}; expected a mapping")
    return value


def _keys(mapping: Mapping[object, object], keys: Sequence[object], label: str) -> None:
    if set(mapping) != set(keys):
        raise ScoringError(f"{label} keys {list(mapping)!r}; expected {list(keys)!r}")


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ScoringError(f"{label} is {value!r}; expected a nonblank string")
    return value


def _number(value: object, label: str) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScoringError(f"{label} is {value!r}; expected a finite number")
    try:
        return Fraction(str(value))
    except ValueError as error:
        raise ScoringError(f"{label} is {value!r}; expected a finite number") from error


def _bounded_score(value: object) -> Fraction:
    score = _number(value, "criterion score")
    if not 0 <= score <= 100:
        raise ScoringError(f"criterion score {value!r}; expected a value from 0 to 100")
    return score


def _weight_policy(value: object, mode: str) -> dict[str, Fraction]:
    settings = _mapping(value, f"{mode} weights")
    _keys(settings, DIMENSIONS, f"{mode} weights")
    weights = {name: _number(settings[name], f"{mode}.{name}") for name in DIMENSIONS}
    if min(weights.values()) < 0 or sum(weights.values()) != 100:
        raise ScoringError(
            f"{mode} weights {settings!r}; expected nonnegative weights totaling 100"
        )
    return weights


def _criterion(value: object, dimension: str, name: str) -> Criterion:
    settings = _mapping(value, name)
    required = ("source", "weight", "allow_not_applicable", "measure", "anchors")
    _keys(settings, required, name)
    source = settings["source"]
    if source not in ("deterministic", "qualitative"):
        raise ScoringError(
            f"{name}.source is {source!r}; expected deterministic or qualitative"
        )
    weight = _number(settings["weight"], f"{name}.weight")
    if weight <= 0:
        raise ScoringError(
            f"{name}.weight is {settings['weight']!r}; expected a positive weight"
        )
    allow = settings["allow_not_applicable"]
    if not isinstance(allow, bool):
        raise ScoringError(f"{name}.allow_not_applicable {allow!r}; expected a boolean")
    anchors = _mapping(settings["anchors"], f"{name}.anchors")
    _keys(anchors, (0, 50, 100), f"{name}.anchors")
    return Criterion(
        dimension,
        weight,
        cast(ScoreSource, source),
        allow,
        _text(settings["measure"], f"{name}.measure"),
        {point: _text(anchors[point], f"{name}.anchors[{point}]") for point in (0, 50, 100)},
    )


def _criteria(value: object) -> dict[str, Criterion]:
    dimensions = _mapping(value, "dimensions")
    _keys(dimensions, DIMENSIONS, "dimensions")
    criteria: dict[str, Criterion] = {}
    for dimension in DIMENSIONS:
        entries = _mapping(dimensions[dimension], dimension)
        if not entries:
            raise ScoringError(f"{dimension} {entries!r}; expected at least one criterion")
        for name, entry in entries.items():
            criterion_id = _text(name, "criterion ID")
            if criterion_id in criteria:
                raise ScoringError(f"duplicate criterion ID {criterion_id!r}; expected uniqueness")
            criteria[criterion_id] = _criterion(entry, dimension, criterion_id)
    return criteria


def load_rubric(path: Path = RUBRIC_PATH) -> Rubric:
    """Load and validate a versioned rubric. Use load_rubric() for v1."""
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise ScoringError(f"rubric {str(path)!r}; expected valid YAML: {error}") from error
    rubric = _mapping(parsed, "rubric")
    _keys(rubric, ("version", "weights", "dimensions"), "rubric")
    policies = _mapping(rubric["weights"], "weights")
    _keys(policies, WEIGHT_MODES, "weights")
    return Rubric(
        _text(rubric["version"], "rubric version"),
        {mode: _weight_policy(policies[mode], mode) for mode in WEIGHT_MODES},
        _criteria(rubric["dimensions"]),
    )


def _assessment(
    criterion_id: str, assessment: Assessment | None, allow_inapplicable: bool
) -> _CriterionScore:
    if assessment is None:
        return _CriterionScore("not_measured")
    status, score = assessment.status, assessment.score
    if status not in STATUS_VALUES:
        raise ScoringError(
            f"{criterion_id} status {status!r}; expected one of {STATUS_VALUES}"
        )
    if status == "measured":
        return _CriterionScore(status, _bounded_score(score))
    if score is not None:
        raise ScoringError(f"{criterion_id} score {score!r}; expected null for {status}")
    if status == "not_applicable" and not allow_inapplicable:
        raise ScoringError(f"{criterion_id} status {status!r}; expected applicable status")
    return _CriterionScore(status)


def _resolve(
    rubric: Rubric, policy: Mapping[str, Fraction], variant: VariantAssessment
) -> dict[str, _CriterionScore]:
    unknown = variant.assessments.keys() - rubric.criteria.keys()
    if unknown:
        raise ScoringError(f"unknown criteria {sorted(unknown)!r}; expected rubric IDs")
    return {
        name: _assessment(
            name, variant.assessments.get(name), criterion.allow_not_applicable
        )
        if policy[criterion.dimension]
        else _disabled(name, variant.assessments.get(name))
        for name, criterion in rubric.criteria.items()
    }


def _disabled(name: str, assessment: Assessment | None) -> _CriterionScore:
    if assessment is not None and assessment != Assessment("not_applicable"):
        raise ScoringError(f"{name} assessment {assessment!r}; expected disabled criterion")
    return _CriterionScore("not_applicable")


def _effective_weights(
    rubric: Rubric, policy: Mapping[str, Fraction], applicable: set[str]
) -> dict[str, Fraction]:
    budgets = {dimension: Fraction() for dimension in policy}
    for name in applicable:
        criterion = rubric.criteria[name]
        budgets[criterion.dimension] += criterion.weight
    return {
        name: (
            policy[criterion.dimension] * criterion.weight / budgets[criterion.dimension]
            if name in applicable
            else Fraction()
        )
        for name, criterion in rubric.criteria.items()
    }


def _totals(
    weights: Mapping[str, Fraction], scores: Mapping[str, _CriterionScore]
) -> _Totals:
    measured = {
        name: entry.value for name, entry in scores.items() if entry.value is not None
    }
    return _Totals(
        sum(weights.values(), Fraction()),
        sum((weights[name] for name in measured), Fraction()),
        sum((weights[name] * value for name, value in measured.items()), Fraction()),
    )


def _rounded(value: Fraction) -> float:
    magnitude = 100 * abs(value) + Fraction(1, 2)
    cents = magnitude.numerator // magnitude.denominator
    return (-cents if value < 0 else cents) / 100


def _score_value(totals: _Totals) -> float | None:
    average = totals.average
    return None if average is None else _rounded(average)


def classify_score(score: int | float) -> str:
    """Classify at report precision. Example: classify_score(89.995) is excellent."""
    rounded = _rounded(_bounded_score(score))
    thresholds = (
        (90, "excellent"),
        (80, "very_good"),
        (70, "good"),
        (60, "needs_improvement"),
        (40, "weak"),
    )
    return next((label for floor, label in thresholds if rounded >= floor), "deficient")


def _dimension_status(
    totals: _Totals, scores: Mapping[str, _CriterionScore]
) -> ScoreStatus:
    if totals.measured:
        return "measured"
    if not totals.applicable:
        return "not_applicable"
    failed = any(item.status == "failed" for item in scores.values())
    return "failed" if failed else "not_measured"


def _dimension_result(
    weight: Fraction,
    effective: Mapping[str, Fraction],
    scores: Mapping[str, _CriterionScore],
) -> DimensionResult:
    totals = _totals(effective, scores)
    return {
        "weight": float(weight),
        "score": _score_value(totals),
        "status": _dimension_status(totals, scores),
        "coverage": _rounded(totals.coverage),
        "criteria": {
            name: {
                "status": item.status,
                "score": _rounded(item.value) if item.value is not None else None,
                "effective_weight": _rounded(effective[name]),
            }
            for name, item in scores.items()
        },
    }


def _applicable(scores: Mapping[str, _CriterionScore]) -> set[str]:
    return {name for name, item in scores.items() if item.status != "not_applicable"}


def _variant_result(
    rubric: Rubric,
    policy: Mapping[str, Fraction],
    variant: VariantAssessment,
    scores: Mapping[str, _CriterionScore],
    weights: Mapping[str, Fraction],
) -> VariantResult:
    totals = _totals(weights, scores)
    overall = _score_value(totals)
    complete = totals.measured > 0 and totals.measured == totals.applicable
    return {
        "variant_id": variant.variant_id,
        "dimensions": _dimension_results(rubric, policy, scores, weights),
        "overall_score": overall,
        "classification": classify_score(overall) if overall is not None else None,
        "coverage": _rounded(totals.coverage),
        "status": "complete" if complete else "partial",
        "critical_finding_ids": list(variant.critical_finding_ids),
        "approval_blocked": bool(variant.critical_finding_ids),
    }


def _dimension_results(
    rubric: Rubric,
    policy: Mapping[str, Fraction],
    scores: Mapping[str, _CriterionScore],
    weights: Mapping[str, Fraction],
) -> dict[str, DimensionResult]:
    results: dict[str, DimensionResult] = {}
    for dimension, weight in policy.items():
        subset = {
            name: scores[name]
            for name, item in rubric.criteria.items()
            if item.dimension == dimension
        }
        dimension_weights = {name: weights[name] for name in subset}
        results[dimension] = _dimension_result(weight, dimension_weights, subset)
    return results


def _comparison(
    rubric: Rubric,
    policy: Mapping[str, Fraction],
    baseline: Mapping[str, _CriterionScore],
    candidate: Mapping[str, _CriterionScore],
) -> _ComparableScores:
    left_measured = {name for name in baseline if baseline[name].value is not None}
    right_measured = {name for name in candidate if candidate[name].value is not None}
    shared = sorted(left_measured & right_measured)
    eligible = _applicable(baseline) & _applicable(candidate)
    weights = _effective_weights(rubric, policy, eligible)
    left = _totals(weights, {name: baseline[name] for name in shared})
    right = _totals(weights, {name: candidate[name] for name in shared})
    left_average, right_average = left.average, right.average
    return {
        "shared_criteria": shared,
        "baseline_only_criteria": sorted(left_measured - right_measured),
        "candidate_only_criteria": sorted(right_measured - left_measured),
        "baseline_score": _score_value(left),
        "candidate_score": _score_value(right),
        "score_delta": (
            _rounded(right_average - left_average)
            if left_average is not None and right_average is not None
            else None
        ),
    }


def _select_mode(mode: str, target_mode: str | None) -> str:
    if mode == "comparative" and (target_mode is None or target_mode in WEIGHT_MODES):
        return target_mode or "default"
    if mode in WEIGHT_MODES and target_mode is None:
        return mode
    raise ScoringError(
        f"mode {mode!r}, target mode {target_mode!r}; expected a known mode and an "
        "optional default, profile, or job target for comparative evaluation"
    )


def _validate_variants(variants: Sequence[VariantAssessment], mode: str) -> None:
    expected = 2 if mode == "comparative" else 1
    ids = [_text(item.variant_id, "variant ID") for item in variants]
    if len(ids) != expected or len(set(ids)) != expected:
        raise ScoringError(f"variant IDs {ids!r}; expected {expected} distinct {mode} IDs")
    for variant in variants:
        findings = variant.critical_finding_ids
        for finding in findings:
            _text(finding, "critical finding ID")
        if len(set(findings)) != len(findings):
            raise ScoringError(f"critical findings {findings!r}; expected distinct IDs")


def score_evaluation(
    rubric: Rubric,
    mode: str,
    variants: Sequence[VariantAssessment],
    *,
    target_mode: str | None = None,
) -> ScoringResult:
    """Build scoring results, for example score_evaluation(rubric, 'default', [variant])."""
    weight_mode = _select_mode(mode, target_mode)
    _validate_variants(variants, mode)
    policy = rubric.weights[weight_mode]
    scores = [_resolve(rubric, policy, item) for item in variants]
    weights = [_effective_weights(rubric, policy, _applicable(item)) for item in scores]
    results = [
        _variant_result(rubric, policy, variant, score, effective)
        for variant, score, effective in zip(variants, scores, weights)
    ]
    comparison: ComparisonResult | None = None
    if mode == "comparative":
        left_coverage = _totals(weights[0], scores[0]).coverage
        right_coverage = _totals(weights[1], scores[1]).coverage
        comparison = {
            **_comparison(rubric, policy, scores[0], scores[1]),
            "coverage_delta": _rounded(right_coverage - left_coverage),
        }
    return {"weight_mode": weight_mode, "variants": results, "comparison": comparison}
