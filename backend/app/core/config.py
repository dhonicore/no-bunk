from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_jwt_secret: str = ""
    # Server-only key for scripts/backfill_baseline_as_of.py (RLS would hide
    # other users' rows from supabase_key). Declared so .env / the platform may
    # define it without breaking startup — never read by the app itself.
    supabase_service_role_key: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    gemini_api_key: str = ""

    # Comma-separated list of allowed CORS origins.
    # In development, defaults to localhost. In production, set to your domain.
    # Example: "https://app.nobunk.com,https://www.nobunk.com"
    cors_origins: str = ""

    # Unknown keys (platform-injected env vars, future script-only settings)
    # must never crash the app at import time.
    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse cors_origins string into a list, falling back to localhost for dev."""
        if self.cors_origins.strip():
            return [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        return [
            "http://localhost:5173",
            "http://localhost:5174",
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
