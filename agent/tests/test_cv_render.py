"""Renderer wrapper tests (subprocess and PDF inspection faked)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from jobetl_agent.cv import render as render_module
from jobetl_agent.cv.assets import CvAssets


def _assets(tmp_path: Path) -> CvAssets:
    script = tmp_path / "cv_md2pdf.py"
    script.write_text("# fake", encoding="utf-8")
    return CvAssets(
        base_dir=tmp_path,
        bullet_bank="B",
        master_cv="M",
        renderer_script=script,
    )


def _write_outputs(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "cv.pdf").write_bytes(b"%PDF-1.4 fake")
    (out_dir / "cv.docx").write_bytes(b"PK fake")


def test_render_passes_when_one_page_and_clean(monkeypatch, tmp_path: Path) -> None:
    out_dir = tmp_path / "offer"
    cv_md = tmp_path / "cv.md"
    cv_md.write_text("<!-- cv -->", encoding="utf-8")
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        _write_outputs(out_dir)
        return SimpleNamespace(returncode=0, stdout="wrote", stderr="")

    def fake_inspect(pdf_path, out):
        return 1, 22.5, ["https://github.com/dandrok"], "text", "", [], out / "preview-p1.png"

    monkeypatch.setattr(render_module.subprocess, "run", fake_run)
    monkeypatch.setattr(render_module, "_inspect_pdf", fake_inspect)

    result = render_module.render_cv(cv_md, out_dir, _assets(tmp_path))
    assert result.passed is True
    assert result.pages == 1
    assert result.slack == 22.5
    assert result.problems == []
    assert calls and calls[0][1].endswith("cv_md2pdf.py")
    check = (out_dir / "render-check.txt").read_text(encoding="utf-8")
    assert "verdict    : PASS" in check
    assert "pages      : 1" in check


def test_render_fails_on_two_pages(monkeypatch, tmp_path: Path) -> None:
    out_dir = tmp_path / "offer"
    cv_md = tmp_path / "cv.md"
    cv_md.write_text("<!-- cv -->", encoding="utf-8")

    def fake_run(cmd, **kwargs):
        _write_outputs(out_dir)
        return SimpleNamespace(returncode=1, stdout="pages: 2", stderr="")

    def fake_inspect(pdf_path, out):
        return (
            2,
            10.0,
            ["https://github.com/dandrok"],
            "text",
            "spilled line",
            ["pages=2 — one-page limit exceeded"],
            None,
        )

    monkeypatch.setattr(render_module.subprocess, "run", fake_run)
    monkeypatch.setattr(render_module, "_inspect_pdf", fake_inspect)

    result = render_module.render_cv(cv_md, out_dir, _assets(tmp_path))
    assert result.passed is False
    assert result.pages == 2
    assert "spilled line" in result.page2_text
    assert any("pages=2" in p for p in result.problems)
    check = (out_dir / "render-check.txt").read_text(encoding="utf-8")
    assert "verdict    : FAIL" in check


def test_render_handles_timeout_and_missing_output(monkeypatch, tmp_path: Path) -> None:
    out_dir = tmp_path / "offer"
    cv_md = tmp_path / "cv.md"
    cv_md.write_text("<!-- cv -->", encoding="utf-8")

    def timeout_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd="cmd", timeout=300)

    monkeypatch.setattr(render_module.subprocess, "run", timeout_run)
    result = render_module.render_cv(cv_md, out_dir, _assets(tmp_path), timeout=300)
    assert result.passed is False
    assert any("timed out" in p for p in result.problems)
    assert any("did not produce cv.pdf" in p for p in result.problems)


def test_render_ignores_stale_outputs_on_failure(monkeypatch, tmp_path: Path) -> None:
    out_dir = tmp_path / "offer"
    _write_outputs(out_dir)
    (out_dir / "preview-p1.png").write_bytes(b"PNG")
    (out_dir / "render-check.txt").write_text("stale PASS", encoding="utf-8")
    cv_md = tmp_path / "cv.md"
    cv_md.write_text("<!-- cv -->", encoding="utf-8")

    def failing_run(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="render exploded")

    monkeypatch.setattr(render_module.subprocess, "run", failing_run)
    result = render_module.render_cv(cv_md, out_dir, _assets(tmp_path))
    assert result.passed is False
    assert result.pdf_path is None
    assert result.docx_path is None
    assert any("render exploded" in p for p in result.problems)
    assert not (out_dir / "preview-p1.png").exists()
