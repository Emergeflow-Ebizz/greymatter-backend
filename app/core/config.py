from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "MedScribe API"
    api_v1_prefix: str = "/api/v1"
    environment: str = "development"

    database_url: str = "postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe"

    jwt_secret_key: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30

    cors_origins: list[str] = ["*"]

    # Provider selection - swap to a real adapter by changing the value and
    # filling in the matching credentials below (see README "Plugging in real providers").
    content_provider: str = "mock"
    image_provider: str = "mock"
    payment_provider: str = "mock"
    social_provider: str = "mock"

    # Filled in when the corresponding real provider is selected above.
    openai_api_key: str | None = None
    stability_api_key: str | None = None
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    meta_app_id: str | None = None
    meta_app_secret: str | None = None

    redis_url: str = "redis://localhost:6379/0"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
