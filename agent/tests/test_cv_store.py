"""CV offer folder naming, upload stems, metadata reuse, and artifact moving."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from jobetl_agent.cv.store import (
    MAX_STEM_LEN,
    artifact_names,
    build_upload_stem,
    copy_upload_copies,
    move_artifacts_to_failed,
    prepare_offer_folder,
    slugify,
    write_metadata,
)


def test_slugify_and_upload_stem_rules() -> None:
    assert slugify("Klient Bulldogjob Sp. z o.o.") == "klient-bulldogjob-sp-z-o-o"
    assert slugify("Żółć & Co") == "zolc-co"
    assert slugify("") == "company"

    fe = build_upload_stem("Allegro", "Front-end Software Engineer 2 (React)")
    assert fe == "Patryk_Stusik_CV_Allegro_FE"
    assert len(fe) <= MAX_STEM_LEN
    assert build_upload_stem("Acme", "Senior AI Engineer").endswith("_AI")
    assert build_upload_stem("Acme", "Generative AI Engineer").endswith("_GenAI")
    assert build_upload_stem("Acme", "Node.js Backend Developer").endswith("_Node")
    long = build_upload_stem("VeryLongCompanyNameInternationalHoldings", "AI Engineer")
    assert len(long) <= MAX_STEM_LEN


def _job(external_id: str = "x1", company: str = "Acme", title: str = "AI Engineer") -> dict:
    return {"external_id": external_id, "company": company, "title": title}


def test_prepare_offer_folder_reuses_existing_external_id(tmp_path: Path) -> None:
    first = prepare_offer_folder(tmp_path, _job(), today="2026-12-22")
    assert first.folder.name == "2026-12-22-acme"
    write_metadata(first.folder, {"external_id": "x1", "upload_stem": first.upload_stem})

    again = prepare_offer_folder(tmp_path, _job(), today="2026-12-30")
    assert again.folder == first.folder
    assert again.upload_stem == first.upload_stem


def test_prepare_offer_folder_handles_same_company_collision(tmp_path: Path) -> None:
    first = prepare_offer_folder(tmp_path, _job("x1"), today="2026-12-22")
    second = prepare_offer_folder(tmp_path, _job("x2"), today="2026-12-22")
    assert first.folder.name == "2026-12-22-acme"
    assert second.folder.name == "2026-12-22-acme-2"


def test_copy_copies_and_move_failed(tmp_path: Path) -> None:
    offer = prepare_offer_folder(tmp_path, _job(), today="2026-12-22")
    (offer.folder / "cv.pdf").write_bytes(b"PDF")
    (offer.folder / "cv.docx").write_bytes(b"DOCX")
    (offer.folder / "render-check.txt").write_text("check", encoding="utf-8")
    copied = copy_upload_copies(offer)
    assert copied == [offer.upload_pdf, offer.upload_docx]
    assert (offer.folder / offer.upload_pdf).read_bytes() == b"PDF"
    assert (offer.folder / offer.upload_docx).read_bytes() == b"DOCX"

    failed = move_artifacts_to_failed(offer.folder, artifact_names(offer))
    assert (failed / "cv.pdf").read_bytes() == b"PDF"
    assert (failed / offer.upload_pdf).read_bytes() == b"PDF"
    assert not (offer.folder / "cv.pdf").exists()
    meta_path = write_metadata(offer.folder, {"external_id": "x1", "verdict": "FAIL"})
    assert json.loads(meta_path.read_text(encoding="utf-8"))["verdict"] == "FAIL"

    # Missing sources are ignored by copy helper.
    empty = prepare_offer_folder(tmp_path, _job("x3"), today="2026-12-22")
    assert copy_upload_copies(empty) == []
    shutil.rmtree(empty.folder)
