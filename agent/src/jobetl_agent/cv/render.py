"""Render tailored cv.md via the Hermes markdown->docx->pdf renderer and check the PDF."""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from jobetl_agent.cv.assets import CvAssets

MARGIN_PT = 28.35  # ~10 mm bottom margin used by the renderer


@dataclass
class RenderResult:
    passed: bool
    pages: int
    slack: float | None
    links: list[str]
    page2_text: str
    pdf_path: Path | None
    docx_path: Path | None
    preview_path: Path | None
    check_text: str
    problems: list[str]


def _inspect_pdf(
    pdf_path: Path, out_dir: Path
) -> tuple[int, float | None, list[str], str, str, list[str], Path | None]:
    import pymupdf

    problems: list[str] = []
    preview_path: Path | None = None
    doc = pymupdf.open(str(pdf_path))
    try:
        pages = doc.page_count
        page = doc[0] if pages > 0 else None
        text = page.get_text() if page is not None else ""
        links = [link.get("uri") for link in page.get_links() if link.get("uri")] if page else []
        page2_text = doc[1].get_text().strip()[:600] if pages > 1 else ""
        slack: float | None = None
        if page is not None:
            bottom = max((block[3] for block in page.get_text("blocks")), default=0)
            usable_bottom = page.rect.height - MARGIN_PT
            slack = usable_bottom - bottom
            preview_path = out_dir / "preview-p1.png"
            page.get_pixmap(dpi=120).save(str(preview_path))
        if pages != 1:
            problems.append(f"pages={pages} — one-page limit exceeded")
        if not links:
            problems.append("no hyperlinks resolved in the PDF")
        if "→" in text:
            problems.append("literal arrow in rendered text — rewrite as / or words")
        if re.search(r"(?i)\bresponsible for\b", text):
            problems.append("'Responsible for' phrasing — rewrite with a verb")
    finally:
        doc.close()
    return pages, slack, links, text, page2_text, problems, preview_path


def render_cv(
    cv_md_path: Path,
    out_dir: Path,
    assets: CvAssets,
    *,
    timeout: int = 300,
) -> RenderResult:
    """Run the renderer script on cv.md and return measured page/layout results."""
    cv_md_path = Path(cv_md_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = out_dir / "cv.pdf"
    docx_path = out_dir / "cv.docx"
    for stale in (pdf_path, docx_path, out_dir / "preview-p1.png", out_dir / "render-check.txt"):
        stale.unlink(missing_ok=True)

    problems: list[str] = []
    renderer_stdout = ""
    renderer_stderr = ""
    cmd = [
        sys.executable,
        str(assets.renderer_script),
        str(cv_md_path),
        "--out-dir",
        str(out_dir),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        renderer_stdout = (proc.stdout or "").strip()
        renderer_stderr = (proc.stderr or "").strip()
        if proc.returncode != 0 and not pdf_path.is_file():
            problems.append(
                f"renderer exited with code {proc.returncode}: "
                f"{renderer_stderr or renderer_stdout or 'no output'}"
            )
    except subprocess.TimeoutExpired:
        problems.append(f"renderer timed out after {timeout}s")
    except OSError as error:
        problems.append(f"renderer could not start: {error}")

    if not pdf_path.is_file():
        problems.append("renderer did not produce cv.pdf")
    if not docx_path.is_file():
        problems.append("renderer did not produce cv.docx")

    pages = 0
    slack: float | None = None
    links: list[str] = []
    page2_text = ""
    preview_path: Path | None = None
    if pdf_path.is_file():
        try:
            pages, slack, links, _text, page2_text, pdf_problems, preview_path = _inspect_pdf(
                pdf_path, out_dir
            )
            problems.extend(pdf_problems)
        except Exception as error:  # malformed PDF or missing pymupdf
            problems.append(f"pdf inspection failed: {type(error).__name__}: {error}")

    passed = pdf_path.is_file() and docx_path.is_file() and pages == 1 and not problems

    report_lines = [
        "== render check ==",
        f"cv.md      : {cv_md_path.resolve()}",
    ]
    if pdf_path.is_file():
        report_lines.append(
            f"cv.pdf     : {pdf_path.resolve()}  ({pdf_path.stat().st_size // 1024} KB)"
        )
    if docx_path.is_file():
        report_lines.append(f"cv.docx    : {docx_path.resolve()}")
    report_lines += [
        f"pages      : {pages}",
        f"slack      : {slack:.1f} pt" if slack is not None else "slack      : n/a",
        f"links      : {len(links)} -> {', '.join(links[:6]) or 'none'}",
        f"page 2 text: {page2_text if page2_text else 'none'}",
        f"png        : {preview_path.resolve() if preview_path else 'none'}",
        f"verdict    : {'PASS' if passed else 'FAIL'}",
    ]
    for problem in problems:
        report_lines.append(f"  ! {problem}")
    if not passed and (renderer_stderr or renderer_stdout):
        report_lines.append("--- renderer output ---")
        report_lines.append(renderer_stdout[:1500])
        if renderer_stderr:
            report_lines.append(renderer_stderr[:1500])
    check_text = "\n".join(report_lines)
    (out_dir / "render-check.txt").write_text(check_text + "\n", encoding="utf-8")

    return RenderResult(
        passed=passed,
        pages=pages,
        slack=slack,
        links=links,
        page2_text=page2_text,
        pdf_path=pdf_path if pdf_path.is_file() else None,
        docx_path=docx_path if docx_path.is_file() else None,
        preview_path=preview_path,
        check_text=check_text,
        problems=problems,
    )
