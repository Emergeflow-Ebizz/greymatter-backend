import asyncio
import re
import time
from datetime import datetime, timezone

import boto3
from botocore.auth import SIGV4_TIMESTAMP, S3SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from botocore.exceptions import ClientError

from app.services.providers.storage.base import StorageProvider

SIGNABLE_CONTENT_PREFIXES = ("generated-images/", "studio-backgrounds/")
"""Object keys that asset content may reference by URL (see display_url_for)."""

SIGNING_WINDOW_SECONDS = 6 * 3600
"""Display links are signed as of the start of the current window, so every request in it
(on any server instance) gets the same link and the browser can reuse the picture it
already downloaded instead of fetching it again on every page load."""
LINK_LIFETIME_SECONDS = 24 * 3600
"""How long a display link works, counted from its window's start: at least 18 hours after
it was handed out."""
BROWSER_CACHE_SECONDS = LINK_LIFETIME_SECONDS - SIGNING_WINDOW_SECONDS
"""How long the browser may keep the picture: never longer than its link still works."""

_PLAIN_KEY = re.compile(r"[A-Za-z0-9/_.-]+")


class _WindowStartQueryAuth(S3SigV4QueryAuth):
    """botocore's own presigned-URL signer, signing as of a fixed time instead of now.
    Every later step (credential scope, string to sign, signing key) reads the timestamp
    from request.context, which is set here before any of them run."""

    def __init__(self, credentials: Credentials, region: str, expires: int, signed_at: datetime) -> None:
        super().__init__(credentials, "s3", region, expires=expires)
        self._signed_at = signed_at

    def _modify_request_before_signing(self, request: AWSRequest) -> None:
        request.context["timestamp"] = self._signed_at.strftime(SIGV4_TIMESTAMP)
        super()._modify_request_before_signing(request)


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
        # Static keys never change, so a link signed with them can be the same all window.
        # An IAM role's temporary keys rotate: those links are signed the usual way.
        self._static_credentials = Credentials(access_key, secret_key) if access_key and secret_key else None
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
        if self._static_credentials and self._region and "." not in self._bucket and _PLAIN_KEY.fullmatch(key):
            return self._cacheable_url(key)
        return self._client.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=expires_in
        )

    def _cacheable_url(self, key: str) -> str:
        """A presigned GET link that stays the same for the whole signing window and tells
        the browser it may keep the picture (S3 sends the Cache-Control asked for in the
        signed link)."""
        now = int(time.time())
        signed_at = datetime.fromtimestamp(now - now % SIGNING_WINDOW_SECONDS, tz=timezone.utc).replace(tzinfo=None)
        request = AWSRequest(
            method="GET",
            url=f"https://{self._bucket}.s3.{self._region}.amazonaws.com/{key}",
            params={"response-cache-control": f"private, max-age={BROWSER_CACHE_SECONDS}"},
        )
        _WindowStartQueryAuth(self._static_credentials, self._region, LINK_LIFETIME_SECONDS, signed_at).add_auth(request)
        return request.url

    def display_url_for(self, url: str) -> str:
        # Generated images are saved as the plain object URL `upload` returned, which a
        # private bucket refuses (403): sign it like any other stored key.
        if self._public_url_base:
            return url
        for base in (self._url_for(""), f"https://{self._bucket}.s3.amazonaws.com/"):
            if url.startswith(base):
                key = url[len(base):].split("?", 1)[0]
                # Only generated pictures are ever saved in content as URLs. Anything else on
                # this bucket (a photo, a reference image) is never signed from content.
                if key.startswith(SIGNABLE_CONTENT_PREFIXES) and ".." not in key:
                    return self.get_display_url(key)
                return url
        return url
