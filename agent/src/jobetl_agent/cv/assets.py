"""Load and validate the Hermes CV source assets (bullet bank, master CV, renderer)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ASSET_FILES = {
    "bullet_bank": "bullet-bank.md",
    "master_cv": "master-cv.md",
    "renderer_script": "cv_md2pdf.py",
}
SENSITIVE_ASSET_FILES = ("bullet-bank.md", "master-cv.md")


class CvAssetError(RuntimeError):
    """Raised when the required CV assets are missing or unreadable."""


@dataclass(frozen=True)
class CvAssets:
    base_dir: Path
    bullet_bank: str
    master_cv: str
    renderer_script: Path

    def mask_texts(self) -> list[str]:
        return [text for text in (self.bullet_bank, self.master_cv) if text]


def load_cv_assets(base_dir: Path) -> CvAssets:
    """Load every required CV asset; raise CvAssetError with a clear list if any is missing."""
    base = Path(base_dir)
    missing = [filename for filename in ASSET_FILES.values() if not (base / filename).is_file()]
    if missing:
        raise CvAssetError(
            f"CV assets missing in {base}: {', '.join(missing)}. "
            "Copy the Hermes cv-base files into that directory."
        )
    try:
        bullet_bank = (base / ASSET_FILES["bullet_bank"]).read_text(encoding="utf-8")
        master_cv = (base / ASSET_FILES["master_cv"]).read_text(encoding="utf-8")
    except OSError as error:
        raise CvAssetError(f"Could not read CV assets in {base}: {error}") from error
    return CvAssets(
        base_dir=base,
        bullet_bank=bullet_bank,
        master_cv=master_cv,
        renderer_script=base / ASSET_FILES["renderer_script"],
    )


def load_optional_mask_texts(base_dir: Path) -> list[str]:
    """Read sensitive CV asset texts that exist (used by tracing masks).

    Missing files are skipped (the CV tool cannot load them either). An existing but
    unreadable file raises OSError so tracing can stay off rather than leak it later.
    """
    base = Path(base_dir)
    texts: list[str] = []
    for filename in SENSITIVE_ASSET_FILES:
        path = base / filename
        if path.exists():
            texts.append(path.read_text(encoding="utf-8"))
    return texts
