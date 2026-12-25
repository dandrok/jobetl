"""Post-render verification for tailored CV folders (ported from Hermes verify_cv.py).

Adapted for the agent v1 artifact set: cv.md/cv.pdf/cv.docx/render-check.txt plus the
upload-named PDF/DOCX copies (no offer.md/tailoring.md/preview requirement).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from jobetl_agent.cv.store import FILENAME_CAP, UPLOAD_PREFIX

MASTER_BASE_PT = 9.7
EDGE_TOLERANCE = 20.0
ARTEFACTS = ("cv.md", "cv.pdf", "cv.docx", "render-check.txt")

ALWAYS = (
    (r"\u2192", "literal arrow (renders blank under Carlito)"),
    (r"`", "backtick (no inline-code span; prints with the ticks)"),
    (r"available immediately", "availability prose"),
    (r"available from", "availability prose"),
    (r"availability:", "availability line"),
    (r"notice period", "availability prose"),
    (r"responsible for", "'responsible for' phrasing"),
)


@dataclass
class VerifyResult:
    passed: bool
    problems: list[str]
    notes: list[str]


def _same_bytes(a: Path, b: Path) -> bool:
    if a.stat().st_size != b.stat().st_size:
        return False
    return a.read_bytes() == b.read_bytes()


def _load_pdf(path: Path):
    import pymupdf

    return pymupdf.open(str(path))


def verify_folder(
    folder: Path,
    *,
    terms: list[str] | None = None,
    strict: bool = False,
) -> VerifyResult:
    """Audit a rendered CV folder; returns structured problems/notes and pass flag."""
    folder = Path(folder)
    problems: list[str] = []
    notes: list[str] = []
    md_path = folder / "cv.md"
    pdf_path = folder / "cv.pdf"
    docx_path = folder / "cv.docx"

    for name in ARTEFACTS:
        if not (folder / name).is_file():
            problems.append(f"missing artefact: {name}")
    if not md_path.is_file() or not pdf_path.is_file():
        return VerifyResult(False, problems or ["cv.md or cv.pdf absent"], notes)

    md = md_path.read_text(encoding="utf-8")

    # --- template drift ---
    match = re.search(r"^base_pt:\s*([0-9.]+)", md, re.M)
    if not match:
        problems.append("no base_pt in the metadata block")
    elif abs(float(match.group(1)) - MASTER_BASE_PT) > 1e-6:
        problems.append(f"base_pt {match.group(1)} — the master's {MASTER_BASE_PT} is the ceiling")
    if "availability:" in md.lower():
        problems.append("availability: metadata line present")

    roles = len(re.findall(r"^### ", md, re.M))
    subtitles = len(re.findall(r"^\*.*\*$", md, re.M))
    if subtitles != roles:
        notes.append(
            f"### headings {roles} vs italic lines {subtitles} — projects have no subtitle, "
            "so this only balances when every ### line is an experience role"
        )

    # --- typography and phrasing, markdown + PDF text layer ---
    pdf = _load_pdf(pdf_path)
    try:
        pages = pdf.page_count
        text = pdf[0].get_text() if pages > 0 else ""
        if pages != 1:
            tail = pdf[1].get_text().strip()[:300] if pages > 1 else ""
            problems.append(f"pages={pages} (one-page limit exceeded)")
            if tail:
                notes.append(f"page 2 spill excerpt: {tail!r}")
        if "\u2192" in text:
            problems.append("literal arrow reached the PDF")
        for pattern, why in ALWAYS:
            for src, label in ((md, "md"), (text, "pdf")):
                if re.search(pattern, src, re.I):
                    problems.append(f"{label}: {why}")
                    break

        # --- column damage: measure spans ---
        if pages > 0:
            page = pdf[0]
            width = page.rect.width
            rows: dict[int, list[tuple[float, float, str]]] = {}
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        rows.setdefault(round(span["bbox"][1]), []).append(
                            (round(span["bbox"][0], 1), round(span["bbox"][2], 1), span["text"])
                        )
            for y, spans in rows.items():
                spans.sort()
                for _left, right, _txt in spans:
                    if right > width - EDGE_TOLERANCE:
                        problems.append(f"span past the right margin at y={y}")
                for a, b in zip(spans, spans[1:], strict=False):
                    if b[0] < a[1] - 0.5:
                        problems.append(
                            f"collided spans at y={y} — the entry line ate the date column"
                        )
    finally:
        pdf.close()

    # --- claim sweep: ad-named tools the bank does not carry ---
    for raw in terms or []:
        pattern = raw if raw.startswith("\\b") else rf"(?<!\w){re.escape(raw)}(?!\w)"
        for src, label in ((md, "md"), (text, "pdf")):
            for hit in re.finditer(pattern, src, re.I):
                context = src[max(0, hit.start() - 45) : hit.end() + 35].replace("\n", " ")
                notes.append(f"term '{raw}' in {label}: …{context}…")
                if strict:
                    problems.append(f"disallowed term '{raw}' in {label}")

    # --- named copies: upload copies must match the fresh render ---
    copies = [name for name in os.listdir(folder) if name.startswith(UPLOAD_PREFIX)]
    if not copies or not any(name.endswith(".pdf") for name in copies):
        problems.append(
            f"no {UPLOAD_PREFIX}<Company>_<Tech>.pdf copy — a folder full of cv.pdf "
            "is not uploadable"
        )
    for name in copies:
        path = folder / name
        if len(name) > FILENAME_CAP:
            problems.append(f"{name} is {len(name)} chars — upload forms cap at {FILENAME_CAP}")
        stem, ext = os.path.splitext(name)
        source = {"pdf": pdf_path, "docx": docx_path}.get(ext.lstrip("."))
        if source is None:
            continue
        if not source.is_file():
            problems.append(f"no cv{ext} to compare {name} against")
        elif not _same_bytes(path, source):
            problems.append(f"{name} differs from cv{ext} — re-copy after the last render")
        if ext == ".pdf" and not (folder / f"{stem}.docx").is_file():
            problems.append(f"{stem}.docx missing beside {name}")

    return VerifyResult(not problems, problems, notes)
