"""Turn canonical projects into public portfolio entries."""

from __future__ import annotations

from portfolio.scripts.context.career_values import (
    PortfolioDataError,
    localized_string,
    optional_string,
    records_by_id,
    require_boolean,
    require_mapping,
    require_string,
    select_records,
    string_list,
    unique_string_list,
    validated_repo_file,
)


def presentation_map(
    policy: dict[str, object], records: dict[str, dict[str, object]]
) -> dict[str, object]:
    presentation = require_mapping(
        policy.get("presentation"), "default_portfolio.projects.presentation"
    )
    unknown = sorted(set(presentation) - set(records))
    if unknown:
        raise PortfolioDataError(
            "default_portfolio.projects.presentation references unknown canonical "
            f"IDs: {', '.join(unknown)}"
        )
    return presentation


def require_selected_presentation(
    included_ids: list[str], presentation: dict[str, object]
) -> None:
    missing = [project_id for project_id in included_ids if project_id not in presentation]
    if missing:
        raise PortfolioDataError(
            "default_portfolio.projects.presentation is missing selected IDs: "
            + ", ".join(missing)
        )


def project_image(
    visual: dict[str, object], project_id: str, warnings: list[str]
) -> str | None:
    image = validated_repo_file(
        visual.get("image"),
        f"default_portfolio.projects.presentation.{project_id}.image",
        nullable=True,
    )
    if image is None:
        warnings.append(f"project '{project_id}' has no presentation image configured")
    return image


def project_links(record: dict[str, object], path: str) -> dict[str, str | None]:
    links = require_mapping(record.get("links"), f"{path}.links")
    return {
        "github": optional_string(links.get("github"), f"{path}.links.github"),
        "demo": optional_string(links.get("demo"), f"{path}.links.demo"),
    }


def project_entry(
    record: dict[str, object],
    index: int,
    presentation: dict[str, object],
    language: str,
    warnings: list[str],
) -> dict[str, object]:
    path = f"selected projects[{index}]"
    project_id = require_string(record.get("id"), f"{path}.id")
    visual = require_mapping(
        presentation[project_id],
        f"default_portfolio.projects.presentation.{project_id}",
    )
    featured = require_boolean(record.get("featured"), f"{path}.featured")
    if not featured:
        warnings.append(f"selected project '{project_id}' is not marked featured")
    return {
        "id": project_id,
        "name": require_string(record.get("name"), f"{path}.name"),
        "description": localized_string(
            record.get("description"), language, f"{path}.description"
        ),
        "technologies": string_list(record.get("technologies"), f"{path}.technologies"),
        "links": project_links(record, path),
        "image": project_image(visual, project_id, warnings),
        "featured": featured,
    }


def build_projects(
    canonical_projects: dict[str, object],
    policy_value: object,
    language: str,
    warnings: list[str],
) -> list[dict[str, object]]:
    """Select configured projects and attach their presentation images.

    Example:
        build_projects(canonical["projects"], policy["projects"], "en", warnings)
    """
    records = records_by_id(canonical_projects.get("projects"), "projects.yaml.projects")
    policy = require_mapping(policy_value, "default_portfolio.projects")
    included_ids = unique_string_list(
        policy.get("include"), "default_portfolio.projects.include"
    )
    selected = select_records(records, included_ids, "default_portfolio.projects.include")
    presentation = presentation_map(policy, records)
    require_selected_presentation(included_ids, presentation)
    return [
        project_entry(record, index, presentation, language, warnings)
        for index, record in enumerate(selected)
    ]
