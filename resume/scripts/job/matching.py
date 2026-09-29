#!/usr/bin/env python3
"""Match a job description against canonical career facts.

Scoring weights live in vocabulary.py so selection rules stay explicit.
Changing a weight changes which existing facts are emphasized; it must not
create new facts.
"""

from __future__ import annotations

from resume.scripts.job.phrases import (
    analyze_job,
    canonical_skill_groups,
    inferred_leading_title,
    section_text,
    skill_inventory,
    slugify,
    text_tokens,
)
from resume.scripts.job.ranking import (
    experience_is_highly_relevant,
    filter_skill_groups,
    qualifies_as_third_project,
    rank_highlights,
    relevance_score,
    score_project,
    select_education,
    select_experiences,
    select_projects,
)
from resume.scripts.job.vocabulary import (
    DIRECTED_PROJECT_COUNT,
    MAX_GENERAL_HIGHLIGHTS,
    MAX_PROJECT_HIGHLIGHTS,
    MAX_RELEVANT_HIGHLIGHTS,
    JobContextError,
)


__all__ = [
    "DIRECTED_PROJECT_COUNT",
    "JobContextError",
    "MAX_GENERAL_HIGHLIGHTS",
    "MAX_PROJECT_HIGHLIGHTS",
    "MAX_RELEVANT_HIGHLIGHTS",
    "analyze_job",
    "canonical_skill_groups",
    "experience_is_highly_relevant",
    "filter_skill_groups",
    "inferred_leading_title",
    "qualifies_as_third_project",
    "rank_highlights",
    "relevance_score",
    "score_project",
    "section_text",
    "select_education",
    "select_experiences",
    "select_projects",
    "skill_inventory",
    "slugify",
    "text_tokens",
]
