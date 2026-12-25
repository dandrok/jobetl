"""Security helpers: secret collection, redaction, and Langfuse masking."""

from __future__ import annotations

import json

import pytest
from pydantic import BaseModel, ValidationError

from jobetl_agent.config import AgentSettings, get_database_url
from jobetl_agent.security import (
    REDACTED_PROFILE_BRIEF,
    REDACTED_SECRET,
    collect_secret_values,
    make_mask,
    redact_text,
    safe_error_message,
)


def _settings(monkeypatch: pytest.MonkeyPatch, db_url: str = "postgres://u:dbpass@h:5432/db"):
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-langfuse")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    return AgentSettings(_env_file=None)  # type: ignore[call-arg]


def test_settings_repr_hides_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch)
    text = repr(settings)
    assert "dbpass" not in text
    assert "sk-deepseek" not in text
    assert "sk-langfuse" not in text


def test_settings_validation_errors_hide_raw_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h/db")
    monkeypatch.setenv("LANGFUSE_TRACING", "raw-secret-boolean-value")
    with pytest.raises(ValidationError) as exc_info:
        AgentSettings(_env_file=None)  # type: ignore[call-arg]
    message = str(exc_info.value)
    assert "raw-secret-boolean-value" not in message
    assert "postgres://u:pw@h/db" not in message


def test_get_database_url_strips_secret_value(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, db_url="  postgres://u:pw@127.0.0.1:5432/jobetl_test  ")
    assert get_database_url(settings) == "postgres://u:pw@127.0.0.1:5432/jobetl_test"


def test_cv_dirs_resolve_relative_to_repo_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h/db")
    monkeypatch.setenv("CV_ASSETS_DIR", "data/cv-base")
    monkeypatch.setenv("CV_OUTPUT_DIR", "data/cv-offers")
    settings = AgentSettings(_env_file=None)  # type: ignore[call-arg]
    assert settings.cv_assets_dir.is_absolute()
    assert settings.cv_assets_dir.name == "cv-base"
    assert settings.cv_output_dir.is_absolute()
    assert settings.cv_output_dir.name == "cv-offers"


def test_agent_model_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    settings = _settings(monkeypatch)
    assert settings.agent_model == "deepseek-flash"

    monkeypatch.setenv("AGENT_MODEL", "deepseek-chat")
    assert _settings(monkeypatch).agent_model == "deepseek-chat"


def test_collect_secret_values_includes_keys_db_url_and_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch, db_url="postgres://user:s%40cret@h:5432/db")
    secrets = collect_secret_values(settings)
    assert "sk-deepseek" in secrets
    assert "sk-langfuse" in secrets
    assert "postgres://user:s%40cret@h:5432/db" in secrets
    assert "s@cret" in secrets


def test_collect_secret_values_includes_query_password(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, db_url="postgres://user@h:5432/db?password=query-secret")
    secrets = collect_secret_values(settings)
    assert "query-secret" in secrets
    assert "query-secret" not in redact_text("query-secret", secrets)


def test_collect_secret_values_tolerates_malformed_url(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, db_url="postgres://u:pw@[broken/db")
    secrets = collect_secret_values(settings)
    assert "postgres://u:pw@[broken/db" in secrets


def test_make_mask_scrubs_pydantic_model_payloads() -> None:
    class Payload(BaseModel):
        text: str
        nested: dict[str, str]

    mask = make_mask(secret_values=["sk-test"], profile_texts=["SECRET CV"])
    masked = mask(
        data=Payload(
            text="uses sk-test",
            nested={"prompt": "CV is SECRET CV and sk-test"},
        )
    )
    assert masked == {
        "text": f"uses {REDACTED_SECRET}",
        "nested": {"prompt": f"CV is {REDACTED_PROFILE_BRIEF} and {REDACTED_SECRET}"},
    }


def test_make_mask_scrubs_json_escaped_brief() -> None:
    brief = 'Name: Alice\nRole: "engineer"\\path'
    mask = make_mask(secret_values=["sk-test"], profile_texts=[brief])
    serialized = json.dumps({"profile": "ai", "brief": brief})
    masked = mask(data=serialized)
    assert REDACTED_PROFILE_BRIEF in masked
    assert "Alice" not in masked
    assert "engineer" not in masked


def test_make_mask_scrubs_brief_even_when_it_contains_a_secret() -> None:
    mask = make_mask(secret_values=["engineer"], profile_texts=["Name: Alice\nRole: engineer"])
    masked = mask(data={"prompt": "Name: Alice\nRole: engineer and engineer"})
    assert masked == {"prompt": f"{REDACTED_PROFILE_BRIEF} and {REDACTED_SECRET}"}


def test_collect_secret_values_skips_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h:5432/db")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    settings = AgentSettings(_env_file=None)  # type: ignore[call-arg]
    secrets = collect_secret_values(settings)
    assert secrets == ["postgres://u:pw@h:5432/db", "pw"]


def test_redact_text_replaces_all_occurrences() -> None:
    result = redact_text("key=sk-test url=postgres://u:pw@h/db", ["sk-test", "pw"])
    assert result == f"key={REDACTED_SECRET} url=postgres://u:{REDACTED_SECRET}@h/db"


def test_make_mask_scrubs_nested_data_and_serializes() -> None:
    mask = make_mask(secret_values=["sk-test"], profile_texts=["FULL CV TEXT"])
    payload = {
        "messages": [
            {"content": "prompt with FULL CV TEXT and sk-test"},
            ["nested sk-test"],
        ],
        "count": 2,
        "flag": None,
    }
    masked = mask(data=payload)
    assert masked == {
        "messages": [
            {"content": f"prompt with {REDACTED_PROFILE_BRIEF} and {REDACTED_SECRET}"},
            [f"nested {REDACTED_SECRET}"],
        ],
        "count": 2,
        "flag": None,
    }
    json.dumps(masked)


def test_safe_error_message_redacts_secret() -> None:
    message = safe_error_message(ValueError("bad sk-test header"), ["sk-test"])
    assert message == f"ValueError: bad {REDACTED_SECRET} header"
