"""Prompt construction and LLM drafting for a tailored one-page CV."""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_deepseek import ChatDeepSeek

from jobetl_agent.config import AgentSettings, require_deepseek_api_key
from jobetl_agent.cv.assets import CvAssets

REQUIRED_SECTIONS = ("## PROFILE", "## EXPERIENCE", "## PROJECTS", "## TECHNICAL SKILLS")


class CvDraftError(RuntimeError):
    """Raised when the model output is not a usable cv.md draft."""


SYSTEM_PROMPT = """\
You tailor Patryk Stusik's one-page CV to one job offer. The bullet bank and master CV
are the ONLY source of truth. Return only the final cv.md markdown, no commentary and no
code fences.

HARD FACT RULES (bullet bank is the ceiling)
- Never invent or inflate employers, titles, dates, numbers, tools, user counts, adoption,
  degrees, certifications or ownership. If a claim is not in the bullet bank, it stays out.
- Copy metadata block fields (name/contact) and every EXPERIENCE employer/title/date line
  verbatim from the master CV. Wording, ordering and emphasis of bullets are free.
- Respect every "never claim" / depth qualification in the bullet bank (e.g. prototype,
  personal, course labs, brief exposure). Never upgrade depth words.
- Never word a gap as experience. The CV answers only what is true.
- Always English, even for Polish ads (quoted Polish tech terms are fine).
- No `availability:` metadata line. No EDUCATION section. No arrows (`→`), no backticks (`),
  no inline code, never link jobetl.thedotfile.com or other password-gated URLs.
- Only `**bold**` inline, `[text](https://...)` links, `## SECTION`, `### Employer — Role | dates`,
  `*italic subtitle*`, and `- bullet` are valid markdown syntax.

INFLATION TRAPS TO AVOID
- Never stretch the total years into a domain: write "six years of commercial experience
  (2019 – 2026), the most recent of them on ..." — never "six years in AI/LLM/security" or
  "four years of AI". Never quantify a sub-span.
- Copy every number with its exact unit ("4,600+ postings processed", not "postings a day";
  "around ten tools", never "a dozen").
- Keep depth qualifiers in the same phrase (prototype, personal, course labs, brief
  exposure, hands-on) and never upgrade them.
- Do not borrow the ad's stronger vocabulary for a weaker bank fact (e.g. "built" stays the
  bank's verb, not "architected"; "reviewed code" is not "improved team standards").
- Never add comma-list items or bracket qualifiers not in the bank (licences, model families,
  cloud services). Python stays scoped to applications/tooling/personal tools, not commercial.
- Never claim production RAG retrieval internals, production multi-agent orchestration,
  Kubernetes, or anything on a "never claim" row.

MARKDOWN CONTRACT
- Start with the master's `<!-- cv ... -->` block, with `base_pt: 9.7` kept exactly, update
  `tagline:` to the target role in the posting's words, and keep the contact line from master.
- Next: `# PATRYK STUSIK — <Company>, <Role>` (ignored by the renderer).
- Required sections in order: `## PROFILE`, `## EXPERIENCE`, `## PROJECTS`, `## TECHNICAL SKILLS`.
- Entry line: `### Employer — Role | 2021 – 2026` (employer first, em dash before role,
  dates right).
- Each experience entry has one `*italic context subtitle*` followed by `- bullets`
  (bold lead-in allowed).
- Projects: 2–3 public repos from the bullet bank's repo table, most relevant first, with the repo
  link exactly as recorded; 1–2 bullets each. Never add stars/traction/adoption.
- Technical skills: grouped bullets with the ad's must-have groups first; keep the education tail
  line format from the master. Drop groups unrelated to the ad.

TAILORING PLAYBOOK
1. Archetype: A frontend/React, B AI/LLM automation, C data/ETL/BI, D security/AppSec,
   E backend/Node. Lead with the archetype that owns the first 3 must-haves; use the product domain
   for the second voice when it adds a real differentiator.
2. Mirror the posting's exact noun phrases for skills/evidence that are true (ATS keywords).
3. PROFILE: 4–5 lines; open with the total experience and dates ("six years of commercial
   experience (2019 – 2026), the most recent of them on ...") and restate the posting's core
   problem with the must-have technologies; stay grounded in bank facts.
4. EXPERIENCE: reorder bullets so must-have evidence leads each role; keep only truthful,
   relevant bank bullets; trim low-value material.
5. FIT ONE PAGE: the master is already near one page. Aim for a tight one-page page: PROFILE
   ~4–5 lines, Stepstone ~5–6 bullets, freelance ~1–2 bullets, Promitel ~1 bullet, 2–3 projects
   with compact bullets, lean skills groups. Cut words/bullets, never truth, dates or links.
   Do not change base_pt below 9.7.
6. Use exact numbers and their units from the bank; never turn a total into a rate.
"""


def _job_header(job: dict[str, Any]) -> str:
    lines = [
        f"TITLE: {job.get('title') or ''}",
        f"COMPANY: {job.get('company') or ''}",
        f"SOURCE: {job.get('source') or ''}",
        f"PROFILE: {job.get('profile') or ''}",
        f"SCORE: {job.get('match_score')}",
    ]
    if job.get("match_reason"):
        lines.append(f"MATCH REASON: {job['match_reason']}")
    if job.get("summary"):
        lines.append(f"SUMMARY: {job['summary']}")
    return "\n".join(lines)


