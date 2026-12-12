"""Configuration loaded from environment / .env file."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Fallback project root so the MCP server finds .env, library/gsap, and .fbmcp
# even when spawned from an arbitrary workspace directory (e.g. via an Antigravity plugin).
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _default_env_files() -> tuple[Path, ...]:
    files: list[Path] = [PROJECT_ROOT / ".env", Path(".env")]
    return tuple(files)


class Settings(BaseSettings):
    """Runtime settings for the Frappe Builder MCP server."""

    model_config = SettingsConfigDict(
        env_file=_default_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    frappe_url: str = Field(default="http://localhost:8000", alias="FRAPPE_URL")
    frappe_api_key: str = Field(default="", alias="FRAPPE_API_KEY")
    frappe_api_secret: str = Field(default="", alias="FRAPPE_API_SECRET")
    frappe_site_host: str = Field(default="", alias="FRAPPE_SITE_HOST")
    request_timeout_s: float = Field(default=30.0, alias="FBMCP_TIMEOUT_S")

    allow_publish: bool = Field(default=False, alias="FBMCP_ALLOW_PUBLISH")
    auto_snapshot: bool = Field(default=True, alias="FBMCP_AUTO_SNAPSHOT")
    max_section_bytes: int = Field(default=131_072, alias="FBMCP_MAX_SECTION_BYTES")

    gsap_library_dir: Path = Field(default=Path("library/gsap"), alias="GSAP_LIBRARY_DIR")
    gsap_core_src: str = Field(
        default="https://cdn.jsdelivr.net/npm/gsap@3.12.7/dist/gsap.min.js",
        alias="GSAP_CORE_SRC",
    )
    gsap_scrolltrigger_src: str = Field(
        default="https://cdn.jsdelivr.net/npm/gsap@3.12.7/dist/ScrollTrigger.min.js",
        alias="GSAP_SCROLLTRIGGER_SRC",
    )

    state_dir: Path = Field(default=Path(".fbmcp"), alias="FBMCP_STATE_DIR")

    @field_validator("frappe_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @model_validator(mode="after")
    def _resolve_relative_paths(self) -> Settings:
        if not self.gsap_library_dir.is_absolute() and not self.gsap_library_dir.exists():
            candidate = PROJECT_ROOT / self.gsap_library_dir
            if candidate.exists():
                self.gsap_library_dir = candidate
        if not self.state_dir.is_absolute() and not Path(".env").exists() and (PROJECT_ROOT / ".env").exists():
            self.state_dir = PROJECT_ROOT / self.state_dir
        return self

    @property
    def auth_header(self) -> str | None:
        if self.frappe_api_key and self.frappe_api_secret:
            return f"token {self.frappe_api_key}:{self.frappe_api_secret}"
        return None

    @property
    def state_file(self) -> Path:
        return self.state_dir / "state.json"


def load_settings() -> Settings:
    """Load settings from current environment and .env file."""
    return Settings()
