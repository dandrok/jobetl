"""CV pipeline orchestration tests with faked draft/render/verify collaborators."""

from __future__ import annotations

import json
from pathlib import Path
from threading import Event

import pytest

from jobetl_agent.config import AgentSettings
from jobetl_agent.cv import pipeline as cv_pipeline
from jobetl_agent.cv.assets import CvAssetError, CvAssets
from jobetl_agent.cv.render import RenderResult
from jobetl_agent.cv.verify import VerifyResult

VALID_MD = """<!-- cv
name: PATRYK STUSIK
tagline: Software Engineer — AI
contact: Warsaw
base_pt: 9.7
-->
# PATRYK STUSIK — Acme, AI Engineer
## PROFILE
x
## EXPERIENCE
### Acme — Engineer | 2021 – 2026
*c*
- x
## PROJECTS
### repo
- x
## TECHNICAL SKILLS
- **AI:** x
"""


def _settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AgentSettings:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h/db")
    monkeypatch.setenv("CV_OUTPUT_DIR", str(tmp_path / "offers"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    return AgentSettings(_env_file=None)  # type: ignore[call-arg]


def _job() -> dict:
    return {
        "external_id": "job-1",
        "title": "AI Engineer",
        "company": "Acme",
        "profile": "ai",
        "source": "justjoinit",
        "url": "https://example.test/job-1",
        "match_score": 0.9,
        "offer_markdown": "Build LLM agents.",
    }


def _assets(tmp_path: Path) -> CvAssets:
    return CvAssets(
        base_dir=tmp_path,
        bullet_bank="BANK",
        master_cv="MASTER",
        renderer_script=tmp_path / "cv_md2pdf.py",
    )


def _render_result(folder: Path, *, pages: int = 1, passed: bool = True) -> RenderResult:
    (folder / "cv.pdf").write_bytes(b"PDF")
    (folder / "cv.docx").write_bytes(b"DOCX")
    (folder / "render-check.txt").write_text(
        f"cv.md : {(folder / 'cv.md').resolve()}\n", encoding="utf-8"
    )
    problems = [] if passed else [f"pages={pages} — one-page limit exceeded"]
    return RenderResult(
        passed=passed,
        pages=pages,
        slack=20.0 if passed else 5.0,
        links=["https://github.com/dandrok"] if passed else [],
        page2_text="" if passed else "spilled line",
        pdf_path=folder / "cv.pdf",
        docx_path=folder / "cv.docx",
        preview_path=None,
        check_text="check",
        problems=problems,
    )


def test_pipeline_happy_path_writes_verified_artifacts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    calls: list[dict] = []
    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(
        cv_pipeline,
        "draft_cv",
        lambda job, assets, **kwargs: calls.append(kwargs) or VALID_MD,
    )
    monkeypatch.setattr(
        cv_pipeline,
        "render_cv",
        lambda cv_md_path, folder, assets: _render_result(folder, passed=True),
    )
    monkeypatch.setattr(
        cv_pipeline, "verify_folder", lambda folder, terms=None: VerifyResult(True, [], [])
    )

    result = cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
    assert result.ok is True
    assert result.verdict == "PASS"
    assert result.upload_files == ["Patryk_Stusik_CV_Acme_AI.pdf", "Patryk_Stusik_CV_Acme_AI.docx"]
    folder = Path(result.folder)
    assert folder.name == "2026-12-22-acme"
    for name in (
        "cv.md",
        "cv.pdf",
        "cv.docx",
        "render-check.txt",
        "metadata.json",
        "Patryk_Stusik_CV_Acme_AI.pdf",
        "Patryk_Stusik_CV_Acme_AI.docx",
    ):
        assert (folder / name).is_file(), name
    metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["verdict"] == "PASS"
    assert metadata["attempts"][0]["passed"] is True
    assert calls[0]["feedback"] is None
    check_text = (folder / "render-check.txt").read_text(encoding="utf-8")
    assert ".staging-" not in check_text
    assert str(folder.resolve()) in check_text


def test_pipeline_retries_after_page_overflow_and_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    drafts: list[dict] = []
    renders = {"n": 0}

    def fake_draft(job, assets, **kwargs):
        drafts.append(kwargs)
        return VALID_MD

    def fake_render(cv_md_path, folder, assets):
        renders["n"] += 1
        return (
            _render_result(folder, pages=2, passed=False)
            if renders["n"] == 1
            else _render_result(folder, pages=1, passed=True)
        )

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", fake_draft)
    monkeypatch.setattr(cv_pipeline, "render_cv", fake_render)
    monkeypatch.setattr(
        cv_pipeline, "verify_folder", lambda folder, terms=None: VerifyResult(True, [], [])
    )

    result = cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
    assert result.ok is True
    assert len(result.attempts) == 2
    assert result.attempts[0].passed is False
    assert result.attempts[1].passed is True
    assert drafts[0]["feedback"] is None
    assert "2 pages" in drafts[1]["feedback"]
    assert "spilled line" in drafts[1]["feedback"]
    assert drafts[1]["previous_markdown"] == VALID_MD


def test_pipeline_fails_after_attempts_and_moves_artifacts_to_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", lambda job, assets, **kwargs: VALID_MD)
    monkeypatch.setattr(
        cv_pipeline,
        "render_cv",
        lambda cv_md_path, folder, assets: _render_result(folder, pages=2, passed=False),
    )
    monkeypatch.setattr(
        cv_pipeline,
        "verify_folder",
        lambda folder, terms=None: VerifyResult(False, ["pages=2"], []),
    )

    result = cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
    assert result.ok is False
    assert result.verdict == "FAIL"
    assert len(result.attempts) == 2
    folder = Path(result.folder)
    assert (folder / "metadata.json").is_file()
    assert (folder / "failed" / "cv.md").is_file()
    assert (folder / "failed" / "cv.pdf").is_file()
    assert not (folder / "cv.pdf").exists()
    metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["verdict"] == "FAIL"
    assert metadata["failed_dir"].endswith("/failed")
    failed_check = (folder / "failed" / "render-check.txt").read_text(encoding="utf-8")
    assert ".staging-" not in failed_check
    assert str((folder / "failed").resolve()) in failed_check


def test_pipeline_domain_failures(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _settings(monkeypatch, tmp_path)

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: None)
    missing = cv_pipeline.create_tailored_cv(settings, "nope", model=object())
    assert missing.ok is False and missing.verdict == "ERROR"

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: {**_job(), "offer_markdown": " "})
    no_md = cv_pipeline.create_tailored_cv(settings, "job-1", model=object())
    assert no_md.ok is False and "offer_markdown" in no_md.message

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())

    def missing_assets(path):
        raise CvAssetError("CV assets missing")

    monkeypatch.setattr(cv_pipeline, "load_cv_assets", missing_assets)
    bad_assets = cv_pipeline.create_tailored_cv(settings, "job-1", model=object())
    assert bad_assets.ok is False and "CV assets missing" in bad_assets.message


