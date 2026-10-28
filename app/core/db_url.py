from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


def build_rds_database_url(host: str, port: int, database: str, username: str) -> str:
    """Assemble an asyncpg SQLAlchemy URL for the RDS write endpoint.

    No password segment: RDS IAM auth is the only supported mode (see app/core/rds_iam.py)
    - a fresh token is generated and injected per-connection instead of a stored password.
    """
    return f"postgresql+asyncpg://{quote(username, safe='')}@{host}:{port}/{database}"


def to_asyncpg_url(url: str) -> str:
    """Accept a plain Postgres URL as hosts like Neon/Vercel hand it out.

    `postgres://`/`postgresql://` gets the asyncpg driver, libpq's `sslmode` becomes asyncpg's
    `ssl`, and `channel_binding` (which asyncpg doesn't take) is dropped. A URL that already
    names a driver is left alone.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("postgres", "postgresql"):
        return url
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "channel_binding":
            continue
        query.append(("ssl" if key == "sslmode" else key, value))
    return urlunsplit(parts._replace(scheme="postgresql+asyncpg", query=urlencode(query)))
