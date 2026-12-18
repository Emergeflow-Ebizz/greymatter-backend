from unittest.mock import MagicMock, patch

import pytest

from app.services.providers.email import mock_provider
from app.services.providers.email.mock_provider import MockEmailProvider
from app.services.providers.email.smtp_provider import SmtpEmailProvider


@pytest.mark.asyncio
async def test_mock_provider_records_and_writes_the_dev_outbox(tmp_path):
    outbox = tmp_path / "outbox.log"
    with patch.object(mock_provider, "OUTBOX_PATH", outbox):
        provider = MockEmailProvider()
        await provider.send("doc@example.com", "Your code: 123456", "Your code is 123456.")
    assert provider.sent == [{"to": "doc@example.com", "subject": "Your code: 123456", "text": "Your code is 123456.", "html": None}]
    assert "123456" in outbox.read_text(encoding="utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize(("port", "ssl_class", "starttls"), [(587, "SMTP", True), (465, "SMTP_SSL", False)])
async def test_smtp_provider_uses_tls_and_logs_in(port: int, ssl_class: str, starttls: bool):
    server = MagicMock()
    server.__enter__.return_value = server
    with patch(f"app.services.providers.email.smtp_provider.smtplib.{ssl_class}", return_value=server) as connect:
        provider = SmtpEmailProvider("smtp.test", port, "user", "pass", "Grey Matter <no-reply@test>")
        await provider.send("doc@example.com", "Subject", "Body")

    assert connect.call_args.args[:2] == ("smtp.test", port)
    assert server.starttls.called is starttls
    server.login.assert_called_once_with("user", "pass")
    message = server.send_message.call_args.args[0]
    assert message["To"] == "doc@example.com" and message["From"] == "Grey Matter <no-reply@test>"
    assert message.get_content().strip() == "Body"



@pytest.mark.asyncio
async def test_smtp_sends_the_html_with_its_logo_inside_and_a_plain_fallback():
    from app.services.email_templates import sign_in_email

    email = sign_in_email("Dr. Kavya Rao", "305716", 10, device="Chrome on Windows")
    server = MagicMock()
    server.__enter__.return_value = server
    with patch("app.services.providers.email.smtp_provider.smtplib.SMTP", return_value=server):
        provider = SmtpEmailProvider("smtp.test", 587, "user", "pass", "Grey Matter <no-reply@test>")
        await provider.send("doc@example.com", email.subject, email.text, html=email.html, images=email.images)

    message = server.send_message.call_args.args[0]
    assert message.get_content_type() == "multipart/alternative"
    plain, related = message.get_payload()
    assert plain.get_content_type() == "text/plain" and "305716" in plain.get_content()
    assert related.get_content_type() == "multipart/related"
    html, logo = related.get_payload()
    assert html.get_content_type() == "text/html" and 'src="cid:greymatter-mark"' in html.get_content()
    assert logo.get_content_type() == "image/png" and logo["Content-ID"] == "<greymatter-mark>"
    assert logo.get_payload(decode=True)[:4] == bytes([0x89]) + b"PNG"


@pytest.mark.asyncio
async def test_the_mock_writes_a_browser_preview_with_the_logo_inlined(tmp_path):
    from app.services.email_templates import verification_email

    email = verification_email("Dr. Kavya Rao", "482917", 10)
    with patch.object(mock_provider, "OUTBOX_PATH", tmp_path / "outbox.log"),             patch.object(mock_provider, "PREVIEW_PATH", tmp_path / "latest.html"):
        await MockEmailProvider().send("doc@example.com", email.subject, email.text, html=email.html, images=email.images)
    preview = (tmp_path / "latest.html").read_text(encoding="utf-8")
    assert "data:image/png;base64," in preview and "cid:" not in preview and "482917" in preview
