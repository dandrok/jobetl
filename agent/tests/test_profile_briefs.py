"""Profile brief loading with an explicit allowlist."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobetl_agent import profile_briefs


def test_load_profile_brief_rejects_unknown_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profile_briefs, "_REPO_ROOT", Path("/nonexistent"))
    with pytest.raises(ValueError, match="Unknown profile"):
        profile_briefs.load_profile_brief("../../etc/passwd")


def test_load_profile_brief_reads_mapped_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "cv-ai.md").write_text("# AI brief", encoding="utf-8")
    monkeypatch.setattr(profile_briefs, "_REPO_ROOT", tmp_path)
    assert profile_briefs.load_profile_brief("ai") == "# AI brief"


def test_load_profile_brief_raises_when_file_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(profile_briefs, "_REPO_ROOT", tmp_path)
    with pytest.raises(FileNotFoundError):
        profile_briefs.load_profile_brief("software")


def test_load_all_profile_briefs_raises_when_any_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "cv.md").write_text("SW", encoding="utf-8")
    monkeypatch.setattr(profile_briefs, "_REPO_ROOT", tmp_path)
    with pytest.raises(FileNotFoundError, match="ai"):
        profile_briefs.load_all_profile_briefs()


def test_load_all_profile_briefs_returns_every_brief(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "cv.md").write_text("SW", encoding="utf-8")
    (tmp_path / "cv-ai.md").write_text("AI", encoding="utf-8")
    monkeypatch.setattr(profile_briefs, "_REPO_ROOT", tmp_path)
    assert profile_briefs.load_all_profile_briefs() == {"software": "SW", "ai": "AI"}
