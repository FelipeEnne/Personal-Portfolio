"""Scoring weights and match aliases for job-specific resume selection.

Changing a weight changes which existing facts are emphasized. It must not
create new facts.
"""

from __future__ import annotations


MAX_SKILLS = 14
MAX_SUPPORTING_SKILLS = 3
MAX_EXPERIENCES = 6
MAX_PROJECTS = 3
MAX_EDUCATION = 2
MAX_RELEVANT_HIGHLIGHTS = 2
MAX_GENERAL_HIGHLIGHTS = 1
MAX_PROJECT_HIGHLIGHTS = 2

# The directed selector always keeps this many projects. Measured page
# capacity may add one more, up to MAX_PROJECTS.
DIRECTED_PROJECT_COUNT = 2

MIN_TOKEN_LENGTH = 3
MAX_INFERRED_TITLE_CHARS = 120

# One explicit technology match outranks token overlap. Experience overlap is
# capped below this weight, so a score at or above it means a technology hit.
TECHNOLOGY_MATCH_WEIGHT = 100
EXPERIENCE_TOKEN_OVERLAP_CAP = 20
EDUCATION_TOPIC_MATCH_WEIGHT = 100

GENERIC_SKILL_WEIGHT = 10
SUBSTANTIVE_SKILL_WEIGHT = 100
DIRECT_PHRASE_WEIGHT = 40
PROJECT_SIGNAL_WEIGHT = 25
PROJECT_TOKEN_OVERLAP_CAP = 20
COMMODITY_ONLY_PROJECT_SCORE_CAP = 30

HIGHLIGHT_SKILL_WEIGHT = 100
HIGHLIGHT_KEYWORD_WEIGHT = 30
HIGHLIGHT_TOKEN_OVERLAP_CAP = 10

# Absolute and relative gates for the optional third directed project.
# Kept separate from FEATURED_PROJECT_BOOST, which only adjusts rank.
THIRD_PROJECT_MIN_SCORE = 80
THIRD_PROJECT_SCORE_RATIO = 0.6

EVIDENCE_LEVEL_RANK = {
    "professional": 1,
    "project": 2,
    "education": 3,
    "study": 4,
    "profile": 5,
}

# Presentation-only matching aliases. Canonical labels remain unchanged.
TECHNOLOGY_ALIASES = {
    "JavaScript": ("JS",),
    "TypeScript": ("TS",),
    "Node.js": ("Node", "NodeJS", "Node JS"),
    "PostgreSQL": ("Postgres", "Postgre SQL"),
    "Apache Spark": ("Spark",),
    "REST APIs": ("REST", "REST API", "RESTful", "RESTful API", "RESTful APIs"),
    "Databricks": ("DataBricks",),
    "HTML5": ("HTML",),
    "CSS3": ("CSS",),
    "pytest": ("automated testing", "automated tests", "testes automatizados"),
    "GitHub Actions": (
        "CI/CD", "continuous integration", "continuous delivery",
        "integração contínua", "entrega contínua",
    ),
}

KEYWORD_ALIASES = {
    "API integrations": (
        "api", "apis", "rest api", "restful", "api integration",
        "api integrations", "integrações de api",
    ),
    "automation": ("automation", "automação", "automations", "automações"),
    "backend": ("backend", "back-end"),
    "data engineering": ("data engineering", "engenharia de dados"),
    "data pipelines": ("data pipeline", "data pipelines", "pipelines de dados"),
    "frontend": ("frontend", "front-end"),
    "production support": ("production support", "suporte à produção"),
    "testing": ("testing", "tests", "testes"),
    "CI/CD": (
        "CI/CD", "continuous integration", "continuous delivery",
        "integração contínua", "entrega contínua",
    ),
}

SECTION_HEADINGS = {
    "responsibilities": {
        "responsibilities", "responsibility", "responsabilidades",
        "what you will do", "atividades",
    },
    "required": {
        "requirements", "required", "mandatory requirements", "requisitos",
        "requisitos obrigatórios", "qualifications", "habilidades",
    },
    "preferred": {
        "preferred", "nice to have", "desired", "desejável", "desejáveis",
        "diferenciais", "valorizado",
    },
}

SECTION_BOUNDARIES = {
    "about the job", "descrição", "description", "pacote de benefícios",
    "benefícios", "benefits", "informações importantes", "important information",
    "por que você deve vir pra cá", "why join us",
}

JOB_TITLE_TERMS = (
    "developer", "desenvolvedor", "engenheiro de software", "software engineer",
    "data engineer", "engenheiro de dados", "data analyst", "analista de dados",
)

# Commodity skills confirm a web project but must not decide its rank.
# HTML/CSS sit with Git: a learning app that lists them alongside React
# should not outrank a featured project that matches the job's core stack.
GENERIC_PROJECT_SKILLS = {"Git", "GitHub", "HTML5", "CSS3"}
FEATURED_PROJECT_BOOST = 80

PROJECT_SIGNAL_BOOSTS = {
    "github-activity-lakehouse": (
        "Python", "Docker", "automated testing", "testes automatizados",
        "CI/CD", "continuous integration", "GitHub Actions",
    ),
    "audiobook-production-automation": (
        "Python", "API", "APIs", "backend", "back-end", "FastAPI",
    ),
}

STOP_WORDS = {
    "about", "after", "also", "and", "com", "como", "das", "dos", "for",
    "from", "have", "para", "that", "the", "this", "uma", "using", "with",
    "you", "your", "mais", "pela", "pelo", "ser", "will",
}

SUPPORT_GROUPS_BY_KEYWORD = {
    "backend": {"testing", "devops", "integrations"},
    "API integrations": {"testing", "devops", "integrations"},
    "data engineering": {"data_engineering", "data_visualization", "testing", "devops"},
    "data pipelines": {"data_engineering", "data_visualization", "testing", "devops"},
    "frontend": {"frontend", "testing", "devops"},
}
BASE_SUPPORT_GROUPS = {"languages", "backend", "databases"}

TITLE_LABELS = ("Title", "Job title", "Cargo")
COMPANY_LABELS = ("Company", "Empresa")


class JobContextError(ValueError):
    """Raised when a safe job-specific context cannot be built."""
