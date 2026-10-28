from urllib.parse import quote


def build_rds_database_url(host: str, port: int, database: str, username: str) -> str:
    """Assemble an asyncpg SQLAlchemy URL for the RDS write endpoint.

    No password segment: RDS IAM auth is the only supported mode (see app/core/rds_iam.py)
    - a fresh token is generated and injected per-connection instead of a stored password.
    """
    return f"postgresql+asyncpg://{quote(username, safe='')}@{host}:{port}/{database}"
