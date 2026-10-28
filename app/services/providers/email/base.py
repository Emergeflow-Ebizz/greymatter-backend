from abc import ABC, abstractmethod
from collections.abc import Sequence

from app.services.email_templates import InlineImage


class EmailProvider(ABC):
    """Transactional email backend, selected via the EMAIL_PROVIDER env var."""

    @abstractmethod
    async def send(
        self, to: str, subject: str, text: str, html: str | None = None, images: Sequence[InlineImage] = (),
    ) -> None:
        """Deliver one email: `text` always (the plain version), plus `html` with its inline
        `images` (referenced as cid:<image.cid>) when given. Raises on failure so callers
        can report it."""
