"""Langfuse tracing bootstrap for the Python agent.

Constructs the Langfuse client once per process from validated settings (fail-soft),
with a masking callback that scrubs secrets and CV brief content. Callers must flush/
shutdown in a `finally` block so short-lived CLI/cron runs ship their spans.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from jobetl_agent.config import AgentSettings
from jobetl_agent.cv.assets import load_optional_mask_texts
from jobetl_agent.profile_briefs import load_all_profile_briefs
from jobetl_agent.security import collect_secret_values, make_mask, redact_text

DEFAULT_TRACING_BASE_URL = "http://localhost:3100"


@dataclass(frozen=True)
class TracingPlan:
    enabled: bool
    base_url: str
    warning: str | None = None


def _read_secret(value: object) -> str:
    if value is None:
        return ""
    getter = getattr(value, "get_secret_value", None)
    raw = getter() if callable(getter) else str(value)
    return raw.strip()


def _display_base_url(base_url: str) -> str:
    """Render a base URL without credentials, query or fragment for status logs."""
    try:
        parts = urlsplit(base_url)
        if not parts.scheme or not parts.hostname:
            return "[configured base URL]"
        host = parts.hostname
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except ValueError:
        return "[configured base URL]"


def plan_tracing(settings: AgentSettings) -> TracingPlan:
    base_url = (settings.langfuse_base_url or DEFAULT_TRACING_BASE_URL).strip().rstrip("/")
    if not settings.langfuse_tracing:
        return TracingPlan(enabled=False, base_url=base_url)

    missing = [
        name
        for name, value in (
            ("LANGFUSE_PUBLIC_KEY", _read_secret(settings.langfuse_public_key)),
            ("LANGFUSE_SECRET_KEY", _read_secret(settings.langfuse_secret_key)),
        )
        if not value
    ]
    if missing:
        verb = "is" if len(missing) == 1 else "are"
        return TracingPlan(
            enabled=False,
            base_url=base_url,
            warning=(
                f"LANGFUSE_TRACING is set but {' and '.join(missing)} {verb} missing "
                "— tracing stays off."
            ),
        )
    return TracingPlan(enabled=True, base_url=base_url)


def start_tracing(settings: AgentSettings) -> Any | None:
    """Create the Langfuse client once when enabled; otherwise warn and return None."""
    plan = plan_tracing(settings)
    if plan.warning:
        print(f"[LANGFUSE] {plan.warning}")
    if not plan.enabled:
        return None

    secret_values: list[str] = []
    try:
        secret_values = collect_secret_values(settings)
        profile_texts = list(load_all_profile_briefs().values())
        profile_texts.extend(load_optional_mask_texts(settings.cv_assets_dir))
    except (OSError, UnicodeError) as error:
        message = redact_text(str(error), secret_values)
        print(
            "[LANGFUSE] tracing stays off because a profile or CV brief could not be loaded: "
            f"{type(error).__name__}: {message}"
        )
        return None

    try:
        from langfuse import Langfuse

        client = Langfuse(
            public_key=_read_secret(settings.langfuse_public_key),
            secret_key=_read_secret(settings.langfuse_secret_key),
            base_url=plan.base_url,
            tracing_enabled=True,
            mask=make_mask(
                secret_values=secret_values,
                profile_texts=profile_texts,
            ),
        )
    except Exception as error:  # fail-soft: a broken exporter must not abort the chat
        message = redact_text(str(error), secret_values)
        print(f"[LANGFUSE] tracing could not be armed: {type(error).__name__}: {message}")
        return None

    print(f"[LANGFUSE] tracing enabled → {_display_base_url(plan.base_url)}")
    return client


def flush_tracing(client: Any | None) -> None:
    if client is None:
        return
    try:
        client.flush()
    except Exception as error:
        print(f"[LANGFUSE] trace flush failed: {type(error).__name__}")


def shutdown_tracing(client: Any | None) -> None:
    if client is None:
        return
    try:
        client.shutdown()
    except Exception as error:
        print(f"[LANGFUSE] trace shutdown failed: {type(error).__name__}")
