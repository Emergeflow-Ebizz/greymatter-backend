import secrets
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.db_url import build_rds_database_url, to_asyncpg_url

_LOCAL_DEFAULT_DATABASE_URL = "postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe"

_DEVELOPMENT_ENVIRONMENTS = {"development", "dev", "local", "test"}
_ALLOWED_JWT_ALGORITHMS = {"HS256", "HS384", "HS512"}
# Placeholders that have appeared in this repo's examples; never accepted outside development.
_KNOWN_PLACEHOLDERS = {"change-me-in-production", "changeme", "secret", "your-secret-key"}


def _weak_secret(value: str | None) -> bool:
    return not value or len(value) < 32 or value.strip().lower() in _KNOWN_PLACEHOLDERS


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

    jwt_secret_key: str = ""
    """Required outside development (at least 32 characters). Left blank in development, a
    random key is made per process, so tokens stop working when the API restarts."""
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30

    cors_origins: list[str] = ["*"]
    """Exact web origins outside development, e.g. ["https://app.docore.in"]; "*" is refused there."""

    enable_api_docs: bool | None = None
    """/docs, /redoc and /openapi.json. Unset: on in development, off everywhere else."""

    # The web app's refresh token lives in an HttpOnly cookie, never in JavaScript.
    refresh_cookie_name: str = "docore_refresh"
    refresh_cookie_secure: bool = True
    refresh_cookie_samesite: str = "strict"
    """strict when the web app reaches the API on its own origin (the /api rewrite in the web
    app's vercel.json); "none" only if the web app calls the API on another site."""

    # Rate limits and the daily AI allowance. Redis keeps the counts shared across server
    # instances; "memory" is for development and tests only (refused in production).
    rate_limit_backend: str = "memory"
    """memory | redis"""
    rate_limit_enabled: bool = True
    ai_daily_generation_limit: int = 60
    """AI calls (ideas, refinements, strategies, generations, regenerations) a doctor can make
    per day, beta or not. Charged credits come on top of this."""
    ai_concurrent_generations: int = 2
    """AI calls one doctor can have running at once."""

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

    # Features the web app no longer offers. They are switched off here, not removed: projects
    # made with them keep working, and changing the value turns a feature back on.
    disabled_content_types: list[str] = ["Video script", "Images", "Single Post"]
    """Content types a new project, its ideas, a create-page draft or the default format can't
    use. As JSON in .env, e.g. DISABLED_CONTENT_TYPES=[] to offer every type again."""
    all_content_type_enabled: bool = False
    """"All" as the content choice of a new project. The web create page has no "All" (types
    are picked together instead), and "All" would also make the disabled types. A default
    format of "All" can still be saved: the web Settings still offers it."""
    regenerate_all_enabled: bool = False
    """POST /projects/{id}/regenerate, the project page's old "Regenerate all" button."""
    single_export_destination: bool = True
    """Export goes to one destination at a time (Instagram, Facebook or this device), as the
    web project page sends it."""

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
    google_places_api_key: str | None = None
    """Google Places API (New) key for the sign-up flow's clinic search. Without one the
    search finds nothing and doctors type their clinic details in."""

    # AWS S3 - used by the storage provider when STORAGE_PROVIDER=s3.
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_region: str | None = None
    aws_s3_bucket: str | None = None
    aws_s3_url: str | None = None
    """Optional public base URL (e.g. a CloudFront domain) for the bucket; falls back to
    the standard S3 virtual-hosted URL when unset."""

    redis_url: str = "redis://localhost:6379/0"

    @property
    def is_development(self) -> bool:
        return self.environment.strip().lower() in _DEVELOPMENT_ENVIRONMENTS

    @property
    def api_docs_enabled(self) -> bool:
        return self.is_development if self.enable_api_docs is None else self.enable_api_docs

    @model_validator(mode="after")
    def _check_security_settings(self) -> "Settings":
        """Outside development the API refuses to start on settings that are only safe on a
        developer's machine. The message names every problem at once, never a secret value."""
        if self.jwt_algorithm not in _ALLOWED_JWT_ALGORITHMS:
            raise ValueError(f"JWT_ALGORITHM must be one of {', '.join(sorted(_ALLOWED_JWT_ALGORITHMS))}")
        if self.is_development:
            if not self.jwt_secret_key:
                self.jwt_secret_key = secrets.token_urlsafe(48)
            return self

        problems = []
        if _weak_secret(self.jwt_secret_key):
            problems.append("JWT_SECRET_KEY must be set to a random value of at least 32 characters")
        if _weak_secret(self.otp_secret_key):
            problems.append("OTP_SECRET_KEY must be set to a random value of at least 32 characters")
        elif self.otp_secret_key == self.jwt_secret_key:
            problems.append("OTP_SECRET_KEY must differ from JWT_SECRET_KEY")
        if self.payment_provider == "mock":
            problems.append('PAYMENT_PROVIDER=mock approves every upgrade; use "none" until a real provider is added')
        if self.email_provider == "mock":
            problems.append("EMAIL_PROVIDER=mock logs sign-in codes instead of sending them; use smtp")
        if self.storage_provider != "s3":
            problems.append("STORAGE_PROVIDER must be s3 (local files are public and lost between instances)")
        if not self.cors_origins or any(o.strip() in ("*", "") for o in self.cors_origins):
            problems.append("CORS_ORIGINS must list the exact web app origins, not *")
        if self.api_docs_enabled:
            problems.append("ENABLE_API_DOCS must be off in production")
        if self.rate_limit_backend != "redis" or not self.redis_url:
            problems.append("RATE_LIMIT_BACKEND=redis and REDIS_URL are required (limits must be shared across instances)")
        if not self.rate_limit_enabled:
            problems.append("RATE_LIMIT_ENABLED must stay on in production")
        if not self.refresh_cookie_secure:
            problems.append("REFRESH_COOKIE_SECURE must stay on in production")
        if self.refresh_cookie_samesite not in ("strict", "lax", "none"):
            problems.append("REFRESH_COOKIE_SAMESITE must be strict, lax or none")
        if problems:
            raise ValueError(f"Unsafe settings for ENVIRONMENT={self.environment!r}: " + "; ".join(problems))
        return self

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
