from app.core.config import Settings
from app.core.db_url import build_rds_database_url


def test_build_rds_database_url_url_encodes_username_and_has_no_password():
    url = build_rds_database_url(
        host="medscribe-prod.abc123.ap-south-1.rds.amazonaws.com",
        port=5432,
        database="medscribe",
        username="app user",
    )
    assert url == "postgresql+asyncpg://app%20user@medscribe-prod.abc123.ap-south-1.rds.amazonaws.com:5432/medscribe"


def _settings(**overrides) -> Settings:
    # _env_file=None: don't let the developer's real local .env leak into these
    # assertions - every field is supplied explicitly per test.
    return Settings(_env_file=None, **overrides)


def test_database_url_defaults_to_local_docker_postgres_when_nothing_set():
    settings = _settings()
    assert settings.database_url == "postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe"


def test_database_url_builds_from_rds_write_endpoint_when_rds_fields_set():
    settings = _settings(
        rds_host="medscribe-prod.abc123.ap-south-1.rds.amazonaws.com",
        rds_read_host="medscribe-prod-ro.abc123.ap-south-1.rds.amazonaws.com",
        rds_database="medscribe",
        rds_username="app_user",
    )
    assert settings.database_url == (
        "postgresql+asyncpg://app_user@medscribe-prod.abc123.ap-south-1.rds.amazonaws.com:5432/medscribe"
    )
    # No password anywhere in it - IAM auth injects a token at connection time instead.
    assert "@" in settings.database_url and ":5432" in settings.database_url.split("@")[1]
    # The read endpoint is stored, not used - no read/write splitting exists yet.
    assert settings.rds_read_host == "medscribe-prod-ro.abc123.ap-south-1.rds.amazonaws.com"


def test_database_url_respects_custom_rds_port():
    settings = _settings(rds_host="host.rds.amazonaws.com", rds_port="6543", rds_database="db", rds_username="u")
    assert ":6543/db" in settings.database_url


def test_explicit_database_url_overrides_rds_fields():
    settings = _settings(
        database_url="postgresql+asyncpg://custom:custom@custom-host:5432/custom",
        rds_host="host.rds.amazonaws.com",
        rds_database="db",
        rds_username="u",
    )
    assert settings.database_url == "postgresql+asyncpg://custom:custom@custom-host:5432/custom"


def test_rds_iam_auth_defaults_to_true():
    assert _settings().rds_iam_auth is True


def test_database_url_falls_back_to_local_when_rds_fields_incomplete():
    settings = _settings(rds_host="host.rds.amazonaws.com")  # missing database/username
    assert settings.database_url == "postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe"
