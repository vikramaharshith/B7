"""Conservative memory policies. No model, network, or Android dependencies."""
from __future__ import annotations

import re
import unicodedata
from datetime import timedelta

MAX_STORAGE_BYTES = 1_000_000_000
TTL = {1: timedelta(hours=24), 2: timedelta(days=7), 3: timedelta(days=90)}
CATEGORIES = {"interest", "project", "preference", "goal", "fact", "other", "sensitive"}
ACTIVITIES = {"active", "paused", "discontinued", "unknown"}
SENSITIVITIES = {"unknown", "non_sensitive", "sensitive"}


class MemoryErrorBase(Exception):
    """Base error; messages deliberately exclude submitted memory content."""


class PrivacyError(MemoryErrorBase):
    pass


class MemoryConflict(MemoryErrorBase):
    pass


class StorageBudgetExceeded(MemoryErrorBase):
    pass


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).replace("’", "'").casefold().split()).rstrip(".")


_CREDENTIALS = re.compile(
    r"(?<![a-z0-9])(?:api[ _-]?key|access[ _-]?token|refresh[ _-]?token|auth[ _-]?token|session[ _-]?token|password|passwd|"
    r"secret[ _-]?key|client[ _-]?secret|private[ _-]?key|credentials?|username|"
    r"pin|passcode|passphrase|otp|security answer|recovery code|seed phrase|one-time password)(?![a-z0-9])"
    r"|\b(?:token|login)\s*(?:is\b|[:=])"
    r"|\b(?:gsk_|sk-|ghp_|github_pat_|xox[baprs]-|AKIA)[A-Za-z0-9_-]{8,}"
    r"|\bBearer\s+\S+|-----BEGIN .*PRIVATE KEY-----"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|[a-z]+://[^\s/]+:[^\s/]+@",
    re.IGNORECASE,
)
_SENSITIVE = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}"
    r"|(?:\+?\d[\d ().-]{7,}\d)"
    r"|\b(?:ssn|social security|passport|bank account|credit card|debit card|routing number|"
    r"diagnos\w*|medical|medication|prescription|allerg\w*|diabet\w*|cancer|hiv|"
    r"mental health|depress\w*|bipolar|adhd|pregnan\w*|sexual\w*|religio\w*|"
    r"muslim|christian|hindu|jewish|atheist|political|democrat|republican|"
    r"home address|my address|i live at|my salary|my income|my location)\b",
    re.IGNORECASE,
)


def no_credentials(text: str) -> None:
    normalized = " ".join(unicodedata.normalize("NFKC", text).split())
    if _CREDENTIALS.search(normalized):
        raise PrivacyError("Credentials and secrets must never enter memory.")


def opaque_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,127}", value):
        raise ValueError("Use an opaque identifier starting with a letter, up to 128 characters.")
    no_credentials(value)
    return value


def check_text(text: str, category: str, *, automatic: bool, sensitivity: str,
               confirm_sensitive: bool = False, classified_fact: bool = False) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > 8000:
        raise ValueError("Memory text must contain 1 to 8,000 characters.")
    if not isinstance(category, str) or not isinstance(sensitivity, str) or category not in CATEGORIES or sensitivity not in SENSITIVITIES:
        raise ValueError("Unsupported memory category or sensitivity.")
    if type(confirm_sensitive) is not bool:
        raise ValueError("Sensitive confirmation must be a boolean from an explicit user decision.")
    if type(classified_fact) is not bool:
        raise ValueError("Automatic fact classification must be a trusted boolean.")
    text = text.strip()
    if normalize(text).strip("!?") in {"it", "that", "this", "these", "those", "them", "what i said", "what i just said"}:
        raise ValueError("Memory must include a meaningful fact, not an unresolved reference.")
    no_credentials(text)
    sensitive = category == "sensitive" or sensitivity == "sensitive" or bool(_SENSITIVE.search(" ".join(text.split())))
    allowed_category = category in {"interest", "project", "preference", "goal"} or (
        category == "fact" and classified_fact)
    if automatic and (sensitivity != "non_sensitive" or sensitive or not allowed_category):
        raise PrivacyError("Automatic memory requires a classified, non-sensitive personal assertion.")
    if sensitive and not confirm_sensitive:
        raise PrivacyError("Sensitive memory requires separate explicit user confirmation.")
    return text


def semantic_fact(text: str, category: str) -> tuple[str | None, str]:
    """Recognize only single-clause interest assertions; never use fuzzy similarity.

    Identity and polarity are separate so negations become conflicts, not duplicates.
    All other statements match only by normalized text or an explicit caller fact key.
    """
    value = normalize(text)
    if category in {"interest", "preference"}:
        positive = re.fullmatch(r"i (?:like|enjoy|love|am interested in) ([\w -]{1,100})", value)
        negative = re.fullmatch(r"i (?:dislike|hate|do not like|don't like|am no longer interested in) ([\w -]{1,100})", value)
        match = positive or negative
        if match and not re.search(r"\b(?:and|or|but|not|because|if|never|sometimes)\b", match[1]):
            return "interest:" + match[1], "positive" if positive else "negative"
    return None, value
