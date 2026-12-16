"""Local deterministic checks for resume evaluation."""

from typing import TypedDict


class ReportObservation(TypedDict):
    """Scalar observation accepted by the evaluation report contract."""

    variant_id: str
    criterion: str
    value: int | float | str | bool | None
