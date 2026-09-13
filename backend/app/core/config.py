from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_jwt_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    gemini_api_key: str = ""

    # Comma-separated list of allowed CORS origins.
    # In development, defaults to localhost. In production, set to your domain.
    # Example: "https://app.nobunk.com,https://www.nobunk.com"
    cors_origins: str = ""

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}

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
