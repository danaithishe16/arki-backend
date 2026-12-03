from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (see .env.example and docs/setup.md)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    app_name: str = "Arki Platform API"
    api_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:3000"

    database_url: str = "postgresql+asyncpg://arki:arki@localhost:5432/arki"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "change-me"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 10
    refresh_token_days: int = 1  # session length without "remember this device"
    refresh_token_remember_days: int = 30  # session length with "remember this device"
    session_idle_minutes: int = 30  # non-remembered sessions end after this much inactivity
    refresh_reuse_grace_seconds: int = 30  # see docs/identity.md "Refresh token rotation"
    # Auth cookies are sent over HTTPS only. Set COOKIE_SECURE=false for local http://localhost.
    cookie_secure: bool = True

    # Uploaded website images (CMS media library), served at /media. Max upload size in bytes.
    media_dir: str = "media"
    media_max_bytes: int = 5_000_000

    anthropic_api_key: str = ""
    ai_model: str = "claude-sonnet-5-5"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
