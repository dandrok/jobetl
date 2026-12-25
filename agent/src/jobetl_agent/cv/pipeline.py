"""Orchestrate drafting, rendering, verification, and artifact storage for a tailored CV."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from typing import Any

from langchain_deepseek import ChatDeepSeek
from langgraph.config import get_stream_writer

from jobetl_agent.config import AgentSettings, get_database_url, require_deepseek_api_key
from jobetl_agent.cv.assets import CvAssetError, load_cv_assets
from jobetl_agent.cv.draft import draft_cv
from jobetl_agent.cv.render import RenderResult, render_cv
from jobetl_agent.cv.store import (
    OfferFolder,
    artifact_names,
    copy_upload_copies,
    prepare_offer_folder,
    write_metadata,
)
from jobetl_agent.cv.verify import VerifyResult, verify_folder
from jobetl_agent.jobs_repository import get_job

MAX_ATTEMPTS = 2
_INFLIGHT_LOCK = Lock()
_INFLIGHT_IDS: set[str] = set()


@dataclass
class CvAttempt:
    attempt: int
    passed: bool
    pages: int | None
    slack: float | None
    problems: list[str]


@dataclass
class CvResult:
    ok: bool
    verdict: str
    external_id: str
    message: str
    folder: str | None = None
    upload_files: list[str] = field(default_factory=list)
    pages: int | None = None
    slack: float | None = None
    attempts: list[CvAttempt] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _fail(
    external_id: str,
    message: str,
    *,
    verdict: str = "FAIL",
    folder: str | None = None,
    problems: list[str] | None = None,
    attempts: list[CvAttempt] | None = None,
    pages: int | None = None,
    slack: float | None = None,
) -> CvResult:
    return CvResult(
        ok=False,
        verdict=verdict,
        external_id=external_id,
        message=message,
        folder=folder,
        problems=problems or [],
        attempts=attempts or [],
        pages=pages,
        slack=slack,
    )


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _feedback(render: RenderResult, verify: VerifyResult) -> str:
    lines: list[str] = []
    if render.pages != 1:
        lines.append(f"The render is {render.pages} pages (must be exactly 1).")
    if render.page2_text:
        lines.append(f"Page 2 spill text: {render.page2_text[:600]}")
    if render.slack is not None:
        lines.append(
            f"Page 1 slack: {render.slack:.1f} pt (target 10–30 pt on one page; "
            "trim bullets/skills if too tight)."
        )
    if render.problems:
        lines.append("Render problems:\n- " + "\n- ".join(render.problems))
    if verify.problems:
        lines.append("Verify problems:\n- " + "\n- ".join(verify.problems))
    return "\n".join(lines) or "The previous draft did not pass verification."


def _metadata(
    job: dict[str, Any],
    offer: OfferFolder,
    *,
    settings: AgentSettings,
    attempts: list[CvAttempt],
    passed: bool,
    pages: int | None,
    slack: float | None,
    problems: list[str],
    failed_dir: Path | None = None,
) -> dict[str, Any]:
    upload_files: list[str] = []
    if passed:
        upload_files = [offer.upload_pdf, offer.upload_docx]
    data: dict[str, Any] = {
        "external_id": job.get("external_id"),
        "title": job.get("title"),
        "company": job.get("company"),
        "profile": job.get("profile"),
        "source": job.get("source"),
        "url": job.get("url"),
        "match_score": job.get("match_score"),
        "generated_at": datetime.now(UTC).isoformat(),
        "model": settings.agent_model,
        "attempts": [asdict(attempt) for attempt in attempts],
        "pages": pages,
        "slack": slack,
        "verdict": "PASS" if passed else "FAIL",
        "upload_stem": offer.upload_stem,
        "upload_files": upload_files,
        "problems": problems,
        "folder": str(offer.folder),
    }
    if failed_dir is not None:
        data["failed_dir"] = str(failed_dir)
    return data


def _emit_status(message: str) -> None:
    try:
        writer = get_stream_writer()
    except Exception:
        return
    if callable(writer):
        writer({"status": message})


def _is_stopped(stop_event: Event | None) -> bool:
    return stop_event is not None and stop_event.is_set()


def _has_prior_passing_cv(folder: Path) -> bool:
    path = folder / "metadata.json"
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return False
    return isinstance(data, dict) and data.get("verdict") == "PASS"


def _move_staged_artifacts(stage_dir: Path, target_dir: Path, names: list[str]) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        source = stage_dir / name
        if source.is_file():
            source.replace(target_dir / name)
    check_path = target_dir / "render-check.txt"
    if check_path.is_file():
        text = check_path.read_text(encoding="utf-8")
        text = text.replace(str(stage_dir.resolve()), str(target_dir.resolve())).replace(
            str(stage_dir), str(target_dir)
        )
        check_path.write_text(text, encoding="utf-8")


def create_tailored_cv(
    settings: AgentSettings,
    external_id: str,
    *,
    model: Any | None = None,
    today: str | None = None,
    terms: list[str] | None = None,
    stop_event: Event | None = None,
) -> CvResult:
    """Draft, render, verify, and store one tailored CV for a stored job."""
    external_id = external_id.strip()
    if not external_id:
        return _fail(external_id, "external_id is required", verdict="ERROR")

    with _INFLIGHT_LOCK:
        if external_id in _INFLIGHT_IDS:
            return _fail(
                external_id,
                f"CV generation is already running for {external_id}.",
                verdict="ERROR",
            )
        _INFLIGHT_IDS.add(external_id)

    try:
        job = get_job(get_database_url(settings), external_id)
        if job is None:
            return _fail(external_id, f"Job not found: {external_id}", verdict="ERROR")
        if not str(job.get("offer_markdown") or "").strip():
            return _fail(
                external_id,
                "Job has no stored offer_markdown; cannot tailor a CV without the listing text.",
                verdict="ERROR",
            )

        try:
            assets = load_cv_assets(settings.cv_assets_dir)
        except CvAssetError as error:
            return _fail(external_id, str(error), verdict="ERROR")

        if _is_stopped(stop_event):
            return _fail(
                external_id, "CV generation cancelled.", problems=["cancelled by operator"]
            )

        if model is None:
            model = ChatDeepSeek(
                model=settings.agent_model,
                api_key=require_deepseek_api_key(settings),
                temperature=0.2,
                timeout=120.0,
                max_retries=2,
            )

        offer = prepare_offer_folder(settings.cv_output_dir, job, today=today)
        prior_pass = _has_prior_passing_cv(offer.folder)

        attempts: list[CvAttempt] = []
        previous_markdown: str | None = None
        feedback: str | None = None
        last_problems: list[str] = []
        cancelled = False

        with TemporaryDirectory(dir=offer.folder, prefix=".staging-") as tmp_dir:
            stage_dir = Path(tmp_dir)
            staged_offer = OfferFolder(
                folder=stage_dir,
                upload_stem=offer.upload_stem,
                upload_pdf=offer.upload_pdf,
                upload_docx=offer.upload_docx,
            )

            for attempt_number in range(1, MAX_ATTEMPTS + 1):
                if _is_stopped(stop_event):
                    cancelled = True
                    break
                _emit_status(f"drafting CV (attempt {attempt_number}/{MAX_ATTEMPTS})…")
                try:
                    markdown = draft_cv(
                        job,
                        assets,
                        model=model,
                        settings=settings,
                        previous_markdown=previous_markdown,
                        feedback=feedback,
                    )
                except Exception as error:  # model/network/validation errors trigger a retry
                    problem = f"draft failed: {type(error).__name__}: {error}"
                    attempts.append(
                        CvAttempt(
                            attempt=attempt_number,
                            passed=False,
                            pages=None,
                            slack=None,
                            problems=[problem],
                        )
                    )
                    last_problems = [problem]
                    feedback = f"{problem}\nReturn a complete valid cv.md only."
                    previous_markdown = None
                    continue

                cv_md_path = stage_dir / "cv.md"
                cv_md_path.write_text(markdown, encoding="utf-8")
                previous_markdown = markdown

                if _is_stopped(stop_event):
                    cancelled = True
                    break
                _emit_status(f"rendering CV PDF/DOCX (attempt {attempt_number}/{MAX_ATTEMPTS})…")
                render = render_cv(cv_md_path, stage_dir, assets)
                if render.pdf_path is not None and render.docx_path is not None:
                    copy_upload_copies(staged_offer)
                    _emit_status(f"verifying CV (attempt {attempt_number}/{MAX_ATTEMPTS})…")
                    try:
                        verify = verify_folder(stage_dir, terms=terms or [])
                    except Exception as error:  # malformed PDF stays inside retry loop
                        verify = VerifyResult(
                            False,
                            [f"verify failed: {type(error).__name__}: {error}"],
                            [],
                        )
                else:
                    verify = VerifyResult(False, ["render failed; verification skipped"], [])

                problems = _dedupe([*render.problems, *verify.problems])
                passed = render.passed and verify.passed
                attempts.append(
                    CvAttempt(
                        attempt=attempt_number,
                        passed=passed,
                        pages=render.pages,
                        slack=render.slack,
                        problems=problems,
                    )
                )
                last_problems = problems
                if _is_stopped(stop_event):
                    cancelled = True
                    break
                if passed:
                    break
                feedback = _feedback(render, verify)
                if attempt_number < MAX_ATTEMPTS:
                    _emit_status(f"retrying CV draft after attempt {attempt_number}…")

            passed = not cancelled and bool(attempts and attempts[-1].passed)
            pages = attempts[-1].pages if attempts else None
            slack = attempts[-1].slack if attempts else None

            if passed:
                _move_staged_artifacts(stage_dir, offer.folder, artifact_names(staged_offer))
                failed_dir = offer.folder / "failed"
                if failed_dir.is_dir():
                    shutil.rmtree(failed_dir)
                write_metadata(
                    offer.folder,
                    _metadata(
                        job,
                        offer,
                        settings=settings,
                        attempts=attempts,
                        passed=True,
                        pages=pages,
                        slack=slack,
                        problems=[],
                    ),
                )
                return CvResult(
                    ok=True,
                    verdict="PASS",
                    external_id=external_id,
                    message=(
                        f"CV generated and verified (1 page, claim checks passed). "
                        f"Upload file: {offer.upload_pdf}"
                    ),
                    folder=str(offer.folder),
                    upload_files=[offer.upload_pdf, offer.upload_docx],
                    pages=pages,
                    slack=slack,
                    attempts=attempts,
                    problems=[],
                )

            if cancelled:
                last_problems = _dedupe([*last_problems, "cancelled by operator"])
            failed_dir = offer.folder / "failed"
            _move_staged_artifacts(stage_dir, failed_dir, artifact_names(staged_offer))
            failed_meta = _metadata(
                job,
                offer,
                settings=settings,
                attempts=attempts,
                passed=False,
                pages=pages,
                slack=slack,
                problems=last_problems,
                failed_dir=failed_dir,
            )
            write_metadata(failed_dir if prior_pass else offer.folder, failed_meta)
            failure_message = (
                "CV generation cancelled; see failed/ for any partial artifacts."
                if cancelled
                else f"CV failed verification after {len(attempts)} attempt(s); "
                "see failed/ for artifacts."
            )
            return _fail(
                external_id,
                failure_message,
                folder=str(offer.folder),
                problems=last_problems,
                attempts=attempts,
                pages=pages,
                slack=slack,
            )
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT_IDS.discard(external_id)
