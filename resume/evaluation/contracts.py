"""Offline validation of the evaluator's existing JSON contracts."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator, RefResolver


SCHEMA_DIR = Path(__file__).with_name("schemas")
_NAMES = (
    "evaluation-request", "agent-result", "evaluation-report",
    "review-decision", "revision-manifest",
)


class ContractError(ValueError):
    """The input does not satisfy a local evaluation contract."""


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ContractError("JSON contains ambiguous duplicate keys.")
    return result


def _invalid_constant(value: str) -> None:
    raise ContractError(f"Expected finite JSON values; found {value}.")


def parse_json(payload: str | bytes) -> object:
    """Read JSON without duplicate keys or non-finite constants."""
    value = json.loads(payload, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
    try:
        wire(value)
    except (ValueError, RecursionError):
        raise ContractError("Expected finite JSON values and valid Unicode text.") from None
    return value


def wire(value: object) -> bytes:
    """Serialize evaluator data deterministically, for example wire(packet)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


class _OfflineResolver(RefResolver):
    def resolve_remote(self, uri: str) -> object:
        raise ContractError("Only registered local evaluator schemas may be resolved.")


def validate_contract(name: str, value: object) -> None:
    """Check one document, for example validate_contract('agent-result', result)."""
    schemas = {
        item: json.loads((SCHEMA_DIR / f"{item}.schema.json").read_text(encoding="utf-8"))
        for item in _NAMES
    }
    schema = schemas[name]
    resolver = _OfflineResolver.from_schema(
        schema, store={entry["$id"]: entry for entry in schemas.values()}
    )
    error = next(Draft202012Validator(schema, resolver=resolver).iter_errors(value), None)
    if error is not None:
        # Raw validation errors can contain untrusted personal content.
        raise ContractError(f"Invalid {name} at {error.json_path!r} ({error.validator}).")
