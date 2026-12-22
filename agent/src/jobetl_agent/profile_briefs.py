"""Allowlisted access to the per-profile matching briefs (CV markdown)."""

from __future__ import annotations

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILE_BRIEF_FILES: dict[str, str] = {
    "software": "cv.md",
    "ai": "cv-ai.md",
}


def load_profile_brief(profile: str) -> str:
    """Return the matching brief markdown for a known profile."""
    filename = PROFILE_BRIEF_FILES.get(profile)
    if filename is None:
        raise ValueError(f"Unknown profile: {profile!r}")
    path = _REPO_ROOT / filename
    if not path.is_file():
        raise FileNotFoundError(f"Profile brief not found for {profile!r}: {filename}")
    return path.read_text(encoding="utf-8")


def load_all_profile_briefs() -> dict[str, str]:
    """Return every profile brief required for masking.

    Raises OSError when any brief cannot be read: tracing must not start with an
    incomplete mask, or a later `get_profile_brief` call could leak CV text into a trace.
    """
    return {profile: load_profile_brief(profile) for profile in PROFILE_BRIEF_FILES}
