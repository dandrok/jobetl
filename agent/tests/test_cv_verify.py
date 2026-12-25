"""CV folder verification checks using real tiny PDFs generated with PyMuPDF."""

from __future__ import annotations

import shutil
from pathlib import Path

import pymupdf

from jobetl_agent.cv.verify import verify_folder

VALID_MD = """<!-- cv
name: PATRYK STUSIK
tagline: Software Engineer — AI
contact: Warsaw  ·  [github.com/dandrok](https://github.com/dandrok)
base_pt: 9.7
-->

# PATRYK STUSIK — Acme, AI Engineer

## PROFILE

Engineer.

## EXPERIENCE

### The Stepstone Group — Software Engineer | 2021 – 2026
*Two-sided marketplace.*

- **Delivered** work.

## PROJECTS

### jobetl — pipeline · [github.com/dandrok/jobetl](https://github.com/dandrok/jobetl) | 2026

- **Built** it.

## TECHNICAL SKILLS

- **AI:** LLM APIs.
"""


def _pdf(path: Path, text: str = "PATRYK STUSIK\nEngineer") -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()


def _make_folder(root: Path, folder_name: str = "2026-12-22-acme", md: str = VALID_MD) -> Path:
    folder = root / folder_name
    folder.mkdir(parents=True)
    (folder / "cv.md").write_text(md, encoding="utf-8")
    _pdf(folder / "cv.pdf")
    (folder / "cv.docx").write_bytes(b"DOCX-BYTES")
    (folder / "render-check.txt").write_text("verdict : PASS\n", encoding="utf-8")
    shutil.copyfile(folder / "cv.pdf", folder / "Patryk_Stusik_CV_Acme_AI.pdf")
    shutil.copyfile(folder / "cv.docx", folder / "Patryk_Stusik_CV_Acme_AI.docx")
    return folder


def test_verify_passes_clean_folder(tmp_path: Path) -> None:
    result = verify_folder(_make_folder(tmp_path))
    assert result.passed is True, result.problems
    assert result.problems == []


def test_verify_detects_missing_named_copy_and_mismatch(tmp_path: Path) -> None:
    folder = _make_folder(tmp_path)
    (folder / "Patryk_Stusik_CV_Acme_AI.pdf").unlink()
    result = verify_folder(folder)
    assert result.passed is False
    assert any("no Patryk_Stusik_CV_" in p for p in result.problems)

    folder2 = _make_folder(tmp_path, "2026-12-22-other")
    (folder2 / "Patryk_Stusik_CV_Acme_AI.pdf").write_bytes(b"different")
    result2 = verify_folder(folder2)
    assert any("differs from cv.pdf" in p for p in result2.problems)


def test_verify_detects_template_and_typography_damage(tmp_path: Path) -> None:
    bad_md = VALID_MD.replace("base_pt: 9.7", "base_pt: 9.5") + "\nA → B `code`\n"
    result = verify_folder(_make_folder(tmp_path, md=bad_md))
    assert result.passed is False
    joined = "\n".join(result.problems)
    assert "base_pt 9.5" in joined
    assert "arrow" in joined
    assert "backtick" in joined


def test_verify_claim_sweep_terms_note_vs_strict(tmp_path: Path) -> None:
    folder = _make_folder(tmp_path)
    md = VALID_MD.replace("- **AI:** LLM APIs.", "- **AI:** LLM APIs and Kubernetes.")
    (folder / "cv.md").write_text(md, encoding="utf-8")
    loose = verify_folder(folder, terms=["Kubernetes"])
    assert loose.passed is True
    assert any("Kubernetes" in note for note in loose.notes)
    strict = verify_folder(folder, terms=["Kubernetes"], strict=True)
    assert strict.passed is False
    assert any("Kubernetes" in p for p in strict.problems)


def test_verify_detects_long_upload_filename(tmp_path: Path) -> None:
    folder = _make_folder(tmp_path)
    long_stem = "Patryk_Stusik_CV_" + "A" * 30 + "_AI"
    shutil.copyfile(folder / "cv.pdf", folder / f"{long_stem}.pdf")
    shutil.copyfile(folder / "cv.docx", folder / f"{long_stem}.docx")
    (folder / "Patryk_Stusik_CV_Acme_AI.pdf").unlink()
    (folder / "Patryk_Stusik_CV_Acme_AI.docx").unlink()
    result = verify_folder(folder)
    assert any("chars — upload forms cap" in p for p in result.problems)


def test_verify_omits_cv_excerpts_from_problems(tmp_path: Path) -> None:
    folder = _make_folder(tmp_path)
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((50, 72), "UNIQUE_COLLISION_LEFT")
    p1.insert_text((80, 72), "UNIQUE_COLLISION_RIGHT")
    p1.insert_text((585, 100), "UNIQUE_MARGIN_TEXT")
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((72, 72), "UNIQUE_PAGE2_SPILL")
    doc.save(str(folder / "cv.pdf"))
    doc.close()
    shutil.copyfile(folder / "cv.pdf", folder / "Patryk_Stusik_CV_Acme_AI.pdf")

    result = verify_folder(folder)
    assert result.passed is False
    joined = "\n".join(result.problems)
    assert "pages=2" in joined
    assert "collided spans" in joined
    assert "past the right margin" in joined
    for secret in (
        "UNIQUE_COLLISION_LEFT",
        "UNIQUE_COLLISION_RIGHT",
        "UNIQUE_MARGIN_TEXT",
        "UNIQUE_PAGE2_SPILL",
    ):
        assert secret not in joined


def test_verify_claim_sweep_handles_punctuation_terms_without_subword_false_positives(
    tmp_path: Path,
) -> None:
    md_hit = VALID_MD.replace("- **AI:** LLM APIs.", "- **AI:** C++, C#, and XC++.")
    folder_hit = _make_folder(tmp_path, "2026-12-22-cpp", md=md_hit)
    res = verify_folder(folder_hit, terms=["C++", "C#"], strict=True)
    assert res.passed is False
    assert any("disallowed term 'C++'" in p for p in res.problems)
    assert any("disallowed term 'C#'" in p for p in res.problems)

    md_miss = VALID_MD.replace("- **AI:** LLM APIs.", "- **AI:** XC++ only.")
    folder_miss = _make_folder(tmp_path, "2026-12-22-xcpp", md=md_miss)
    res_miss = verify_folder(folder_miss, terms=["C++"], strict=True)
    assert res_miss.passed is True
