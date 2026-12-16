"""Remove common private values from evaluator display text."""

import re


_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<!\w)(?:\+\s*)?(?:\(?\d{1,3}\)?[ .-]?)?\(?\d{2,3}\)?[ .-]?\d{4,5}[ .-]?\d{4}(?!\w)")
_SECRETS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:gh[pousr]_[a-z0-9_]{20,}|github_pat_[a-z0-9_]{20,}|AKIA[A-Z0-9]{16}|sk-[a-z0-9_-]{20,})\b"
    r"|\b(?:authorization\s*:\s*bearer|bearer)\s+\S+"
    r"|\b(?:passwords?|secrets?|credentials?|(?:auth[_ -]?|access[_ -]?)tokens?|api[_ -]?keys?)\s*[:=]\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
    re.IGNORECASE,
)
_NOTES = re.compile(r"\b(?:source[_ -]?notes?|internal[_ -]?notes?|private[_ -]?notes?)\s*[:=][^\r\n]*", re.IGNORECASE)


def redact_private_text(text: str) -> str:
    """Remove contact and credential patterns, e.g. 'name@example.test'."""
    text = _SECRETS.sub("[redacted]", _NOTES.sub("[redacted]", text))
    return _PHONE.sub("[redacted]", _EMAIL.sub("[redacted]", text))
