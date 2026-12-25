"""CV draft prompt construction, cleaning, and validation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jobetl_agent.cv.assets import CvAssets
from jobetl_agent.cv.draft import (
    CvDraftError,
    build_draft_messages,
    clean_cv_markdown,
    draft_cv,
    validate_cv_markdown,
)

VALID_MD = """<!-- cv
name: PATRYK STUSIK
tagline: Software Engineer — AI Automation
contact: Warsaw  ·  [github.com/dandrok](https://github.com/dandrok)
base_pt: 9.7
-->

# PATRYK STUSIK — Acme, AI Engineer

## PROFILE

**Built** things.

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


def _assets(tmp_path: Path) -> CvAssets:
    return CvAssets(
        base_dir=tmp_path,
        bullet_bank="BANK RULES",
        master_cv="MASTER SHAPE",
        renderer_script=tmp_path / "cv_md2pdf.py",
    )


def _job() -> dict:
    return {
        "external_id": "x1",
        "title": "AI Engineer",
        "company": "Acme",
        "source": "justjoinit",
        "profile": "ai",
        "match_score": 0.9,
        "match_reason": "strong fit",
        "summary": "LLM role",
        "offer_markdown": "Build agents with TypeScript and Python.",
    }


def test_build_messages_contains_bank_master_job_and_feedback(tmp_path: Path) -> None:
    messages = build_draft_messages(
        _job(),
        _assets(tmp_path),
        previous_markdown="OLD DRAFT",
        feedback="pages=2 — trim",
    )
    assert len(messages) == 2
    text = str(messages[1].content)
    assert "BANK RULES" in text
    assert "MASTER SHAPE" in text
    assert "Build agents with TypeScript and Python." in text
    assert "TITLE: AI Engineer" in text
    assert "OLD DRAFT" in text
    assert "pages=2 — trim" in text


def test_clean_cv_markdown_strips_fences_and_leading_commentary() -> None:
    raw = "Here is the CV:\n```markdown\n" + VALID_MD + "\n```\n"
    cleaned = clean_cv_markdown(raw)
    assert cleaned.startswith("<!-- cv")
    assert "```" not in cleaned
    assert "Here is the CV" not in cleaned


def test_validate_accepts_valid_and_rejects_contract_breaks() -> None:
    validate_cv_markdown(VALID_MD)
    with pytest.raises(CvDraftError, match="arrow"):
        validate_cv_markdown(VALID_MD + "\nA → B\n")
    with pytest.raises(CvDraftError, match="backticks"):
        validate_cv_markdown(VALID_MD + "\n`code`\n")
    with pytest.raises(CvDraftError, match="base_pt"):
        validate_cv_markdown(VALID_MD.replace("base_pt: 9.7", "base_pt: 9.5"))
    with pytest.raises(CvDraftError, match="base_pt"):
        validate_cv_markdown(VALID_MD.replace("base_pt: 9.7", "base_pt: 9.75"))
    with pytest.raises(CvDraftError, match="availability"):
        validate_cv_markdown(VALID_MD.replace("base_pt: 9.7", "base_pt: 9.7\navailability: now"))
    with pytest.raises(CvDraftError, match="missing section"):
        validate_cv_markdown(VALID_MD.replace("## PROJECTS", "## OTHER"))
    with pytest.raises(CvDraftError, match="missing section ## PROJECTS"):
        validate_cv_markdown(VALID_MD.replace("## PROJECTS", "## PROJECTS EXTRA"))
    with pytest.raises(CvDraftError, match="exact order"):
        validate_cv_markdown(
            VALID_MD.replace("## EXPERIENCE", "## TMP")
            .replace("## PROJECTS", "## EXPERIENCE")
            .replace("## TMP", "## PROJECTS")
        )
    with pytest.raises(CvDraftError, match="exact order"):
        validate_cv_markdown(VALID_MD + "\n## EXPERIENCE\n### Fake Co — Lead | 2020 – 2021\n- x\n")
    with pytest.raises(CvDraftError, match="EXPERIENCE"):
        validate_cv_markdown(
            VALID_MD.replace("2021 – 2026", "2020 – 2026"),
            master_cv=VALID_MD,
        )
    with pytest.raises(CvDraftError, match="name metadata"):
        validate_cv_markdown(
            VALID_MD.replace("name: PATRYK STUSIK", "name: OTHER NAME"),
            master_cv=VALID_MD,
        )
    with pytest.raises(CvDraftError, match="contact metadata"):
        validate_cv_markdown(
            VALID_MD.replace(
                "Warsaw  ·  [github.com/dandrok](https://github.com/dandrok)",
                "Krakow",
            ),
            master_cv=VALID_MD,
        )
    # Changing tagline is explicitly allowed while name and contact remain locked.
    validate_cv_markdown(
        VALID_MD.replace("tagline: Software Engineer — AI Automation", "tagline: Staff AI"),
        master_cv=VALID_MD,
    )


def test_draft_cv_uses_injected_model(tmp_path: Path) -> None:
    class FakeModel:
        def __init__(self) -> None:
            self.messages = None
            self.kwargs = None

        def invoke(self, messages, **kwargs):
            self.messages = messages
            self.kwargs = kwargs
            return SimpleNamespace(content=VALID_MD)

    model = FakeModel()
    result = draft_cv(_job(), _assets(tmp_path), model=model)
    assert result == VALID_MD
    assert model.messages is not None
    assert "BANK RULES" in str(model.messages[1].content)
    # Inner CV prompt/output must not inherit tracing callbacks (unmasked CV content).
    assert model.kwargs["config"]["callbacks"] == []
