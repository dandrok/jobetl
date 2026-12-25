"""Langfuse tracing plan/start/flush behavior (fail-soft, secret-safe)."""

from __future__ import annotations

import pytest

from jobetl_agent import tracing
from jobetl_agent.config import AgentSettings
from jobetl_agent.security import REDACTED_PROFILE_BRIEF, REDACTED_SECRET


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> AgentSettings:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h:5432/db")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for key in (
        "LANGFUSE_TRACING",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_BASE_URL",
        "DEEPSEEK_API_KEY",
    ):
        if key not in env:
            monkeypatch.delenv(key, raising=False)
    return AgentSettings(_env_file=None)  # type: ignore[call-arg]


def test_plan_tracing_disabled_when_flag_off(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = tracing.plan_tracing(_settings(monkeypatch))
    assert plan.enabled is False
    assert plan.warning is None
    assert plan.base_url == "http://localhost:3100"


def test_plan_tracing_warns_when_keys_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = tracing.plan_tracing(_settings(monkeypatch, LANGFUSE_TRACING="true"))
    assert plan.enabled is False
    assert plan.warning is not None
    assert "LANGFUSE_PUBLIC_KEY" in plan.warning
    assert "LANGFUSE_SECRET_KEY" in plan.warning


def test_plan_tracing_enabled_trims_and_strips_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        monkeypatch,
        LANGFUSE_TRACING="true",
        LANGFUSE_PUBLIC_KEY="  pk-lf-test  ",
        LANGFUSE_SECRET_KEY="  sk-lf-test  ",
        LANGFUSE_BASE_URL="https://cloud.langfuse.com///",
    )
    plan = tracing.plan_tracing(settings)
    assert plan.enabled is True
    assert plan.base_url == "https://cloud.langfuse.com"
    assert plan.warning is None


def test_start_tracing_disabled_returns_none_without_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = []
    monkeypatch.setattr("langfuse.Langfuse", lambda **kwargs: created.append(kwargs))
    assert tracing.start_tracing(_settings(monkeypatch)) is None
    assert created == []


def test_start_tracing_passes_keys_and_scrubbing_mask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("langfuse.Langfuse", FakeClient)
    monkeypatch.setattr(
        tracing,
        "load_all_profile_briefs",
        lambda: {"ai": "SECRET CV BRIEF", "software": "SECRET SW BRIEF"},
    )
    monkeypatch.setattr(tracing, "load_optional_mask_texts", lambda path: ["SECRET BULLET BANK"])
    settings = _settings(
        monkeypatch,
        LANGFUSE_TRACING="true",
        LANGFUSE_PUBLIC_KEY="pk-lf-test",
        LANGFUSE_SECRET_KEY="sk-lf-test",
        LANGFUSE_BASE_URL="https://cloud.langfuse.com",
        DEEPSEEK_API_KEY="sk-deepseek",
    )
    client = tracing.start_tracing(settings)
    assert isinstance(client, FakeClient)
    assert captured["public_key"] == "pk-lf-test"
    assert captured["secret_key"] == "sk-lf-test"
    assert captured["base_url"] == "https://cloud.langfuse.com"
    assert captured["tracing_enabled"] is True

    masked = captured["mask"](
        data={
            "prompt": "SECRET CV BRIEF sk-deepseek sk-lf-test",
            "nested": ["SECRET SW BRIEF", "BANK: SECRET BULLET BANK"],
        }
    )
    assert masked["prompt"] == f"{REDACTED_PROFILE_BRIEF} {REDACTED_SECRET} {REDACTED_SECRET}"
    assert masked["nested"] == [REDACTED_PROFILE_BRIEF, f"BANK: {REDACTED_PROFILE_BRIEF}"]


