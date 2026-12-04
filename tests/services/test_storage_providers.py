import io
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from app.services.providers.storage.local_provider import LocalStorageProvider
from app.services.providers.storage.s3_provider import S3StorageProvider


@pytest.mark.asyncio
async def test_local_storage_round_trips_bytes(tmp_path):
    provider = LocalStorageProvider(root=str(tmp_path))

    url = await provider.upload("carousels/1/slide-0.png", b"hello", content_type="image/png")
    assert url.startswith("file://")

    assert await provider.read("carousels/1/slide-0.png") == b"hello"


@pytest.mark.asyncio
async def test_local_storage_delete_is_idempotent(tmp_path):
    provider = LocalStorageProvider(root=str(tmp_path))
    await provider.upload("a.bin", b"x")

    await provider.delete("a.bin")
    await provider.delete("a.bin")  # second delete must not raise

    with pytest.raises(FileNotFoundError):
        await provider.read("a.bin")


@pytest.mark.asyncio
async def test_local_storage_rejects_path_traversal(tmp_path):
    provider = LocalStorageProvider(root=str(tmp_path))
    with pytest.raises(ValueError):
        await provider.upload("../../etc/passwd", b"nope")


@pytest.mark.asyncio
async def test_s3_upload_calls_put_object_with_no_real_network_call():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        client = MagicMock()
        make_client.return_value = client

        provider = S3StorageProvider(bucket="medscribe-assets", region="ap-south-1", access_key="AKIA", secret_key="secret")
        url = await provider.upload("post/1.png", b"binary-data", content_type="image/png")

        client.put_object.assert_called_once_with(
            Bucket="medscribe-assets", Key="post/1.png", Body=b"binary-data", ContentType="image/png"
        )
        assert url == "https://medscribe-assets.s3.ap-south-1.amazonaws.com/post/1.png"


@pytest.mark.asyncio
async def test_s3_upload_url_omits_region_when_none_given():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        make_client.return_value = MagicMock()
        provider = S3StorageProvider(bucket="medscribe-assets")

        url = await provider.upload("post/1.png", b"data")
        assert url == "https://medscribe-assets.s3.amazonaws.com/post/1.png"


@pytest.mark.asyncio
async def test_s3_upload_uses_public_url_base_when_configured():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        make_client.return_value = MagicMock()
        provider = S3StorageProvider(bucket="medscribe-assets", public_url_base="https://cdn.medscribe.app/")

        url = await provider.upload("post/1.png", b"data")
        assert url == "https://cdn.medscribe.app/post/1.png"


@pytest.mark.asyncio
async def test_s3_read_returns_body_bytes():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        client = MagicMock()
        client.get_object.return_value = {"Body": io.BytesIO(b"stored-bytes")}
        make_client.return_value = client

        provider = S3StorageProvider(bucket="medscribe-assets")
        assert await provider.read("post/1.png") == b"stored-bytes"


@pytest.mark.asyncio
async def test_s3_read_missing_key_raises_file_not_found():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        client = MagicMock()
        client.get_object.side_effect = ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        make_client.return_value = client

        provider = S3StorageProvider(bucket="medscribe-assets")
        with pytest.raises(FileNotFoundError):
            await provider.read("missing.png")


@pytest.mark.asyncio
async def test_s3_delete_calls_delete_object():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        client = MagicMock()
        make_client.return_value = client

        provider = S3StorageProvider(bucket="medscribe-assets")
        await provider.delete("post/1.png")

        client.delete_object.assert_called_once_with(Bucket="medscribe-assets", Key="post/1.png")


def test_s3_get_display_url_generates_a_presigned_url_with_no_public_base():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        client = MagicMock()
        client.generate_presigned_url.return_value = "https://medscribe-assets.s3.amazonaws.com/doctor-photos/5/a.png?X-Amz-Signature=..."
        make_client.return_value = client

        provider = S3StorageProvider(bucket="medscribe-assets", region="ap-south-1")
        url = provider.get_display_url("doctor-photos/5/a.png")

        client.generate_presigned_url.assert_called_once_with(
            "get_object", Params={"Bucket": "medscribe-assets", "Key": "doctor-photos/5/a.png"}, ExpiresIn=3600
        )
        assert url.startswith("https://medscribe-assets.s3.amazonaws.com/doctor-photos/5/a.png")


def test_s3_get_display_url_skips_presigning_when_public_base_configured():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        client = MagicMock()
        make_client.return_value = client

        provider = S3StorageProvider(bucket="medscribe-assets", public_url_base="https://cdn.medscribe.app/")
        url = provider.get_display_url("doctor-photos/5/a.png")

        client.generate_presigned_url.assert_not_called()
        assert url == "https://cdn.medscribe.app/doctor-photos/5/a.png"


