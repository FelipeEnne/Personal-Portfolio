"""Rank canonical experiences, projects, education, and highlights for a job."""

from __future__ import annotations

from resume.scripts.job.phrases import (
    alias_phrases,
    canonical_terms,
    canonicalize_term,
    phrase_position,
    record_skill_values,
    section_text,
    skill_inventory,
    text_tokens,
)
from resume.scripts.job.vocabulary import (
    BASE_SUPPORT_GROUPS,
    COMMODITY_ONLY_PROJECT_SCORE_CAP,
    DIRECT_PHRASE_WEIGHT,
    DIRECTED_PROJECT_COUNT,
    EDUCATION_TOPIC_MATCH_WEIGHT,
    EXPERIENCE_TOKEN_OVERLAP_CAP,
    FEATURED_PROJECT_BOOST,
    GENERIC_PROJECT_SKILLS,
    GENERIC_SKILL_WEIGHT,
    HIGHLIGHT_KEYWORD_WEIGHT,
    HIGHLIGHT_SKILL_WEIGHT,
    HIGHLIGHT_TOKEN_OVERLAP_CAP,
    KEYWORD_ALIASES,
    MAX_EDUCATION,
    MAX_EXPERIENCES,
    MAX_PROJECTS,
    MAX_SKILLS,
    MAX_SUPPORTING_SKILLS,
    PROJECT_SIGNAL_BOOSTS,
    PROJECT_SIGNAL_WEIGHT,
    PROJECT_TOKEN_OVERLAP_CAP,
    SUBSTANTIVE_SKILL_WEIGHT,
    SUPPORT_GROUPS_BY_KEYWORD,
    TECHNOLOGY_MATCH_WEIGHT,
    THIRD_PROJECT_MIN_SCORE,
    THIRD_PROJECT_SCORE_RATIO,
)


def localized_record_text(record: dict[str, object]) -> str:
    values: list[str] = []
    for field in ("description", "highlights"):
        value = record.get(field)
        if isinstance(value, dict):
            values.extend(strings_from_localization(value))
    return " ".join(values)


def strings_from_localization(value: dict[object, object]) -> list[str]:
    values: list[str] = []
    for localized in value.values():
        if isinstance(localized, str):
            values.append(localized)
        elif isinstance(localized, list):
            values.extend(item for item in localized if isinstance(item, str))
    return values


def relevance_score(
    record: dict[str, object],
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
) -> int:
    """Score an experience by technology hits, then capped token overlap.

    Example:
        relevance_score(record, {"Python"}, {"python"}, ["Python"])
    """
    record_skills = canonical_terms(record, inventory, ("technologies", "concepts"))
    overlap = len(text_tokens(localized_record_text(record)) & job_tokens)
    return (
        len(matched & record_skills) * TECHNOLOGY_MATCH_WEIGHT
        + min(overlap, EXPERIENCE_TOKEN_OVERLAP_CAP)
    )


def experience_is_highly_relevant(score: int) -> bool:
    return score >= TECHNOLOGY_MATCH_WEIGHT


def select_experiences(
    records: list[dict[str, object]],
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
) -> list[dict[str, object]]:
    scored = [
        (relevance_score(record, matched, job_tokens, inventory), index, record)
        for index, record in enumerate(records)
    ]
    chosen = sorted(scored, key=lambda item: (-item[0], item[1]))[:MAX_EXPERIENCES]
    return [record for _, _, record in sorted(chosen, key=lambda item: item[1])]


def substantive_skill_points(matched_record_skills: set[str]) -> int:
    return sum(
        GENERIC_SKILL_WEIGHT
        if skill in GENERIC_PROJECT_SKILLS
        else SUBSTANTIVE_SKILL_WEIGHT
        for skill in matched_record_skills
    )


def unmatched_phrase_points(
    record_values: list[str], inventory: list[str], job_text: str
) -> int:
    return sum(
        DIRECT_PHRASE_WEIGHT
        for value in record_values
        if canonicalize_term(value, inventory) is None
        and phrase_position(job_text, value) is not None
    )


def project_signal_points(record_id: object, job_text: str) -> int:
    signals = PROJECT_SIGNAL_BOOSTS.get(record_id, ())
    return sum(
        PROJECT_SIGNAL_WEIGHT
        for signal in signals
        if phrase_position(job_text, signal) is not None
    )


