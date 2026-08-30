"""
Configuration.

Values come from environment variables locally (.env) and from Streamlit's
secrets manager when deployed. Nothing here has a real default -- if a value
is missing we want a loud, readable error at startup rather than a confusing
401 twenty seconds into a user's first question.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

try:  # streamlit is absent when running unit tests
    import streamlit as st

    _SECRETS = dict(st.secrets) if hasattr(st, "secrets") else {}
except Exception:  # pragma: no cover
    _SECRETS = {}


def _get(key: str, default: str | None = None) -> str | None:
    """Env var wins over Streamlit secrets, so local overrides are easy."""
    return os.environ.get(key) or _SECRETS.get(key) or default


class ConfigError(RuntimeError):
    """Raised at startup when required configuration is missing."""


@dataclass
class Settings:
    monday_token: str = ""
    board_work_orders: str = ""
    board_deals: str = ""

    llm_provider: str = "gemini"  # or "groq"
    google_api_key: str = ""
    groq_api_key: str = ""
    gemini_model: str = "gemini-3.6-flash"
    groq_model: str = "openai/gpt-oss-20b"

    cache_ttl_seconds: int = 300
    max_agent_steps: int = 6
    request_timeout: int = 45

    # Test/offline fixture path. The deployed app NEVER sets this -- see README.
    use_local_fixture: bool = False
    fixture_dir: str = "data"

    warnings: list[str] = field(default_factory=list)

    @classmethod
    def load(cls) -> "Settings":
        s = cls(
            monday_token=_get("MONDAY_API_TOKEN", "") or "",
            board_work_orders=_get("MONDAY_BOARD_WORK_ORDERS", "") or "",
            board_deals=_get("MONDAY_BOARD_DEALS", "") or "",
            llm_provider=(_get("LLM_PROVIDER", "gemini") or "gemini").lower().strip(),
            google_api_key=_get("GOOGLE_API_KEY", "") or "",
            groq_api_key=_get("GROQ_API_KEY", "") or "",
            gemini_model=_get("GEMINI_MODEL", "gemini-3.6-flash") or "gemini-3.6-flash",
            groq_model=_get("GROQ_MODEL", "openai/gpt-oss-20b") or "openai/gpt-oss-20b",
            cache_ttl_seconds=int(_get("CACHE_TTL_SECONDS", "300") or 300),
            max_agent_steps=int(_get("MAX_AGENT_STEPS", "6") or 6),
            use_local_fixture=(_get("USE_LOCAL_FIXTURE", "0") or "0") in ("1", "true", "True"),
            fixture_dir=_get("FIXTURE_DIR", "data") or "data",
        )
        return s

    def validate(self) -> list[str]:
        """Return a list of human-readable problems. Empty list means good to go."""
        problems: list[str] = []

        if not self.use_local_fixture:
            if not self.monday_token:
                problems.append(
                    "MONDAY_API_TOKEN is not set. Get it from monday.com > "
                    "avatar menu > Developers > My Access Tokens."
                )
            if not self.board_work_orders:
                problems.append(
                    "MONDAY_BOARD_WORK_ORDERS is not set. It is the number in your "
                    "board URL, e.g. /boards/7412998031."
                )
            if not self.board_deals:
                problems.append("MONDAY_BOARD_DEALS is not set. Same place as above.")

        if self.llm_provider == "gemini" and not self.google_api_key:
            problems.append(
                "LLM_PROVIDER is 'gemini' but GOOGLE_API_KEY is not set. "
                "Create one free at https://aistudio.google.com."
            )
        if self.llm_provider == "groq" and not self.groq_api_key:
            problems.append(
                "LLM_PROVIDER is 'groq' but GROQ_API_KEY is not set. "
                "Create one free at https://console.groq.com."
            )
        if self.llm_provider not in ("gemini", "groq"):
            problems.append(
                f"LLM_PROVIDER is '{self.llm_provider}'. Supported values are "
                "'gemini' and 'groq'."
            )
        return problems


settings = Settings.load()
