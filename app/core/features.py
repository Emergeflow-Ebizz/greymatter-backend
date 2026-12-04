"""Switches for features the web app no longer offers (see the matching values in
app/core/config.py). A switched-off feature is refused for new work only: content made
with it before keeps loading, regenerating and exporting as it did."""

from collections.abc import Iterable

from app.core.config import settings
from app.models.enums import ContentType


def unoffered_content_types(content_types: Iterable[ContentType]) -> list[ContentType]:
    """The ones a new project can't use, in the order given."""
    disabled = {name.strip().lower() for name in settings.disabled_content_types}
    return [
        t for t in content_types
        if t.value.lower() in disabled or (t == ContentType.ALL and not settings.all_content_type_enabled)
    ]


def check_content_types_offered(content_types: Iterable[ContentType]) -> None:
    """Raises ValueError (a 422 from a request schema) naming the switched-off types."""
    unoffered = list(dict.fromkeys(unoffered_content_types(content_types)))
    if unoffered:
        names = ", ".join(t.value for t in unoffered)
        verb = "is" if len(unoffered) == 1 else "are"
        raise ValueError(f"{names} {verb} not offered right now. Choose another content type.")


def content_type_offered(content_type: ContentType) -> bool:
    """False for a switched-off type: no new project, default format or template of it."""
    return content_type.value.lower() not in {name.strip().lower() for name in settings.disabled_content_types}