def test_s3_display_url_for_signs_a_saved_object_url_and_leaves_others_alone():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        client = MagicMock()
        client.generate_presigned_url.return_value = "https://signed.example/x"
        make_client.return_value = client

        provider = S3StorageProvider(bucket="medscribe-assets", region="ap-south-1")
        saved = "https://medscribe-assets.s3.ap-south-1.amazonaws.com/generated-images/abc.jpg"

        assert provider.display_url_for(saved) == "https://signed.example/x"
        client.generate_presigned_url.assert_called_once_with(
            "get_object", Params={"Bucket": "medscribe-assets", "Key": "generated-images/abc.jpg"}, ExpiresIn=3600
        )
        assert provider.display_url_for("https://picsum.photos/1.jpg") == "https://picsum.photos/1.jpg"


def test_local_get_display_url_uses_public_url_base(tmp_path):
    provider = LocalStorageProvider(root=str(tmp_path), public_url_base="http://192.168.1.27:8000/static")
    assert provider.get_display_url("doctor-photos/5/a.png") == "http://192.168.1.27:8000/static/doctor-photos/5/a.png"


def test_local_get_display_url_falls_back_to_file_uri(tmp_path):
    provider = LocalStorageProvider(root=str(tmp_path))
    assert provider.get_display_url("a.png").startswith("file://")


# Display links signed with static keys stay the same for a whole signing window, so the
# browser can reuse pictures it already downloaded instead of fetching them on every load.

def _static_key_provider(bucket: str = "medscribe-assets") -> S3StorageProvider:
    return S3StorageProvider(bucket=bucket, region="ap-south-1", access_key="AKIAEXAMPLE", secret_key="secretEXAMPLE")


def test_s3_display_link_is_the_same_all_window_and_new_in_the_next():
    from app.services.providers.storage import s3_provider

    provider = _static_key_provider()
    start = 1_800_000_000 - 1_800_000_000 % s3_provider.SIGNING_WINDOW_SECONDS
    with patch.object(s3_provider.time, "time", return_value=start + 60):
        first = provider.get_display_url("generated-images/abc.jpg")
    with patch.object(s3_provider.time, "time", return_value=start + s3_provider.SIGNING_WINDOW_SECONDS - 1):
        later = provider.get_display_url("generated-images/abc.jpg")
    with patch.object(s3_provider.time, "time", return_value=start + s3_provider.SIGNING_WINDOW_SECONDS):
        next_window = provider.get_display_url("generated-images/abc.jpg")

    assert first == later
    assert next_window != first
    assert first.startswith("https://medscribe-assets.s3.ap-south-1.amazonaws.com/generated-images/abc.jpg?")
    assert "X-Amz-Expires=86400" in first
    assert "response-cache-control=private%2C%20max-age%3D64800" in first


def test_s3_display_link_matches_boto3s_own_signature():
    import datetime

    import boto3
    from botocore.config import Config

    from app.services.providers.storage import s3_provider

    start = 1_800_000_000 - 1_800_000_000 % s3_provider.SIGNING_WINDOW_SECONDS
    with patch.object(s3_provider.time, "time", return_value=start + 999):
        ours = _static_key_provider().get_display_url("doctor-photos/5/photo_1.png")

    client = boto3.client(
        "s3", region_name="ap-south-1", endpoint_url="https://s3.ap-south-1.amazonaws.com",
        config=Config(s3={"addressing_style": "virtual"}, signature_version="s3v4"),
        aws_access_key_id="AKIAEXAMPLE", aws_secret_access_key="secretEXAMPLE",
    )
    signed_at = datetime.datetime.fromtimestamp(start, tz=datetime.timezone.utc).replace(tzinfo=None)
    with patch("botocore.auth.get_current_datetime", return_value=signed_at):
        theirs = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": "medscribe-assets", "Key": "doctor-photos/5/photo_1.png",
                    "ResponseCacheControl": "private, max-age=64800"},
            ExpiresIn=86400,
        )
    assert ours == theirs


def test_s3_display_link_falls_back_to_boto3_when_it_cant_be_kept_stable():
    with patch("app.services.providers.storage.s3_provider.boto3.client") as make_client:
        client = MagicMock()
        client.generate_presigned_url.return_value = "https://signed.example/x"
        make_client.return_value = client

        # A dotted bucket name and an unusual key are signed the usual way.
        assert _static_key_provider("medscribe.assets").get_display_url("generated-images/a.jpg") == "https://signed.example/x"
        assert _static_key_provider().get_display_url("doctor-photos/5/a b.png") == "https://signed.example/x"
        assert client.generate_presigned_url.call_count == 2