def cap_commodity_only_score(score: int, matched_record_skills: set[str]) -> int:
    if matched_record_skills and matched_record_skills <= GENERIC_PROJECT_SKILLS:
        return min(score, COMMODITY_ONLY_PROJECT_SCORE_CAP)
    return score


def featured_project_bonus(record: dict[str, object], matched_skills: set[str]) -> int:
    substantive = matched_skills - GENERIC_PROJECT_SKILLS
    if bool(record.get("featured")) and substantive:
        return FEATURED_PROJECT_BOOST
    return 0


def project_match_score(
    record: dict[str, object],
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
    job_text: str,
) -> int:
    # Substantive technology matches dominate. HTML, CSS, Git and GitHub are
    # weak evidence. A featured project with a real technology match receives
    # a fixed boost so a learning app that lists many commodity skills cannot
    # outrank it.
    record_values = record_skill_values(record, ("technologies", "concepts"))
    record_skills = canonical_terms(record, inventory, ("technologies", "concepts"))
    matched_record_skills = matched & record_skills
    overlap = len(text_tokens(localized_record_text(record)) & job_tokens)
    score = (
        substantive_skill_points(matched_record_skills)
        + unmatched_phrase_points(record_values, inventory, job_text)
        + min(overlap, PROJECT_TOKEN_OVERLAP_CAP)
        + project_signal_points(record.get("id"), job_text)
    )
    score = cap_commodity_only_score(score, matched_record_skills)
    return score + featured_project_bonus(record, matched_record_skills)


def score_project(
    record: dict[str, object],
    index: int,
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
    job_text: str,
) -> tuple[int, bool, int, dict[str, object]]:
    """Rank one project for a job.

    Example:
        score_project(record, 0, {"Python"}, set(), ["Python"], "Python APIs")
    """
    score = project_match_score(record, matched, job_tokens, inventory, job_text)
    return (score, bool(record.get("featured")), index, record)


def qualifies_as_third_project(score: int, leading_score: int) -> bool:
    return (
        score >= THIRD_PROJECT_MIN_SCORE
        and score >= leading_score * THIRD_PROJECT_SCORE_RATIO
    )


def select_projects(
    records: list[dict[str, object]],
    matched: set[str],
    job_tokens: set[str],
    inventory: list[str],
    job_text: str,
) -> list[dict[str, object]]:
    scored = [
        score_project(record, index, matched, job_tokens, inventory, job_text)
        for index, record in enumerate(records)
    ]
    scored.sort(key=lambda item: (-item[0], -int(item[1]), item[2]))
    selected = scored[: min(DIRECTED_PROJECT_COUNT, len(scored))]
    if len(scored) > DIRECTED_PROJECT_COUNT and qualifies_as_third_project(
        scored[DIRECTED_PROJECT_COUNT][0], scored[0][0]
    ):
        selected.append(scored[DIRECTED_PROJECT_COUNT])
    return [record for _, _, _, record in selected[:MAX_PROJECTS]]


def education_topic_matches(record: dict[str, object], matched: set[str]) -> int:
    topics = record.get("topics", [])
    if not isinstance(topics, list):
        return 0
    names = {value for value in topics if isinstance(value, str)}
    return len(matched.intersection(names))


def select_education(
    records: list[dict[str, object]], matched: set[str], job_tokens: set[str]
) -> list[dict[str, object]]:
    scored = []
    for index, record in enumerate(records):
        overlap = len(text_tokens(localized_record_text(record)) & job_tokens)
        score = education_topic_matches(record, matched) * EDUCATION_TOPIC_MATCH_WEIGHT
        scored.append((score + overlap, index, record))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [record for _, _, record in scored[:MAX_EDUCATION]]


def highlight_skill_points(highlight: str, matched_skills: list[str]) -> int:
    score = 0
    for skill in matched_skills:
        if any(
            phrase_position(highlight, phrase) is not None
            for phrase in alias_phrases(skill)
        ):
            score += HIGHLIGHT_SKILL_WEIGHT
    return score


def highlight_keyword_points(highlight: str, analysis: dict[str, object]) -> int:
    keywords = analysis.get("keywords", [])
    if not isinstance(keywords, list):
        return 0
    score = 0
    for keyword in keywords:
        if not isinstance(keyword, str):
            continue
        aliases = KEYWORD_ALIASES.get(keyword, (keyword,))
        if any(phrase_position(highlight, phrase) is not None for phrase in aliases):
            score += HIGHLIGHT_KEYWORD_WEIGHT
    return score


