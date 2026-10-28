import os
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.rds_iam import attach_rds_iam_auth, rds_ssl_connect_args, should_use_rds_iam_auth

_using_rds_iam_auth = should_use_rds_iam_auth(settings.database_url, settings.rds_host, settings.rds_iam_auth)

# Vercel sets VERCEL=1. Its instances freeze between requests and come and go freely, so a
# pool there only strands open connections: connect per request instead, through the
# database's own pooler (e.g. Neon's "-pooler" host). That pooler hands each transaction to
# any server connection, so asyncpg's cached prepared statements are switched off too.
_serverless = bool(os.environ.get("VERCEL"))
_connect_args = rds_ssl_connect_args(_using_rds_iam_auth)
if _serverless:
    _connect_args["statement_cache_size"] = 0

engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args=_connect_args,
    **({"poolclass": NullPool} if _serverless else {}),
)

if _using_rds_iam_auth:
    attach_rds_iam_auth(
        engine,
        host=settings.rds_host,
        port=int(settings.rds_port) if settings.rds_port else 5432,
        username=settings.rds_username,
        region=settings.aws_region,
        access_key=settings.aws_access_key_id,
        secret_key=settings.aws_secret_access_key,
    )

AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            # A request that fails keeps nothing it hadn't committed (a charge included).
            await session.rollback()
            raise
