from functools import lru_cache

from app.core.config import settings
from app.services.providers.storage.base import StorageProvider
from app.services.providers.storage.local_provider import LocalStorageProvider


@lru_cache
def get_storage_provider() -> StorageProvider:
    if settings.storage_provider == "local":
        return LocalStorageProvider(public_url_base=f"{settings.public_base_url}/static")
    if settings.storage_provider == "s3":
        from app.services.providers.storage.s3_provider import S3StorageProvider

        if not settings.aws_s3_bucket:
            raise ValueError("AWS_S3_BUCKET must be set when STORAGE_PROVIDER=s3")
        return S3StorageProvider(
            bucket=settings.aws_s3_bucket,
            region=settings.aws_region,
            access_key=settings.aws_access_key_id,
            secret_key=settings.aws_secret_access_key,
            public_url_base=settings.aws_s3_url,
        )
    raise ValueError(f"Unknown storage provider: {settings.storage_provider}")
