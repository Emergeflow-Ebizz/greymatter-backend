import re
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ContentType, PlanTier
from app.models.plan import PlanDefinition
from app.models.template import Template


class Outbox:
    """Stands in for the email provider and keeps what was sent, so tests can read codes."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, to: str, subject: str, text: str, html: str | None = None, images=()) -> None:
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html, "images": list(images)})

    @property
    def last_code(self) -> str:
        return re.search(r"\b(\d{6})\b", self.sent[-1]["text"]).group(1)


async def start_registration(client: AsyncClient, outbox: Outbox, **fields) -> dict:
    with patch("app.services.email_verification.get_email_provider", return_value=outbox):
        response = await client.post("/api/v1/auth/register", json=fields)
    assert response.status_code == 202, response.text
    return response.json()


async def register_doctor(
    client: AsyncClient,
    email: str = "doc@example.com",
    password: str = "Testpass123!",
    name: str = "Dr Test",
    specialization: str = "Cardiology",
    **extra,
) -> dict:
    """Sign-up as the apps do it: the form, then the code emailed to the address."""
    outbox = Outbox()
    challenge = await start_registration(
        client, outbox, email=email, password=password, name=name, specialization=specialization, **extra
    )
    response = await client.post(
        "/api/v1/auth/register/verify", json={"challenge_id": challenge["challenge_id"], "code": outbox.last_code}
    )
    assert response.status_code == 201, response.text
    return response.json()


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def seed_plan_definitions(db_session: AsyncSession) -> None:
    db_session.add_all(
        [
            PlanDefinition(
                tier=PlanTier.FREE, monthly_credits=100, monthly_images=30, storage_gb=2, price_inr=0,
                unlocked_template_tiers="FREE",
            ),
            PlanDefinition(
                tier=PlanTier.PRO, monthly_credits=1000, monthly_images=300, storage_gb=50, price_inr=999,
                unlocked_template_tiers="FREE,PRO",
            ),
            PlanDefinition(
                tier=PlanTier.PREMIUM, monthly_credits=5000, monthly_images=1000, storage_gb=250, price_inr=2499,
                unlocked_template_tiers="FREE,PRO,PREMIUM",
            ),
        ]
    )
    await db_session.commit()


async def seed_template(db_session: AsyncSession, required_tier: PlanTier = PlanTier.FREE) -> Template:
    template = Template(
        name="Clinical Carousel", category=ContentType.CAROUSEL, required_tier=required_tier,
        description="4 slides, high-contrast, citation footer.",
    )
    db_session.add(template)
    await db_session.commit()
    await db_session.refresh(template)
    return template


PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class FakeStorageProvider:
    """In-memory double standing in for S3/local storage - lets these tests verify the
    endpoint's key-handling and cleanup logic without any real upload/network call."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self.reads: list[str] = []

    async def upload(self, key: str, data: bytes, content_type: str | None = None) -> str:
        self.objects[key] = data
        return f"https://fake.test/{key}"

    async def read(self, key: str) -> bytes:
        self.reads.append(key)
        if key not in self.objects:
            raise FileNotFoundError(key)
        return self.objects[key]

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)
        self.deleted.append(key)

    def get_display_url(self, key: str) -> str:
        return f"https://fake.test/presigned/{key}"

    def display_url_for(self, url: str) -> str:
        prefix = "https://fake.test/"
        return self.get_display_url(url[len(prefix):]) if url.startswith(prefix) else url


@pytest.fixture
def fake_storage():
    provider = FakeStorageProvider()
    with (
        patch("app.services.image_uploads.get_storage_provider", return_value=provider),
        patch("app.schemas.doctor.get_storage_provider", return_value=provider),
        patch("app.schemas.project.get_storage_provider", return_value=provider),
        patch("app.schemas.studio.get_storage_provider", return_value=provider),
        patch("app.api.v1.endpoints.projects.get_storage_provider", return_value=provider),
        patch("app.services.carousel_generation.get_storage_provider", return_value=provider),
        patch("app.services.template_designs.get_storage_provider", return_value=provider),
    ):
        yield provider
