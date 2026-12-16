"""Read and check canonical career YAML used by the public portfolio."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import cast

try:
    import yaml
except ImportError:  # pragma: no cover - depends on the execution environment
    print(
        "Error: PyYAML is required. Install dependencies with "
        "'python3 -m pip install -r portfolio/requirements.txt'.",
        file=sys.stderr,
    )
    raise SystemExit(2)


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CAREER_DIR = REPOSITORY_ROOT / "career"

CANONICAL_FILES = {
    "profile": "profile.yaml",
    "experiences": "experience.yaml",
    "education": "education.yaml",
    "projects": "projects.yaml",
    "certifications": "certifications.yaml",
}


class PortfolioDataError(ValueError):
    """Raised for invalid canonical data or presentation configuration."""


def require_mapping(value: object, path: str) -> dict[str, object]:
    """Return value when it is a YAML mapping.

    Example:
        require_mapping({"id": "ada"}, "profile")
    """
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    raise PortfolioDataError(f"{path} is {value!r}; expected a mapping")


def require_list(value: object, path: str) -> list[object]:
    if isinstance(value, list):
        return cast(list[object], value)
    raise PortfolioDataError(f"{path} is {value!r}; expected a list")


def require_string(value: object, path: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise PortfolioDataError(f"{path} is {value!r}; expected a non-empty string")


def optional_string(value: object, path: str) -> str | None:
    if value is None:
        return None
    return require_string(value, path)


def require_boolean(value: object, path: str) -> bool:
    if isinstance(value, bool):
        return value
    raise PortfolioDataError(f"{path} is {value!r}; expected a boolean")


def string_list(value: object, path: str) -> list[str]:
    return [
        require_string(item, f"{path}[{index}]")
        for index, item in enumerate(require_list(value, path))
    ]


def unique_string_list(value: object, path: str) -> list[str]:
    values = string_list(value, path)
    seen: set[str] = set()
    for item in values:
        if item in seen:
            raise PortfolioDataError(
                f"duplicate value {item!r} in {path}; expected unique strings"
            )
        seen.add(item)
    return values


def localized_string(value: object, language: str, path: str) -> str:
    translations = require_mapping(value, path)
    if language not in translations:
        raise PortfolioDataError(
            f"{path} is missing language {language!r}; expected keys {sorted(translations)}"
        )
    return require_string(translations[language], f"{path}.{language}")


def load_yaml(path: Path) -> dict[str, object]:
    """Load one YAML file as a mapping.

    Example:
        load_yaml(Path("career/profile.yaml"))
    """
    try:
        with path.open(encoding="utf-8") as stream:
            parsed = yaml.safe_load(stream)
    except yaml.YAMLError as error:
        raise PortfolioDataError(f"invalid YAML in {path}: {error}") from error
    except OSError as error:
        raise PortfolioDataError(f"could not read {path}: {error}") from error
    return require_mapping(parsed, str(path))


def load_canonical_data() -> dict[str, dict[str, object]]:
    if not CAREER_DIR.is_dir():
        raise PortfolioDataError(f"career directory not found: {CAREER_DIR}")
    yaml_paths = sorted((*CAREER_DIR.rglob("*.yaml"), *CAREER_DIR.rglob("*.yml")))
    if not yaml_paths:
        raise PortfolioDataError(f"no YAML files found below {CAREER_DIR}")
    parsed_by_path = {path.resolve(): load_yaml(path) for path in yaml_paths}
    canonical: dict[str, dict[str, object]] = {}
    for key, filename in CANONICAL_FILES.items():
        path = (CAREER_DIR / filename).resolve()
        if path not in parsed_by_path:
            raise PortfolioDataError(f"required canonical file not found: {path}")
        canonical[key] = parsed_by_path[path]
    return canonical


def records_by_id(value: object, path: str) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for index, value_record in enumerate(require_list(value, path)):
        record_path = f"{path}[{index}]"
        record = require_mapping(value_record, record_path)
        record_id = require_string(record.get("id"), f"{record_path}.id")
        if record_id in result:
            raise PortfolioDataError(
                f"duplicate id {record_id!r} in {path}; expected unique ids"
            )
        result[record_id] = record
    return result


def select_records(
    records: dict[str, dict[str, object]], include_value: object, path: str
) -> list[dict[str, object]]:
    include = unique_string_list(include_value, path)
    unknown = [record_id for record_id in include if record_id not in records]
    if unknown:
        raise PortfolioDataError(
            f"{path} references unknown canonical IDs: {', '.join(unknown)}"
        )
    return [records[record_id] for record_id in include]


def validated_repo_file(value: object, path: str, *, nullable: bool) -> str | None:
    if value is None and nullable:
        return None
    configured_path = require_string(value, path)
    relative_path = Path(configured_path)
    if relative_path.is_absolute():
        raise PortfolioDataError(
            f"{path} is {configured_path!r}; expected a path relative to the repository"
        )
    resolved = (REPOSITORY_ROOT / relative_path).resolve()
    try:
        resolved.relative_to(REPOSITORY_ROOT.resolve())
    except ValueError as error:
        raise PortfolioDataError(
            f"{path} is {configured_path!r}; expected a path inside the repository"
        ) from error
    if not resolved.is_file():
        raise PortfolioDataError(
            f"{path} references a file that does not exist: {configured_path}"
        )
    return configured_path
