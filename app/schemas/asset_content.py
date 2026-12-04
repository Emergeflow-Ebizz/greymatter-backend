"""What a manual edit (PATCH /projects/{id}/assets/{key}) may save into an asset.

Each asset key has a schema for the fields the apps edit, with length limits. Fields the
schema doesn't name are kept (older content carries a few), but only as bounded plain JSON.
Image URLs are the server's: an edit may keep, drop or reorder the ones the asset already
has, never add one. So content can't point at another doctor's stored file, which the API
would otherwise sign on the next read.
"""

import json
from typing import Annotated, Any

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.models.enums import AssetKey

MAX_CONTENT_BYTES = 200_000
_MAX_DEPTH = 8
_MAX_LIST = 200
_MAX_STRING = 10_000
_MAX_KEY = 100

Short = Annotated[str, Field(max_length=300)]
Long = Annotated[str, Field(max_length=5_000)]


class _Loose(BaseModel):
    model_config = ConfigDict(extra="allow")


class _Beat(_Loose):
    label: Annotated[str, Field(max_length=100)] = ""
    text: Annotated[str, Field(max_length=2_000)] = ""


class CaptionContent(_Loose):
    caption: Long = ""
    hashtags: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=60)


class ScriptContent(_Loose):
    beats: list[_Beat] = Field(default_factory=list, max_length=40)


class PostContent(_Loose):
    heading: Short = ""
    body: Long = ""
    urls: list[str] = Field(default_factory=list, max_length=20)


class ImagesContent(_Loose):
    urls: list[str] = Field(default_factory=list, max_length=20)


class CarouselContent(_Loose):
    slides: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


_SCHEMAS: dict[AssetKey, type[BaseModel]] = {
    AssetKey.CAPTION: CaptionContent,
    AssetKey.REEL: ScriptContent,
    AssetKey.SCRIPT: ScriptContent,
    AssetKey.POST: PostContent,
    AssetKey.IMAGES: ImagesContent,
    AssetKey.CAROUSEL: CarouselContent,
}


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


def _check_plain_json(value: Any, depth: int = 0) -> None:
    if depth > _MAX_DEPTH:
        raise _bad("That content is nested too deeply.")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > _MAX_KEY:
                raise _bad("That content has an invalid field name.")
            _check_plain_json(item, depth + 1)
    elif isinstance(value, list):
        if len(value) > _MAX_LIST:
            raise _bad("That content has too many items.")
        for item in value:
            _check_plain_json(item, depth + 1)
    elif isinstance(value, str):
        if len(value) > _MAX_STRING:
            raise _bad("A text in that content is too long.")
    elif value is not None and not isinstance(value, (bool, int, float)):
        raise _bad("That content has an unsupported value.")


def _url_fields(value: Any, found: set[str]) -> set[str]:
    """Every string held under a key named like a URL ("url", "urls", "image_url"...)."""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and "url" in key.lower():
                items = item if isinstance(item, list) else [item]
                found.update(i for i in items if isinstance(i, str))
            _url_fields(item, found)
    elif isinstance(value, list):
        for item in value:
            _url_fields(item, found)
    return found


def validate_asset_content(key: AssetKey, content: dict, previous: dict | None) -> dict:
    """The content to save, or a 422 naming what is wrong."""
    try:
        size = len(json.dumps(content))
    except (TypeError, ValueError) as exc:
        raise _bad("That content isn't valid JSON.") from exc
    if size > MAX_CONTENT_BYTES:
        raise _bad("That content is too large to save.")
    _check_plain_json(content)

    schema = _SCHEMAS.get(key)
    if schema is not None:
        try:
            schema.model_validate(content)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            raise _bad(f"{where}: {first['msg']}") from exc

    new_urls = _url_fields(content, set()) - {""}
    known_urls = _url_fields(previous or {}, set())
    if not new_urls <= known_urls:
        raise _bad("Images can't be added by editing; regenerate the asset or upload them in the Content Studio.")
    return content
