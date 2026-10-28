import asyncio
import smtplib
import ssl
from collections.abc import Sequence
from email.message import EmailMessage

from app.services.email_templates import InlineImage
from app.services.providers.email.base import EmailProvider


class SmtpEmailProvider(EmailProvider):
    """Plain SMTP via the standard library - works with any SMTP relay (your mail host,
    Amazon SES SMTP, SendGrid SMTP...), no extra dependency. Port 465 uses implicit TLS;
    any other port upgrades with STARTTLS when `use_tls` is set."""

    def __init__(
        self, host: str, port: int, username: str | None, password: str | None, sender: str, use_tls: bool = True
    ) -> None:
        self._host, self._port = host, port
        self._username, self._password = username, password
        self._sender, self._use_tls = sender, use_tls

    def _send_sync(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        if self._port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(self._host, self._port, timeout=20, context=context)
        else:
            server = smtplib.SMTP(self._host, self._port, timeout=20)
        with server:
            if self._use_tls and self._port != 465:
                server.starttls(context=context)
            if self._username:
                server.login(self._username, self._password or "")
            server.send_message(message)

    async def send(
        self, to: str, subject: str, text: str, html: str | None = None, images: Sequence[InlineImage] = (),
    ) -> None:
        # multipart/alternative: the plain text, then the HTML with its images alongside it
        # (multipart/related), so the logo shows without fetching anything.
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self._sender, to, subject
        message.set_content(text)
        if html:
            message.add_alternative(html, subtype="html")
            html_part = message.get_payload()[-1]
            for image in images:
                html_part.add_related(image.data, maintype="image", subtype=image.subtype, cid=f"<{image.cid}>")
        await asyncio.to_thread(self._send_sync, message)
