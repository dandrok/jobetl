"""Configuration loading and validation for the JobETL Python agent."""

import re
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SCHEMA_PATTERN = re.compile(r"^[a-z_][a-z0-9_]*$")
_REPO_ROOT = Path(__file__).resolve().parents[3]
_REPO_ENV_PATH = _REPO_ROOT / ".env"


def validate_pg_identifier(value: str) -> str:
    """Validate that a PostgreSQL identifier is safe to interpolate via options/SQL."""
    if not _SCHEMA_PATTERN.fullmatch(value):
        raise ValueError(
            f"Invalid PostgreSQL identifier {value!r}: "
            "expected lowercase letters, digits, underscores."
        )
    return value


class AgentSettings(BaseSettings):
    """Runtime settings loaded from environment variables and the repository .env file."""

    model_config = SettingsConfigDict(
        env_file=_REPO_ENV_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    database_url: SecretStr
    deepseek_api_key: SecretStr | None = None
    langgraph_schema: str = "langgraph"
    agent_model: str = "deepseek-flash"

    langfuse_tracing: bool = False
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str = "http://localhost:3100"

    cv_assets_dir: Path = _REPO_ROOT / "data" / "cv-base"
    cv_output_dir: Path = _REPO_ROOT / "data" / "cv-offers"

    @field_validator("database_url")
    @classmethod
    def _non_empty_database_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("DATABASE_URL cannot be empty")
        return value

    @field_validator("langgraph_schema")
    @classmethod
    def _valid_schema_name(cls, value: str) -> str:
        return validate_pg_identifier(value)

    @field_validator("cv_assets_dir", "cv_output_dir", mode="after")
    @classmethod
    def _resolve_cv_path(cls, value: Path) -> Path:
        expanded = value.expanduser()
        return expanded if expanded.is_absolute() else (_REPO_ROOT / expanded).resolve()


def get_settings() -> AgentSettings:
    """Load validated settings from environment / repo .env."""
    return AgentSettings()  # type: ignore[call-arg]


def get_database_url(settings: AgentSettings) -> str:
    """Return the trimmed PostgreSQL URL without exposing it in settings reprs."""
    return settings.database_url.get_secret_value().strip()


def require_deepseek_api_key(settings: AgentSettings) -> str:
    """Return the DeepSeek API key or raise an actionable error before LLM calls."""
    key = settings.deepseek_api_key.get_secret_value().strip() if settings.deepseek_api_key else ""
    if not key:
        raise ValueError("Missing required environment variable: DEEPSEEK_API_KEY")
    return key