def test_start_tracing_status_hides_url_credentials(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class FakeClient:
        def __init__(self, **kwargs):
            pass

    monkeypatch.setattr("langfuse.Langfuse", FakeClient)
    settings = _settings(
        monkeypatch,
        LANGFUSE_TRACING="true",
        LANGFUSE_PUBLIC_KEY="pk-lf-test",
        LANGFUSE_SECRET_KEY="sk-lf-test",
        LANGFUSE_BASE_URL="https://user:pass@langfuse.example:8443/prefix/?token=secret",
    )
    assert tracing.start_tracing(settings) is not None
    out = capsys.readouterr().out
    assert "https://langfuse.example:8443/prefix" in out
    for leaked in ("user", "pass", "token", "secret"):
        assert leaked not in out


def test_start_tracing_stays_off_when_brief_cannot_be_loaded(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created: list[dict] = []
    monkeypatch.setattr("langfuse.Langfuse", lambda **kwargs: created.append(kwargs))

    def fail() -> dict[str, str]:
        raise FileNotFoundError("Profile brief not found for 'ai': cv-ai.md")

    monkeypatch.setattr(tracing, "load_all_profile_briefs", fail)
    monkeypatch.setattr(tracing, "load_optional_mask_texts", lambda path: [])
    settings = _settings(
        monkeypatch,
        LANGFUSE_TRACING="true",
        LANGFUSE_PUBLIC_KEY="pk-lf-test",
        LANGFUSE_SECRET_KEY="sk-lf-test",
    )
    assert tracing.start_tracing(settings) is None
    assert created == []
    output = capsys.readouterr().out
    assert "tracing stays off" in output
    assert "cv-ai.md" in output


def test_start_tracing_stays_off_when_cv_asset_text_cannot_be_loaded(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created: list[dict] = []
    monkeypatch.setattr("langfuse.Langfuse", lambda **kwargs: created.append(kwargs))
    monkeypatch.setattr(tracing, "load_all_profile_briefs", lambda: {"software": "SW", "ai": "AI"})

    def fail(_path):
        raise OSError("cannot read bullet-bank.md")

    monkeypatch.setattr(tracing, "load_optional_mask_texts", fail)
    settings = _settings(
        monkeypatch,
        LANGFUSE_TRACING="true",
        LANGFUSE_PUBLIC_KEY="pk-lf-test",
        LANGFUSE_SECRET_KEY="sk-lf-test",
    )
    assert tracing.start_tracing(settings) is None
    assert created == []
    output = capsys.readouterr().out
    assert "tracing stays off" in output
    assert "bullet-bank.md" in output


def test_start_tracing_stays_off_when_cv_asset_cannot_be_decoded(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created: list[dict] = []
    monkeypatch.setattr("langfuse.Langfuse", lambda **kwargs: created.append(kwargs))
    monkeypatch.setattr(tracing, "load_all_profile_briefs", lambda: {"software": "SW", "ai": "AI"})

    def fail(_path):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(tracing, "load_optional_mask_texts", fail)
    settings = _settings(
        monkeypatch,
        LANGFUSE_TRACING="true",
        LANGFUSE_PUBLIC_KEY="pk-lf-test",
        LANGFUSE_SECRET_KEY="sk-lf-test",
    )
    assert tracing.start_tracing(settings) is None
    assert created == []
    assert "tracing stays off" in capsys.readouterr().out


def test_start_tracing_fails_soft_and_redacts_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class BrokenClient:
        def __init__(self, **kwargs):
            raise ValueError("bad key sk-deepseek sk-lf-test")

    monkeypatch.setattr("langfuse.Langfuse", BrokenClient)
    settings = _settings(
        monkeypatch,
        LANGFUSE_TRACING="true",
        LANGFUSE_PUBLIC_KEY="pk-lf-test",
        LANGFUSE_SECRET_KEY="sk-lf-test",
        DEEPSEEK_API_KEY="sk-deepseek",
    )
    assert tracing.start_tracing(settings) is None
    output = capsys.readouterr().out
    assert "sk-deepseek" not in output
    assert "sk-lf-test" not in output
    assert REDACTED_SECRET in output


def test_flush_and_shutdown_call_client_and_swallow_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    class Client:
        def flush(self) -> None:
            calls.append("flush")

        def shutdown(self) -> None:
            calls.append("shutdown")

    tracing.flush_tracing(Client())
    tracing.shutdown_tracing(Client())
    assert calls == ["flush", "shutdown"]

    class Broken:
        def flush(self) -> None:
            raise RuntimeError("down")

        def shutdown(self) -> None:
            raise RuntimeError("down")

    tracing.flush_tracing(Broken())
    tracing.shutdown_tracing(Broken())
    assert "[LANGFUSE]" in capsys.readouterr().out

    tracing.flush_tracing(None)
    tracing.shutdown_tracing(None)