def test_pipeline_retries_after_draft_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    calls = {"n": 0}

    def flaky_draft(job, assets, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("bad output")
        return VALID_MD

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", flaky_draft)
    monkeypatch.setattr(
        cv_pipeline,
        "render_cv",
        lambda cv_md_path, folder, assets: _render_result(folder, passed=True),
    )
    monkeypatch.setattr(
        cv_pipeline, "verify_folder", lambda folder, terms=None: VerifyResult(True, [], [])
    )

    result = cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
    assert result.ok is True
    assert len(result.attempts) == 2
    assert "draft failed" in result.attempts[0].problems[0]


def test_pipeline_emits_status_and_respects_stop_event(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    statuses: list[dict] = []
    stop_event = Event()
    render_calls = 0

    def fake_draft(job, assets, **kwargs):
        stop_event.set()
        return VALID_MD

    def fake_render(cv_md_path, folder, assets):
        nonlocal render_calls
        render_calls += 1
        return _render_result(folder, passed=True)

    monkeypatch.setattr(cv_pipeline, "get_stream_writer", lambda: statuses.append)
    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", fake_draft)
    monkeypatch.setattr(cv_pipeline, "render_cv", fake_render)

    result = cv_pipeline.create_tailored_cv(
        settings, "job-1", model=object(), today="2026-12-22", stop_event=stop_event
    )
    assert result.ok is False
    assert result.verdict == "FAIL"
    assert render_calls == 0
    assert statuses == [{"status": "drafting CV (attempt 1/2)…"}]
    assert "cancelled by operator" in result.problems
    folder = Path(result.folder)
    assert (folder / "failed" / "cv.md").is_file()
    assert not (folder / "cv.md").exists()


def test_pipeline_configures_deepseek_timeout_and_retries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    captured: dict = {}

    class FakeChatDeepSeek:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(cv_pipeline, "ChatDeepSeek", FakeChatDeepSeek)
    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", lambda job, assets, **kwargs: VALID_MD)
    monkeypatch.setattr(
        cv_pipeline,
        "render_cv",
        lambda cv_md_path, folder, assets: _render_result(folder, passed=True),
    )
    monkeypatch.setattr(
        cv_pipeline, "verify_folder", lambda folder, terms=None: VerifyResult(True, [], [])
    )

    result = cv_pipeline.create_tailored_cv(settings, "job-1", today="2026-12-22")
    assert result.ok is True
    assert captured["timeout"] == 120.0
    assert captured["max_retries"] == 2
    assert captured["temperature"] == 0.2


def test_pipeline_stops_before_finalizing_if_cancelled_during_render(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    stop_event = Event()

    def cancelling_render(cv_md_path, folder, assets):
        stop_event.set()
        return _render_result(folder, passed=True)

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", lambda job, assets, **kwargs: VALID_MD)
    monkeypatch.setattr(cv_pipeline, "render_cv", cancelling_render)
    monkeypatch.setattr(
        cv_pipeline, "verify_folder", lambda folder, terms=None: VerifyResult(True, [], [])
    )

    result = cv_pipeline.create_tailored_cv(
        settings, "job-1", model=object(), today="2026-12-22", stop_event=stop_event
    )
    assert result.ok is False
    assert result.verdict == "FAIL"
    assert "cancelled by operator" in result.problems
    folder = Path(result.folder)
    assert not (folder / "Patryk_Stusik_CV_Acme_AI.pdf").exists()
    assert (folder / "failed" / "cv.pdf").is_file()


def test_pipeline_handles_verify_exception_and_retries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    calls = {"n": 0}

    def flaky_verify(folder, terms=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("corrupted pdf")
        return VerifyResult(True, [], [])

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", lambda job, assets, **kwargs: VALID_MD)
    monkeypatch.setattr(
        cv_pipeline,
        "render_cv",
        lambda cv_md_path, folder, assets: _render_result(folder, passed=True),
    )
    monkeypatch.setattr(cv_pipeline, "verify_folder", flaky_verify)

    result = cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
    assert result.ok is True
    assert len(result.attempts) == 2
    assert "verify failed: RuntimeError: corrupted pdf" in result.attempts[0].problems


def test_pipeline_missing_deepseek_key_leaves_no_orphan_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:pw@h/db")
    monkeypatch.setenv("CV_OUTPUT_DIR", str(tmp_path / "offers"))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    settings = AgentSettings(_env_file=None)  # type: ignore[call-arg]

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))

    with pytest.raises(ValueError, match="DEEPSEEK_API_KEY"):
        cv_pipeline.create_tailored_cv(settings, "job-1", today="2026-12-22")
    assert not (tmp_path / "offers").exists()


def test_pipeline_failed_rerun_preserves_prior_passing_artifacts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _settings(monkeypatch, tmp_path)
    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", lambda job, assets, **kwargs: VALID_MD)
    monkeypatch.setattr(
        cv_pipeline,
        "render_cv",
        lambda cv_md_path, folder, assets: _render_result(folder, passed=True),
    )
    monkeypatch.setattr(
        cv_pipeline, "verify_folder", lambda folder, terms=None: VerifyResult(True, [], [])
    )

    first = cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
    assert first.ok is True
    folder = Path(first.folder)
    (folder / "cv.pdf").write_bytes(b"ORIGINAL-PASS-PDF")
    (folder / "Patryk_Stusik_CV_Acme_AI.pdf").write_bytes(b"ORIGINAL-PASS-PDF")

    monkeypatch.setattr(
        cv_pipeline,
        "render_cv",
        lambda cv_md_path, folder, assets: _render_result(folder, pages=2, passed=False),
    )
    monkeypatch.setattr(
        cv_pipeline,
        "verify_folder",
        lambda folder, terms=None: VerifyResult(False, ["pages=2"], []),
    )

    rerun = cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
    assert rerun.ok is False
    assert (folder / "cv.pdf").read_bytes() == b"ORIGINAL-PASS-PDF"
    assert (folder / "Patryk_Stusik_CV_Acme_AI.pdf").read_bytes() == b"ORIGINAL-PASS-PDF"
    assert json.loads((folder / "metadata.json").read_text(encoding="utf-8"))["verdict"] == "PASS"
    assert (folder / "failed" / "cv.pdf").is_file()
    assert (
        json.loads((folder / "failed" / "metadata.json").read_text(encoding="utf-8"))["verdict"]
        == "FAIL"
    )


def test_pipeline_rejects_concurrent_call_for_same_external_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from threading import Thread

    settings = _settings(monkeypatch, tmp_path)
    entered = Event()
    release = Event()
    results: list[cv_pipeline.CvResult] = []

    def slow_draft(job, assets, **kwargs):
        entered.set()
        release.wait(5)
        return VALID_MD

    monkeypatch.setattr(cv_pipeline, "get_job", lambda url, ext: _job())
    monkeypatch.setattr(cv_pipeline, "load_cv_assets", lambda path: _assets(tmp_path))
    monkeypatch.setattr(cv_pipeline, "draft_cv", slow_draft)
    monkeypatch.setattr(
        cv_pipeline,
        "render_cv",
        lambda cv_md_path, folder, assets: _render_result(folder, passed=True),
    )
    monkeypatch.setattr(
        cv_pipeline, "verify_folder", lambda folder, terms=None: VerifyResult(True, [], [])
    )

    t1 = Thread(
        target=lambda: results.append(
            cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
        )
    )
    t1.start()
    assert entered.wait(2)
    second = cv_pipeline.create_tailored_cv(settings, "job-1", model=object(), today="2026-12-22")
    release.set()
    t1.join(timeout=5)

    assert second.ok is False
    assert second.verdict == "ERROR"
    assert "already running" in second.message
    assert len(results) == 1 and results[0].ok is True