def highlight_score(
    highlight: str,
    matched_skills: list[str],
    analysis: dict[str, object],
    job_tokens: set[str],
) -> int:
    """Score an existing canonical highlight against explicit job signals.

    Technology matches are intentionally dominant.  The remaining token and
    section overlap is only a tie-breaker, so generic language cannot outrank
    a highlight that demonstrates a requested technology.

    Example:
        highlight_score("Built Python APIs", ["Python"], {"keywords": []}, set())
    """
    # Responsibilities/requirements provide useful context, but are weaker
    # evidence than an explicit technology or normalized concept.
    section_tokens = text_tokens(section_text(analysis))
    overlap = len(text_tokens(highlight) & (job_tokens | section_tokens))
    return (
        highlight_skill_points(highlight, matched_skills)
        + highlight_keyword_points(highlight, analysis)
        + min(overlap, HIGHLIGHT_TOKEN_OVERLAP_CAP)
    )


def rank_highlights(
    highlights: list[str],
    job_tokens: set[str],
    limit: int,
    matched_skills: list[str] | None = None,
    analysis: dict[str, object] | None = None,
) -> list[str]:
    # Optional arguments preserve the small helper's existing call contract.
    matched = matched_skills or []
    job_analysis = analysis or {}
    scored = [
        (highlight_score(highlight, matched, job_analysis, job_tokens), index, highlight)
        for index, highlight in enumerate(highlights)
    ]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [highlight for _, _, highlight in scored[:limit]]


def skill_owners(groups: dict[str, list[str]]) -> dict[str, str]:
    return {skill: group for group, values in groups.items() for skill in values}


def experience_skill_frequency(
    experiences: list[dict[str, object]], inventory: list[str]
) -> dict[str, int]:
    frequency = {skill: 0 for skill in inventory}
    for experience in experiences:
        for value in record_skill_values(experience, ("technologies",)):
            canonical = canonicalize_term(value, inventory)
            if canonical is not None:
                frequency[canonical] += 1
    return frequency


def allowed_support_groups(keywords: list[str]) -> set[str]:
    allowed = set(BASE_SUPPORT_GROUPS)
    for keyword in keywords:
        allowed.update(SUPPORT_GROUPS_BY_KEYWORD.get(keyword, ()))
    return allowed


def supporting_skills(
    groups: dict[str, list[str]],
    matched_skills: list[str],
    frequency: dict[str, int],
    keywords: list[str],
) -> list[str]:
    owners = skill_owners(groups)
    order = skill_inventory(groups)
    positions = {skill: index for index, skill in enumerate(order)}
    allowed = allowed_support_groups(keywords)
    ranked = sorted(
        (
            skill
            for skill in order
            if skill not in matched_skills
            and frequency[skill] > 0
            and owners[skill] in allowed
        ),
        key=lambda skill: (-frequency[skill], positions[skill]),
    )
    return ranked[:MAX_SUPPORTING_SKILLS]


def ordered_groups(
    groups: dict[str, list[str]], matched_skills: list[str]
) -> list[tuple[str, list[str]]]:
    matched_positions = {skill: index for index, skill in enumerate(matched_skills)}
    return sorted(
        groups.items(),
        key=lambda item: min(
            (
                matched_positions[skill]
                for skill in item[1]
                if skill in matched_positions
            ),
            default=len(matched_skills) + list(groups).index(item[0]),
        ),
    )


def filter_skill_groups(
    groups: dict[str, list[str]],
    matched_skills: list[str],
    selected_experiences: list[dict[str, object]],
    keywords: list[str],
) -> list[dict[str, object]]:
    """Keep matched skills, then a few supporting skills from allowed groups.

    Example:
        filter_skill_groups({"languages": ["Python"]}, ["Python"], [], [])
    """
    inventory = skill_inventory(groups)
    frequency = experience_skill_frequency(selected_experiences, inventory)
    supporting = supporting_skills(groups, matched_skills, frequency, keywords)
    selected = list(dict.fromkeys((*matched_skills, *supporting)))[:MAX_SKILLS]
    kept_matched = [skill for skill in matched_skills if skill in selected]
    kept_supporting = [skill for skill in supporting if skill in selected]
    result: list[dict[str, object]] = []
    for group, values in ordered_groups(groups, kept_matched):
        items = [skill for skill in kept_matched if skill in values]
        items.extend(skill for skill in values if skill in kept_supporting)
        if items:
            result.append({"id": group, "items": items})
    return result