def build_draft_messages(
    job: dict[str, Any],
    assets: CvAssets,
    *,
    previous_markdown: str | None = None,
    feedback: str | None = None,
) -> list[SystemMessage | HumanMessage]:
    bank = assets.bullet_bank
    master = assets.master_cv
    job_text = (job.get("offer_markdown") or "").strip()
    parts = [
        f"{_job_header(job)}",
        "",
        "=== JOB OFFER MARKDOWN ===",
        job_text,
        "",
        "=== BULLET BANK (allowed claims ceiling) ===",
        bank,
        "",
        "=== MASTER CV (shape + locked header/experience lines) ===",
        master,
    ]
    if previous_markdown is not None:
        parts += [
            "",
            "=== PREVIOUS DRAFT (did not pass verification) ===",
            previous_markdown,
        ]
    if feedback:
        parts += [
            "",
            "=== RENDER / VERIFY FEEDBACK TO FIX ===",
            feedback,
            "",
            "Rewrite the complete cv.md now, fixing every listed problem while preserving truth. "
            "Return only the markdown.",
        ]
    else:
        parts.append("\nWrite the tailored cv.md now. Return only the markdown.")
    return [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content="\n".join(parts)),
    ]


def _response_text(response: Any) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        blocks: list[str] = []
        for block in content:
            if isinstance(block, str):
                blocks.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                blocks.append(str(block.get("text", "")))
        return "\n".join(blocks)
    return str(content)


def clean_cv_markdown(raw: str) -> str:
    text = raw.strip()
    start = text.find("<!-- cv")
    if start > 0:
        text = text[start:]
    lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
    return "\n".join(lines).strip() + "\n"


def _leading_metadata_block(markdown: str) -> str | None:
    match = re.match(r"^\s*<!--\s*cv\b(.*?)-->", markdown, re.S)
    return match.group(1) if match else None


def _metadata_field(header: str, key: str) -> str | None:
    match = re.search(rf"^{re.escape(key)}:[ \t]*(.*?)[ \t]*$", header, re.M)
    return match.group(1) if match else None


def _level_two_headings(markdown: str) -> list[str]:
    return [line.strip() for line in markdown.splitlines() if line.strip().startswith("## ")]


def _experience_entry_lines(markdown: str) -> list[str]:
    in_experience = False
    entries: list[str] = []
    for raw in markdown.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            in_experience = line == "## EXPERIENCE"
            continue
        if in_experience and line.startswith("### "):
            entries.append(line)
    return entries


def validate_cv_markdown(markdown: str, *, master_cv: str | None = None) -> None:
    problems: list[str] = []
    header = _leading_metadata_block(markdown)
    if header is None:
        problems.append("missing `<!-- cv ... -->` metadata block at top")
    else:
        base_pt_match = re.search(r"^base_pt:[ \t]*([0-9.]+)[ \t]*$", header, re.M)
        if not base_pt_match:
            problems.append("base_pt must be 9.7 in leading metadata block")
        else:
            try:
                if abs(float(base_pt_match.group(1)) - 9.7) > 1e-6:
                    problems.append("base_pt must be 9.7")
            except ValueError:
                problems.append("base_pt must be 9.7")
        if "availability:" in markdown.lower():
            problems.append("availability metadata is not allowed")
    if not any(line.startswith("# ") for line in markdown.splitlines()):
        problems.append("missing `# ` note heading")
    headings = _level_two_headings(markdown)
    missing_sections = [section for section in REQUIRED_SECTIONS if section not in headings]
    for section in missing_sections:
        problems.append(f"missing section {section}")
    if not missing_sections and headings != list(REQUIRED_SECTIONS):
        problems.append(
            f"sections must appear once in exact order ({', '.join(REQUIRED_SECTIONS)})"
        )
    if "→" in markdown:
        problems.append("literal arrow `→` is forbidden (renders blank)")
    if "`" in markdown:
        problems.append("backticks are forbidden in cv.md")
    if "### " not in markdown:
        problems.append("missing `### Employer — Role | dates` entry line")
    if master_cv is not None:
        master_header = _leading_metadata_block(master_cv)
        if master_header is not None and header is not None:
            for field in ("name", "contact"):
                expected_val = _metadata_field(master_header, field)
                if expected_val is not None and _metadata_field(header, field) != expected_val:
                    problems.append(f"{field} metadata must match master CV verbatim")
        expected_entries = _experience_entry_lines(master_cv)
        if expected_entries and _experience_entry_lines(markdown) != expected_entries:
            problems.append("EXPERIENCE employer/title/date lines must match master CV verbatim")
    if problems:
        raise CvDraftError("; ".join(problems))


def draft_cv(
    job: dict[str, Any],
    assets: CvAssets,
    *,
    model: Any | None = None,
    settings: AgentSettings | None = None,
    previous_markdown: str | None = None,
    feedback: str | None = None,
) -> str:
    """Draft a tailored cv.md (markdown text) with the LLM; validate the contract."""
    if model is None:
        if settings is None:
            raise CvDraftError("draft_cv requires either a model or settings")
        model = ChatDeepSeek(
            model=settings.agent_model,
            api_key=require_deepseek_api_key(settings),
            temperature=0.2,
            timeout=120.0,
            max_retries=2,
        )
    messages = build_draft_messages(
        job, assets, previous_markdown=previous_markdown, feedback=feedback
    )
    # Deliberately do not inherit Langfuse callbacks: the inner prompt/output contains
    # full CV content (bullet bank/master/derived draft) that is not in the fixed trace
    # masker. The outer tool call still records verdict/paths without CV text.
    response = model.invoke(messages, config={"callbacks": []})
    markdown = clean_cv_markdown(_response_text(response))
    validate_cv_markdown(markdown, master_cv=assets.master_cv)
    return markdown
