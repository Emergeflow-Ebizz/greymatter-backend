import ssl
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import boto3
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine


def should_use_rds_iam_auth(database_url: str, rds_host: str | None, rds_iam_auth: bool) -> bool:
    """True only when the *resolved* DATABASE_URL actually points at rds_host.

    Checking `rds_host` presence alone isn't enough: docker-compose.yml pins
    DATABASE_URL to local Postgres for local dev regardless of what else is in .env, and
    IAM/TLS wiring must not kick in for that plain connection.
    """
    return bool(rds_iam_auth and rds_host and urlsplit(database_url).hostname == rds_host)


def rds_ssl_connect_args(active: bool) -> dict[str, Any]:
    """`connect_args` for `create_async_engine`/`async_engine_from_config` - AWS requires
    TLS for IAM database authentication. Empty dict (no forced TLS) when not using it."""
    return {"ssl": ssl.create_default_context()} if active else {}


def attach_rds_iam_auth(
    engine: AsyncEngine,
    host: str,
    port: int,
    username: str,
    region: str,
    access_key: str | None = None,
    secret_key: str | None = None,
) -> None:
    """Register the IAM-token `do_connect` listener on `engine`. Shared by the app's
    engine (app/core/db.py) and Alembic's (alembic/env.py) so both authenticate the same
    way - one is not allowed to drift from the other."""
    event.listen(
        engine.sync_engine,
        "do_connect",
        make_rds_iam_do_connect(host=host, port=port, username=username, region=region, access_key=access_key, secret_key=secret_key),
    )


def generate_rds_auth_token(
    host: str,
    port: int,
    username: str,
    region: str,
    access_key: str | None = None,
    secret_key: str | None = None,
) -> str:
    """Short-lived (15 min) IAM auth token used in place of a static RDS password.

    Pure local SigV4 signing, no network call, so it's cheap to regenerate on every new
    pooled connection rather than caching and risking an expired token.
    """
    client = boto3.client(
        "rds", region_name=region, aws_access_key_id=access_key, aws_secret_access_key=secret_key
    )
    return client.generate_db_auth_token(DBHostname=host, Port=port, DBUsername=username, Region=region)


def make_rds_iam_do_connect(
    host: str,
    port: int,
    username: str,
    region: str,
    access_key: str | None = None,
    secret_key: str | None = None,
) -> Callable[..., None]:
    """Build a SQLAlchemy `do_connect` event callback that injects a fresh IAM token as
    the connection password every time the pool opens a new physical connection - never
    a cached one, since tokens expire after 15 minutes."""

    def _do_connect(dialect: Any, conn_rec: Any, cargs: Any, cparams: dict[str, Any]) -> None:
        cparams["password"] = generate_rds_auth_token(
            host=host, port=port, username=username, region=region, access_key=access_key, secret_key=secret_key
        )

    return _do_connect
