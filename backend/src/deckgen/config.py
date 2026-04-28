from typing import Literal
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    # ---- Database ----
    database_url: str = "postgresql+asyncpg://deckgen:deckgen@localhost:5432/deckgen"
    redis_url: str = "redis://localhost:6379/0"

    # ---- Auth ----
    session_secret: str = "change-me-to-32-random-bytes"
    session_cookie_name: str = "deckgen_session"
    session_ttl_days: int = 30

    # ---- CORS ----
    # Stored as a comma-separated string so any env var value is valid.
    # Use settings.cors_origins (list) everywhere in the app.
    allowed_origins: str = "http://localhost:5173"

    @property
    def cors_origins(self) -> list[str]:
        """Return allowed origins as a list, split on comma."""
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    # ---- LLM ----
    llm_provider: str = "openai"
    llm_model: str = "openai/gpt-4o"           # kept for backwards compat
    llm_model_heavy: str = "openai/gpt-4o"
    llm_model_light: str = "openai/gpt-4o-mini"
    llm_light_model: str = "openai/gpt-4o-mini"  # kept for backwards compat
    llm_api_key: str = "sk-placeholder"
    daily_llm_budget_usd: float = 10.0
    llm_max_retries: int = 2
    llm_timeout_deck_s: int = 45
    llm_timeout_companion_s: int = 20
    llm_timeout_narrative_s: int = 15
    llm_timeout_victory_s: int = 20
    llm_cache_ttl_days: int = 30
    llm_cache_bypass: bool = False

    # ---- Rate limits ----
    rl_decks_per_user_per_day: int = 10
    rl_narratives_per_user_per_day: int = 500

    # ---- Email (Resend) ----
    resend_api_key: str = "re_placeholder"
    magic_link_from_email: str = "noreply@deckgen.example"
    magic_link_base_url: str = "http://localhost:5173/auth/verify"
    magic_link_expiry_minutes: int = 60

    # ---- App ----
    env: Literal["development", "staging", "production"] = "development"
    log_level: str = "INFO"

    # ---- Sentry (optional) ----
    sentry_dsn: str = ""

    @property
    def is_development(self) -> bool:
        return self.env == "development"

    @property
    def is_production(self) -> bool:
        return self.env == "production"


# Single shared instance — import this everywhere
settings = Settings()
