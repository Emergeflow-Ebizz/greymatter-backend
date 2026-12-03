from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.db_url import build_rds_database_url, to_asyncpg_url

_LOCAL_DEFAULT_DATABASE_URL = "postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "DoCore API"
    api_v1_prefix: str = "/api/v1"
    environment: str = "development"

    # How this API is reachable from a client device (e.g. a phone on the same LAN as a
    # dev machine). Only used to build absolute URLs for files served from local storage
    # (STORAGE_PROVIDER=local); irrelevant once STORAGE_PROVIDER=s3 is used instead.
    public_base_url: str = "http://localhost:8000"

    # Left blank by default: resolved below to either the local Docker Postgres URL or,
    # if the RDS_* fields are set, the RDS write endpoint. Set this directly to override
    # both (e.g. to point at a read replica, or add driver-specific query params).
    database_url: str = ""

    # AWS RDS PostgreSQL - only used to build `database_url` when it's left blank above.
    rds_cluster_identifier: str | None = None
    rds_host: str | None = None
    rds_read_host: str | None = None
    """Reserved for future read/write splitting - nothing reads from this yet."""
    rds_port: str | None = None
    rds_database: str | None = None
    rds_username: str | None = None
    rds_iam_auth: bool = True
    """RDS IAM authentication is the only supported mode - there is no RDS_PASSWORD field.
    A fresh 15-minute auth token is generated per connection (see app/core/rds_iam.py)."""

    jwt_secret_key: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30

    cors_origins: list[str] = ["*"]

    # Shared secret the admin panel's backend sends (X-Internal-Key) to call /internal/*,
    # e.g. to retry a project's failed generation. Empty switches those endpoints off.
    internal_api_key: str = ""

    # Where doctors open the web app. Shown to mobile users when they try a web-only
    # feature (the Content Studio), so the message can tell them where to sign in.
    web_app_url: str = "http://localhost:3000"

    # Beta testing: plans and billing are switched off. Every feature is open to every
    # doctor, no credit or image limit applies (use is still recorded), and upgrading is
    # refused. Both apps show "Plans & billing" as disabled. BETA_MODE=false turns plans on.
    beta_mode: bool = True

    # Provider selection - swap to a real adapter by changing the value and
    # filling in the matching credentials below (see README "Plugging in real providers").
    content_provider: str = "mock"
    image_provider: str = "mock"
    payment_provider: str = "mock"
    social_provider: str = "mock"
    storage_provider: str = "local"
    news_provider: str = "mock"
    """mock | claude (Claude's web search, uses ANTHROPIC_API_KEY) | gnews."""
    email_provider: str = "mock"
    """mock (logs + ./data/dev-outbox.log, sends nothing) | smtp."""

    # SMTP - used when EMAIL_PROVIDER=smtp (sign-in codes for two-factor authentication).
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = True
    email_from: str | None = None
    """e.g. "DoCore <no-reply@yourdomain.com>"."""

    otp_secret_key: str | None = None
    """HMAC key for hashing sign-in codes at rest. Falls back to JWT_SECRET_KEY when unset;
    set its own value in production so rotating one secret doesn't affect the other."""

    # Filled in when the corresponding real provider is selected above.
    openai_api_key: str | None = None
    stability_api_key: str | None = None
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    meta_app_id: str | None = None
    meta_app_secret: str | None = None
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    """Model id for CONTENT_PROVIDER=anthropic. Any current model works (the adapter
    doesn't force tool_choice), e.g. claude-sonnet-5-5 or claude-opus-5-5."""
    replicate_api_token: str | None = None
    replicate_image_model: str = "black-forest-labs/flux-1.1-pro-ultra"
    """Replicate model for IMAGE_PROVIDER=replicate. flux-1.1-pro-ultra renders about 4MP
    (sharp across a whole carousel panorama, about $0.06 an image); black-forest-labs/flux-schnell
    is the cheap, low-detail option (about $0.003, 1MP)."""
    news_max_searches: int = 5
    prepare_week_on_sign_in: bool = True
    """Build the week's plan and trending topics in the background as a doctor signs in
    (app/services/week_prep.py), so Home doesn't wait for the news search."""
    """Web searches Claude may run per weekly-plan news fetch (billed per search)."""
    news_country: str | None = "IN"
    """Two-letter country to localize news search results to; blank for no preference."""
    gnews_api_key: str | None = None

    # AWS S3 - used by the storage provider when STORAGE_PROVIDER=s3.
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_region: str | None = None
    aws_s3_bucket: str | None = None
    aws_s3_url: str | None = None
    """Optional public base URL (e.g. a CloudFront domain) for the bucket; falls back to
    the standard S3 virtual-hosted URL when unset."""

    redis_url: str = "redis://localhost:6379/0"

    @model_validator(mode="after")
    def _resolve_database_url(self) -> "Settings":
        if self.database_url:
            self.database_url = to_asyncpg_url(self.database_url)
            return self
        if self.rds_host and self.rds_database and self.rds_username:
            port = int(self.rds_port) if self.rds_port else 5432
            self.database_url = build_rds_database_url(
                host=self.rds_host, port=port, database=self.rds_database, username=self.rds_username
            )
        else:
            self.database_url = _LOCAL_DEFAULT_DATABASE_URL
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
