"""Centralised application settings loaded from environment variables."""
from __future__ import annotations

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    APP_NAME: str = "Benefits Assistant"
    VERSION: str = "1.0.0"
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"

    # Model provider
    USE_GEMINI: bool = False
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.0-flash"

    # Google Cloud (required only when using Vertex AI instead of API key)
    GOOGLE_CLOUD_PROJECT: str = ""
    GOOGLE_CLOUD_LOCATION: str = "us-central1"

    # Agent Search (Discovery Engine) — Phase 2 retrieval
    USE_AGENT_SEARCH: bool = False
    AGENT_SEARCH_PROJECT: str = ""
    AGENT_SEARCH_ENGINE_ID: str = ""
    AGENT_SEARCH_LOCATION: str = "global"

    model_config = {"env_file": ".env", "extra": "ignore"}

    @property
    def use_vertex_ai(self) -> bool:
        return self.USE_GEMINI and bool(self.GOOGLE_CLOUD_PROJECT) and not self.GEMINI_API_KEY

    @property
    def use_gemini_api_key(self) -> bool:
        return self.USE_GEMINI and bool(self.GEMINI_API_KEY)

    @property
    def is_test(self) -> bool:
        return self.APP_ENV == "test"


settings = Settings()
