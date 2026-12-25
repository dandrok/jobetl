"""CV assets validation and tracing-mask text discovery."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobetl_agent.cv.assets import CvAssetError, load_cv_assets, load_optional_mask_texts


def _make_assets(root: Path) -> Path:
    (root / "bullet-bank.md").write_text("BANK SECRET", encoding="utf-8")
    (root / "master-cv.md").write_text("MASTER CV SECRET", encoding="utf-8")
    (root / "cv_md2pdf.py").write_text("# renderer", encoding="utf-8")
    return root


def test_load_cv_assets_reads_required_files(tmp_path: Path) -> None:
    assets = load_cv_assets(_make_assets(tmp_path))
    assert assets.bullet_bank == "BANK SECRET"
    assert assets.master_cv == "MASTER CV SECRET"
    assert assets.renderer_script == tmp_path / "cv_md2pdf.py"
    assert assets.mask_texts() == ["BANK SECRET", "MASTER CV SECRET"]


def test_load_cv_assets_missing_files_raise_clear_error(tmp_path: Path) -> None:
    (tmp_path / "bullet-bank.md").write_text("BANK", encoding="utf-8")
    with pytest.raises(CvAssetError, match="master-cv.md"):
        load_cv_assets(tmp_path)


def test_load_optional_mask_texts_reads_existing_and_skips_missing(tmp_path: Path) -> None:
    (tmp_path / "bullet-bank.md").write_text("BANK", encoding="utf-8")
    assert load_optional_mask_texts(tmp_path) == ["BANK"]
    assert load_optional_mask_texts(tmp_path / "does-not-exist") == []


def test_load_optional_mask_texts_propagates_unreadable_file(tmp_path: Path) -> None:
    (tmp_path / "master-cv.md").mkdir()  # exists but is a directory -> read raises OSError
    with pytest.raises(OSError):
        load_optional_mask_texts(tmp_path)
