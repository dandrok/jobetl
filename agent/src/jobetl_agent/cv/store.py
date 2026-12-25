"""Offer folder layout, safe slugs, upload copy names, and metadata helpers."""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

UPLOAD_PREFIX = "Patryk_Stusik_CV_"
FILENAME_CAP = 50
MAX_STEM_LEN = 45  # leaves room for ".docx" (5 chars) under FILENAME_CAP
ARTIFACT_NAMES = (
    "cv.md",
    "cv.pdf",
    "cv.docx",
    "render-check.txt",
    "preview-p1.png",
)


@dataclass(frozen=True)
class OfferFolder:
    folder: Path
    upload_stem: str
    upload_pdf: str
    upload_docx: str


def slugify(value: str) -> str:
    transliterated = (value or "").replace("ł", "l").replace("Ł", "L")
    normalized = unicodedata.normalize("NFKD", transliterated).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized).strip("-").lower()
    return slug or "company"


def _company_token(company: str) -> str:
    token = "".join(ch for ch in (company or "") if ch.isalnum())
    if not token:
        return "Company"
    return token[:1].upper() + token[1:]


def infer_tech(title: str) -> str:
    tokens = set(re.findall(r"[a-z0-9+#]+", (title or "").lower()))
    if "genai" in tokens or "generative" in tokens:
        return "GenAI"
    if tokens & {"ai", "llm", "ml", "agent", "agents"}:
        return "AI"
    if tokens & {"frontend", "front", "react"}:
        return "FE"
    if tokens & {"node", "nodejs"}:
        return "Node"
    if tokens & {"data", "etl", "bi"}:
        return "Data"
    if tokens & {"security", "appsec"}:
        return "Sec"
    return "FS"


def build_upload_stem(company: str, title: str) -> str:
    tech = infer_tech(title)
    suffix = f"_{tech}"
    company_token = _company_token(company)
    max_company = MAX_STEM_LEN - len(UPLOAD_PREFIX) - len(suffix)
    if max_company < 2:
        max_company = 2
    company_token = company_token[:max_company]
    return f"{UPLOAD_PREFIX}{company_token}{suffix}"


def _read_metadata(folder: Path) -> dict[str, Any] | None:
    path = folder / "metadata.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def find_existing_offer_folder(output_root: Path, external_id: str) -> tuple[Path, str] | None:
    if not output_root.is_dir():
        return None
    for child in sorted(output_root.iterdir()):
        if not child.is_dir():
            continue
        metadata = _read_metadata(child)
        if metadata and metadata.get("external_id") == external_id:
            stem = metadata.get("upload_stem")
            if not isinstance(stem, str) or not stem:
                stem = build_upload_stem(
                    str(metadata.get("company") or ""), str(metadata.get("title") or "")
                )
            return child, stem
    return None


def prepare_offer_folder(
    output_root: Path,
    job: dict[str, Any],
    *,
    today: str | None = None,
) -> OfferFolder:
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    external_id = str(job.get("external_id") or "")
    existing = find_existing_offer_folder(output_root, external_id)
    if existing is not None:
        folder, stem = existing
    else:
        day = today or date.today().isoformat()
        base = f"{day}-{slugify(str(job.get('company') or ''))}"
        folder = output_root / base
        suffix = 2
        while folder.exists():
            folder = output_root / f"{base}-{suffix}"
            suffix += 1
        folder.mkdir(parents=True)
        stem = build_upload_stem(str(job.get("company") or ""), str(job.get("title") or ""))
    return OfferFolder(
        folder=folder,
        upload_stem=stem,
        upload_pdf=f"{stem}.pdf",
        upload_docx=f"{stem}.docx",
    )


def write_metadata(folder: Path, metadata: dict[str, Any]) -> Path:
    path = Path(folder) / "metadata.json"
    path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    return path


def copy_upload_copies(offer: OfferFolder) -> list[str]:
    copied: list[str] = []
    pdf_src = offer.folder / "cv.pdf"
    docx_src = offer.folder / "cv.docx"
    if pdf_src.is_file():
        shutil.copyfile(pdf_src, offer.folder / offer.upload_pdf)
        copied.append(offer.upload_pdf)
    if docx_src.is_file():
        shutil.copyfile(docx_src, offer.folder / offer.upload_docx)
        copied.append(offer.upload_docx)
    return copied


def artifact_names(offer: OfferFolder) -> list[str]:
    return [*ARTIFACT_NAMES, offer.upload_pdf, offer.upload_docx]


def move_artifacts_to_failed(folder: Path, names: list[str]) -> Path:
    folder = Path(folder)
    failed_dir = folder / "failed"
    failed_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        source = folder / name
        if source.is_file():
            target = failed_dir / name
            source.replace(target)
    return failed_dir
