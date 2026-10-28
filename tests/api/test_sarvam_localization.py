"""TRANSLATION_PROVIDER=sarvam through the API: the content model writes English and the
translator turns patient-facing text into the project's (or variant's) language."""

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import PlanTier
from app.models.usage import UsageQuota
from app.services.providers.translation.base import TranslationError, TranslationProvider
from tests.api.test_studio_editor import _set_tier, _studio, _web


class _Translator(TranslationProvider):
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    async def translate_texts(self, texts, source_language, target_language):
        self.calls.append((source_language, target_language))
        if self.fail:
            raise TranslationError("The translation service's quota or rate limit was reached. Try again shortly.")
        return [f"[sarvam {target_language}] {t}" if t else t for t in texts]


def _use(translator: _Translator):
    return patch("app.services.localization.get_translation_provider", return_value=translator)


@pytest.mark.asyncio
async def test_variant_and_its_caption_come_from_the_translator(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "sarvam-variant@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    await client.patch("/api/v1/settings", json={"disclaimer_text": "Educational only."}, headers=headers)
    translator = _Translator()

    with _use(translator):
        created = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Marathi"}, headers=headers)
        assert created.status_code == 200, created.text
        english, marathi = created.json()["content"]["English"], created.json()["content"]["Marathi"]
        assert all(s["heading"].startswith("[sarvam Marathi] ") for s in marathi["slides"])
        assert marathi["hashtags"] == english["hashtags"]
        assert translator.calls == [("English", "Marathi")]

        regenerated = await client.post(
            f"/api/v1/studio/projects/{project_id}/caption/regenerate", json={"language": "Marathi"}, headers=headers
        )
    caption = regenerated.json()["content"]["Marathi"]["caption"]
    # Claude (the mock here) was asked for English, the translator did the Marathi, and the
    # doctor's own footer was added afterwards, translated on its own.
    assert caption.startswith("[sarvam Marathi] ") and "(English)" in caption
    assert caption.endswith("\n\n[sarvam Marathi] Educational only.")


@pytest.mark.asyncio
async def test_hindi_project_is_written_in_english_then_translated(client: AsyncClient, db_session: AsyncSession):
    headers, _, body = await _studio(client, db_session, "sarvam-project@example.com", approve=False)
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    headers = await _web(client, "sarvam-project@example.com")
    project = await client.post(
        "/api/v1/projects",
        json={"name": "BP", "topic": "Blood pressure basics", "content_type": "All", "language": "Hindi"},
        headers=headers,
    )
    assert project.status_code in (200, 201), project.text
    translator = _Translator()

    with _use(translator):
        approved = await client.post(f"/api/v1/projects/{project.json()['id']}/strategy/approve", headers=headers)
    assert approved.status_code == 200, approved.text
    assets = {a["key"]: a["content"] for a in approved.json()["assets"]}
    assert all(s["heading"].startswith("[sarvam Hindi] ") and s.get("background_image") for s in assets["carousel"]["slides"])
    assert assets["caption"]["caption"].startswith("[sarvam Hindi] ") and "(English)" in assets["caption"]["caption"]
    assert all(b["text"].startswith("[sarvam Hindi] ") and not b["label"].startswith("[") for b in assets["script"]["beats"])
    # One batch for the whole project, plus the doctor's disclaimer on its own.
    assert translator.calls == [("English", "Hindi"), ("English", "Hindi")]


@pytest.mark.asyncio
async def test_translation_failure_is_a_502_and_spends_nothing(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "sarvam-fail@example.com")
    doctor_id = body["doctor"]["id"]
    await _set_tier(db_session, doctor_id, PlanTier.PRO)
    used_before = (await db_session.execute(select(UsageQuota.credits_used).where(UsageQuota.doctor_id == doctor_id))).scalar_one()

    with _use(_Translator(fail=True)):
        response = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)

    assert response.status_code == 502 and "rate limit" in response.json()["detail"]
    # The request ended without a commit; the app's own session closes and rolls back here
    # (the test shares one session, so do that by hand).
    await db_session.rollback()
    used_after = (await db_session.execute(select(UsageQuota.credits_used).where(UsageQuota.doctor_id == doctor_id))).scalar_one()
    assert used_after == used_before


@pytest.mark.asyncio
async def test_a_marathi_project_translates_its_disclaimer_too(client: AsyncClient, db_session: AsyncSession):
    headers, _, body = await _studio(client, db_session, "sarvam-marathi@example.com", approve=False)
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    headers = await _web(client, "sarvam-marathi@example.com")
    prefs = await client.patch(
        "/api/v1/settings", json={"disclaimer_text": "Educational only.", "preferred_languages": ["marathi"]}, headers=headers
    )
    assert prefs.json()["preferred_languages"] == ["English", "Marathi"]
    project = await client.post(
        "/api/v1/projects",
        json={"name": "BP", "topic": "Blood pressure basics", "content_type": "Carousel", "language": "Marathi"},
        headers=headers,
    )
    assert project.status_code == 201, project.text
    translator = _Translator()

    with _use(translator):
        approved = await client.post(f"/api/v1/projects/{project.json()['id']}/strategy/approve", headers=headers)
    assert approved.status_code == 200, approved.text
    caption = next(a for a in approved.json()["assets"] if a["key"] == "caption")["content"]["caption"]
    assert caption.startswith("[sarvam Marathi] ") and caption.endswith("[sarvam Marathi] Educational only.")
    assert set(translator.calls) == {("English", "Marathi")}

    workspace = await client.get(f"/api/v1/studio/projects/{project.json()['id']}", headers=headers)
    assert [v["language"] for v in workspace.json()["variants"]] == ["English", "Hindi", "Marathi"]


@pytest.mark.asyncio
async def test_only_english_hindi_and_marathi_are_offered(client: AsyncClient, db_session: AsyncSession):
    headers, _, body = await _studio(client, db_session, "three-languages@example.com", approve=False)
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    headers = await _web(client, "three-languages@example.com")
    tamil = await client.post(
        "/api/v1/projects", json={"name": "BP", "topic": "BP", "content_type": "Carousel", "language": "Tamil"}, headers=headers
    )
    assert tamil.status_code == 422
    prefs = await client.patch("/api/v1/settings", json={"preferred_languages": ["Tamil"]}, headers=headers)
    assert prefs.status_code == 400 and "Hindi" in prefs.json()["detail"]
