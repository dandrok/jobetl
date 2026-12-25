"""LangChain tools exposing the job database and matching briefs read-only."""

from __future__ import annotations

import json
from typing import Any, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

from jobetl_agent.config import AgentSettings, get_database_url
from jobetl_agent.conversation import get_active_stop_event
from jobetl_agent.cv.pipeline import create_tailored_cv as run_cv_pipeline
from jobetl_agent.jobs_repository import JobFilters, count_jobs, get_job, search_jobs
from jobetl_agent.profile_briefs import load_profile_brief
from jobetl_agent.security import collect_secret_values, redact_text, safe_error_message


class JobFilterArgs(BaseModel):
    profile: Literal["software", "ai"] | None = Field(
        default=None, description="Job profile lane: software or ai."
    )
    min_score: float | None = Field(
        default=None, ge=0, le=1, description="Minimum match score (0..1; 75% = 0.75)."
    )
    max_score: float | None = Field(
        default=None, ge=0, le=1, description="Maximum match score (0..1; 75% = 0.75)."
    )
    status: str | None = Field(default=None, description="Exact pipeline status.")
    applied: bool | None = Field(default=None, description="Filter by is_applied.")
    not_interested: bool | None = Field(default=None, description="Filter by is_not_interested.")
    source: str | None = Field(
        default=None, description="Job board source (case-insensitive), e.g. justjoinit."
    )
    company: str | None = Field(
        default=None, description="Company name substring (case-insensitive)."
    )
    text: str | None = Field(
        default=None,
        description="Case-insensitive substring across title, company, summary and listing text.",
    )


class SearchJobsArgs(JobFilterArgs):
    limit: int = Field(default=10, ge=1, le=25, description="Max rows to return (1-25).")


class CountJobsArgs(JobFilterArgs):
    pass


class GetJobArgs(BaseModel):
    external_id: str = Field(description="The job's external_id from search_jobs.")


class CreateTailoredCvArgs(BaseModel):
    external_id: str = Field(
        description="The stored job's external_id from search_jobs (or get_job)."
    )


class GetProfileBriefArgs(BaseModel):
    profile: Literal["software", "ai"] = Field(
        description="Profile lane whose matching brief (CV) to load."
    )


def _dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _redact_payload(value: Any, secret_values: list[str]) -> Any:
    if isinstance(value, str):
        return redact_text(value, secret_values)
    if isinstance(value, dict):
        return {key: _redact_payload(item, secret_values) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_payload(item, secret_values) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_payload(item, secret_values) for item in value)
    return value


def build_tools(settings: AgentSettings) -> list[BaseTool]:
    """Build the read-only tool set bound to a single settings/database instance."""
    database_url = get_database_url(settings)
    secret_values = collect_secret_values(settings)

    def _error(error: Exception) -> str:
        return _dump({"error": safe_error_message(error, secret_values)})

    @tool("search_jobs", args_schema=SearchJobsArgs)
    def search_jobs_tool(
        profile: Literal["software", "ai"] | None = None,
        min_score: float | None = None,
        max_score: float | None = None,
        status: str | None = None,
        applied: bool | None = None,
        not_interested: bool | None = None,
        source: str | None = None,
        company: str | None = None,
        text: str | None = None,
        limit: int = 10,
    ) -> str:
        """Search stored job offers with filters; returns compact rows without full text."""
        try:
            rows = search_jobs(
                database_url,
                JobFilters(
                    profile=profile,
                    min_score=min_score,
                    max_score=max_score,
                    status=status,
                    applied=applied,
                    not_interested=not_interested,
                    source=source,
                    company=company,
                    text=text,
                    limit=limit,
                ),
            )
            return _dump(rows)
        except Exception as error:
            return _error(error)

    @tool("count_jobs", args_schema=CountJobsArgs)
    def count_jobs_tool(
        profile: Literal["software", "ai"] | None = None,
        min_score: float | None = None,
        max_score: float | None = None,
        status: str | None = None,
        applied: bool | None = None,
        not_interested: bool | None = None,
        source: str | None = None,
        company: str | None = None,
        text: str | None = None,
    ) -> str:
        """Count all stored jobs matching optional filters; returns the exact total."""
        try:
            total = count_jobs(
                database_url,
                JobFilters(
                    profile=profile,
                    min_score=min_score,
                    max_score=max_score,
                    status=status,
                    applied=applied,
                    not_interested=not_interested,
                    source=source,
                    company=company,
                    text=text,
                ),
            )
            return _dump({"count": total})
        except Exception as error:
            return _error(error)

    @tool("get_job", args_schema=GetJobArgs)
    def get_job_tool(external_id: str) -> str:
        """Fetch one job's full details, including the complete offer markdown."""
        try:
            row = get_job(database_url, external_id)
            if row is None:
                return _dump({"error": f"Job not found: {external_id}"})
            return _dump(row)
        except Exception as error:
            return _error(error)

    @tool("get_profile_brief", args_schema=GetProfileBriefArgs)
    def get_profile_brief_tool(profile: Literal["software", "ai"]) -> str:
        """Load the candidate's matching brief/CV markdown for a profile before fit analysis."""
        try:
            return _dump({"profile": profile, "brief": load_profile_brief(profile)})
        except Exception as error:
            return _error(error)

    @tool("create_tailored_cv", args_schema=CreateTailoredCvArgs)
    def create_tailored_cv_tool(external_id: str) -> str:
        """Generate, render and verify a tailored one-page CV (PDF/DOCX/markdown) for one job.

        Use search_jobs first to find the job's external_id. Returns verdict PASS/FAIL and
        artifact paths; never report success unless verdict is PASS.
        """
        try:
            stop_event = get_active_stop_event()
            result = (
                run_cv_pipeline(settings, external_id, stop_event=stop_event)
                if stop_event is not None
                else run_cv_pipeline(settings, external_id)
            )
            return _dump(_redact_payload(result.to_dict(), secret_values))
        except Exception as error:
            return _error(error)

    return [
        search_jobs_tool,
        count_jobs_tool,
        get_job_tool,
        get_profile_brief_tool,
        create_tailored_cv_tool,
    ]
