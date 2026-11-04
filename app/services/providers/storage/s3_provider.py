import asyncio

import boto3
from botocore.exceptions import ClientError

from app.services.providers.storage.base import StorageProvider


class S3StorageProvider(StorageProvider):
    def __init__(
        self,
        bucket: str,
        region: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        public_url_base: str | None = None,
    ) -> None:
        self._bucket = bucket
        self._region = region
        self._public_url_base = public_url_base.rstrip("/") if public_url_base else None
        # access_key/secret_key are None in production when the runtime uses an IAM role
        # instead of static credentials - boto3's default credential chain takes over.
        self._client = boto3.client(
            "s3",
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )

    async def upload(self, key: str, data: bytes, content_type: str | None = None) -> str:
        extra = {"ContentType": content_type} if content_type else {}
        await asyncio.to_thread(self._client.put_object, Bucket=self._bucket, Key=key, Body=data, **extra)
        return self._url_for(key)

    async def read(self, key: str) -> bytes:
        try:
            obj = await asyncio.to_thread(self._client.get_object, Bucket=self._bucket, Key=key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in ("NoSuchKey", "404"):
                raise FileNotFoundError(key) from exc
            raise
        return await asyncio.to_thread(obj["Body"].read)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self._bucket, Key=key)

    def _url_for(self, key: str) -> str:
        if self._public_url_base:
            return f"{self._public_url_base}/{key}"
        if self._region:
            return f"https://{self._bucket}.s3.{self._region}.amazonaws.com/{key}"
        return f"https://{self._bucket}.s3.amazonaws.com/{key}"

    def get_display_url(self, key: str, expires_in: int = 3600) -> str:
        if self._public_url_base:
            # Bucket/prefix is meant to be public (e.g. a CloudFront domain) - no signing needed.
            return f"{self._public_url_base}/{key}"
        return self._client.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=expires_in
        )

    def display_url_for(self, url: str) -> str:
        # Generated images are saved as the plain object URL `upload` returned, which a
        # private bucket refuses (403): sign it like any other stored key.
        if self._public_url_base:
            return url
        for base in (self._url_for(""), f"https://{self._bucket}.s3.amazonaws.com/"):
            if url.startswith(base):
                return self.get_display_url(url[len(base):].split("?", 1)[0])
        return url
