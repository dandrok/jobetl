"""Secret collection, redaction, and Langfuse masking helpers."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from jobetl_agent.config import AgentSettings

REDACTED_SECRET = "[REDACTED_SECRET]"
REDACTED_PROFILE_BRIEF = "[REDACTED_PROFILE_BRIEF]"


def _secret_value(value: object) -> str:
    if value is None:
        return ""
    getter = getattr(value, "get_secret_value", None)
    raw = getter() if callable(getter) else str(value)
    return raw.strip()


def collect_secret_values(settings: AgentSettings) -> list[str]:
    """Return secret strings from settings, longest first for safe substring redaction."""
    candidates: list[str] = []
    for value in (
        settings.deepseek_api_key,
        settings.langfuse_secret_key,
        settings.database_url,
    ):
        text = _secret_value(value)
        if text:
            candidates.append(text)
    database_url = _secret_value(settings.database_url)
    if database_url:
        try:
            parts = urlsplit(database_url)
            if parts.password:
                candidates.append(unquote(parts.password))
            for query_password in parse_qs(parts.query).get("password", []):
                if query_password.strip():
                    candidates.append(query_password)
        except ValueError:
            # Malformed URL: the full value above is still redacted.
            pass
    return sorted({item for item in candidates if item}, key=len, reverse=True)


def redact_text(text: str, secret_values: list[str]) -> str:
    result = text
    for secret in sorted((s for s in secret_values if s), key=len, reverse=True):
        result = result.replace(secret, REDACTED_SECRET)
    return result


def make_mask(*, secret_values: list[str], profile_texts: list[str]):
    """Build a Langfuse mask callback that scrubs secrets and CV brief content."""
    secrets = sorted({s for s in secret_values if s}, key=len, reverse=True)
    profiles = sorted({p for p in profile_texts if p}, key=len, reverse=True)

    def _scrub(value: Any) -> Any:
        if isinstance(value, str):
            result = value
            # Profiles first: a secret occurring inside a brief must not break the
            # full-brief match and leave the rest of the CV exposed.
            for profile in profiles:
                result = result.replace(profile, REDACTED_PROFILE_BRIEF)
            for secret in secrets:
                result = result.replace(secret, REDACTED_SECRET)
            return result
        if isinstance(value, dict):
            return {key: _scrub(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [_scrub(item) for item in value]
        return value

    def mask(*, data: Any, **_: Any) -> Any:
        return _scrub(data)

    return mask


def safe_error_message(error: BaseException, secret_values: list[str]) -> str:
    return redact_text(f"{type(error).__name__}: {error}", secret_values)
