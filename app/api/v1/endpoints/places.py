"""Clinic search for the sign-up flow's "Where do you practise?" step.

Looks the typed clinic name up with Google Places API (New) Text Search and returns the
name, address and phone of the best matches, biased to India. Needs GOOGLE_PLACES_API_KEY;
without it (or when Google fails) the answer is an empty list with `available: false`, and
the app lets the doctor type the details in instead.
"""

import logging
import re
from typing import Annotated

import httpx
from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.core.config import settings
from app.core.deps import CurrentDoctor
from app.core.rate_limit import limit

router = APIRouter(prefix="/places", tags=["places"])
logger = logging.getLogger(__name__)

_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
_FIELDS = "places.id,places.displayName,places.formattedAddress,places.nationalPhoneNumber,places.internationalPhoneNumber"
_MAX_RESULTS = 5


class PlaceOut(BaseModel):
    id: str
    name: str
    address: str
    phone: str | None = None
    """The number without the +91 country code (the app shows +91 itself), when Google has one."""


class PlaceSearchOut(BaseModel):
    available: bool
    """False when the search isn't set up (no API key) or Google didn't answer."""
    results: list[PlaceOut]


def _local_phone(place: dict) -> str | None:
    """Indian numbers without +91 or the trunk 0: "022 2640 0000" -> "22 2640 0000"."""
    international = place.get("internationalPhoneNumber") or ""
    if international.startswith("+91"):
        return international[3:].strip() or None
    national = (place.get("nationalPhoneNumber") or "").strip()
    return re.sub(r"^0\s*", "", national) or None


@router.get("/search", response_model=PlaceSearchOut)
async def search_places(
    doctor: CurrentDoctor, q: Annotated[str, Query(min_length=3, max_length=120)]
) -> PlaceSearchOut:
    if not settings.google_places_api_key:
        return PlaceSearchOut(available=False, results=[])
    await limit("places-search", str(doctor.id), 60, 3600)
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(
                _SEARCH_URL,
                headers={"X-Goog-Api-Key": settings.google_places_api_key, "X-Goog-FieldMask": _FIELDS},
                json={"textQuery": q.strip(), "regionCode": "IN", "languageCode": "en", "pageSize": _MAX_RESULTS},
            )
            response.raise_for_status()
            places = response.json().get("places", [])
    except (httpx.HTTPError, ValueError):
        logger.warning("Clinic search failed", exc_info=True)
        return PlaceSearchOut(available=False, results=[])
    results = [
        PlaceOut(
            id=place.get("id", ""),
            name=(place.get("displayName") or {}).get("text", "").strip(),
            address=(place.get("formattedAddress") or "").strip(),
            phone=_local_phone(place),
        )
        for place in places[:_MAX_RESULTS]
    ]
    return PlaceSearchOut(available=True, results=[r for r in results if r.name])
