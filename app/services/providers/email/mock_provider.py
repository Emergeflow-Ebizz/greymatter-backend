import base64
import logging
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

from app.services.email_templates import InlineImage
from app.services.providers.email.base import EmailProvider

logger = logging.getLogger("medscribe.email")

OUTBOX_PATH = Path("./data/dev-outbox.log")
PREVIEW_PATH = Path("./data/dev-outbox-latest.html")
"""The last HTML email, with its images inlined: open it in a browser to see the design."""


class MockEmailProvider(EmailProvider):
    """Sends nothing. Each message is logged to the backend console and appended to
    ./data/dev-outbox.log (gitignored), so sign-in codes can be read during local testing.
    Never use it in production - it writes message bodies, including codes, to disk."""

    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    async def send(
        self, to: str, subject: str, text: str, html: str | None = None, images: Sequence[InlineImage] = (),
    ) -> None:
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html})
        logger.warning("[mock email] to=%s subject=%s\n%s", to, subject, text)
        OUTBOX_PATH.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with OUTBOX_PATH.open("a", encoding="utf-8") as outbox:
            outbox.write(f"--- {stamp}  to: {to}  subject: {subject}\n{text}\n\n")
        if html:
            preview = html
            for image in images:
                data = base64.b64encode(image.data).decode("ascii")
                preview = preview.replace(f"cid:{image.cid}", f"data:image/{image.subtype};base64,{data}")
            PREVIEW_PATH.write_text(preview, encoding="utf-8")
