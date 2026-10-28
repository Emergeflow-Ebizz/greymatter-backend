"""DoCore's transactional emails: one branded layout for every code we send.

Each email has a plain-text part (for clients that don't show HTML, and for previews) and
an HTML part laid out with tables and inline styles, so it looks the same in Gmail, Outlook
and Apple Mail. The DoCore mark travels inside the email (an inline image referenced by
Content-ID), so it shows without the reader's client fetching anything from our server.

Styling follows the EmergeFlow design system: Sora headings and Manrope body text (with
safe fallbacks, since most mail clients don't load web fonts), cool neutrals, 14px card
corners, sentence case and short, direct copy."""

from dataclasses import dataclass, field
from html import escape
from pathlib import Path

PRODUCT_NAME = "DoCore"
TAGLINE = "Patient-education content for doctors"

LOGO_CID = "docore-mark"
_LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "docore-mark.png"

# EmergeFlow tokens (Neutral-900, Neutral-600, Neutral-25 and the cool line colour); the
# accent is DoCore's own blue, the colour of its mark.
_INK = "#111928"
_SLATE = "#44546A"
_MUTED = "#667085"
_PAGE = "#F4F6FA"
_LINE = "#E3E8EF"
_ACCENT = "#024BE5"
_ACCENT_TINT = "#EEF3FE"
_ACCENT_LINE = "#D3E0FB"
_HEADING_FONT = "Sora, 'Segoe UI', Helvetica, Arial, sans-serif"
_BODY_FONT = "Manrope, 'Segoe UI', Helvetica, Arial, sans-serif"
_CODE_FONT = "'JetBrains Mono', 'SFMono-Regular', Consolas, 'Courier New', monospace"


@dataclass(frozen=True)
class InlineImage:
    cid: str
    data: bytes
    subtype: str = "png"


@dataclass(frozen=True)
class Email:
    subject: str
    text: str
    html: str
    images: list[InlineImage] = field(default_factory=list)


def _logo() -> list[InlineImage]:
    try:
        return [InlineImage(cid=LOGO_CID, data=_LOGO_PATH.read_bytes())]
    except FileNotFoundError:  # the email still goes out, just without the mark
        return []


def _first_name(name: str) -> str:
    name = (name or "").strip()
    return name if name and name.lower() != "there" else ""


def _code_email(
    *, subject: str, preheader: str, eyebrow: str, heading: str, name: str, intro: str, code: str,
    minutes: int, details: list[tuple[str, str]], safety: str, text_lines: list[str],
) -> Email:
    who = _first_name(name)
    greeting = f"Hi {who}," if who else "Hi,"
    logo = _logo()
    mark = (
        f'<img src="cid:{LOGO_CID}" width="40" height="36" alt="" '
        'style="display:block;width:40px;height:36px;border:0;outline:none;" />'
        if logo else ""
    )
    detail_rows = "".join(
        f'<tr><td style="padding:3px 0;font:500 13px/1.5 {_BODY_FONT};color:{_MUTED};width:110px;">{escape(label)}</td>'
        f'<td style="padding:3px 0;font:600 13px/1.5 {_BODY_FONT};color:{_INK};">{escape(value)}</td></tr>'
        for label, value in details
    )
    details_block = (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'style="margin:22px 0 0;border-top:1px solid {_LINE};padding-top:14px;">{detail_rows}</table>'
        if details else ""
    )
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light only">
<title>{escape(subject)}</title>
</head>
<body style="margin:0;padding:0;background:{_PAGE};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{_PAGE};">{escape(preheader)}</div>
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background:{_PAGE};">
  <tr><td align="center" style="padding:36px 16px;">
    <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:520px;">
      <tr><td style="padding:0 4px 18px;">
        <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
          <td style="vertical-align:middle;padding-right:10px;">{mark}</td>
          <td style="vertical-align:middle;font:700 22px/1 {_HEADING_FONT};letter-spacing:-0.02em;color:{_INK};">{PRODUCT_NAME}</td>
        </tr></table>
      </td></tr>
      <tr><td style="background:#FFFFFF;border:1px solid {_LINE};border-top:4px solid {_ACCENT};border-radius:14px;padding:30px 32px 28px;">
        <div style="font:700 11px/1 {_BODY_FONT};letter-spacing:0.14em;text-transform:uppercase;color:{_ACCENT};">{escape(eyebrow)}</div>
        <h1 style="margin:10px 0 0;font:700 24px/1.25 {_HEADING_FONT};letter-spacing:-0.01em;color:{_INK};">{escape(heading)}</h1>
        <p style="margin:18px 0 0;font:400 15px/1.6 {_BODY_FONT};color:{_INK};">{escape(greeting)}</p>
        <p style="margin:8px 0 0;font:400 15px/1.6 {_BODY_FONT};color:{_SLATE};">{escape(intro)}</p>
        <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="margin:22px 0 0;">
          <tr><td align="center" style="background:{_ACCENT_TINT};border:1px solid {_ACCENT_LINE};border-radius:14px;padding:22px 12px;">
            <div style="font:700 36px/1 {_CODE_FONT};letter-spacing:0.32em;padding-left:0.32em;color:{_INK};">{escape(code)}</div>
            <div style="margin-top:10px;font:500 13px/1.4 {_BODY_FONT};color:{_SLATE};">Expires in {minutes} minutes</div>
          </td></tr>
        </table>
        {details_block}
        <p style="margin:22px 0 0;font:400 13px/1.6 {_BODY_FONT};color:{_MUTED};">{escape(safety)}</p>
      </td></tr>
      <tr><td style="padding:20px 4px 0;font:400 12px/1.6 {_BODY_FONT};color:{_MUTED};">
        <strong style="color:{_SLATE};font-weight:600;">{PRODUCT_NAME}</strong> · {TAGLINE}<br>
        We sent this because of an action on your {PRODUCT_NAME} account. Never share this code: {PRODUCT_NAME} will never ask you for it.
      </td></tr>
    </table>
  </td></tr>
</table>
</body>
</html>"""
    text = "\n".join([greeting, "", *text_lines, "", f"{PRODUCT_NAME} · {TAGLINE}"])
    return Email(subject=subject, text=text, html=html, images=logo)


def verification_email(name: str, code: str, minutes: int) -> Email:
    """Sign-up: confirm the email address to finish creating the account."""
    return _code_email(
        subject=f"Your {PRODUCT_NAME} verification code: {code}",
        preheader=f"Use {code} to finish creating your {PRODUCT_NAME} account.",
        eyebrow="Confirm your email",
        heading=f"Welcome to {PRODUCT_NAME}",
        name=name,
        intro=f"Enter this code in {PRODUCT_NAME} to confirm your email and finish creating your account.",
        code=code,
        minutes=minutes,
        details=[],
        safety=f"Didn't sign up for {PRODUCT_NAME}? You can ignore this email; no account is created without the code.",
        text_lines=[
            f"Your {PRODUCT_NAME} verification code is {code}.",
            f"Enter it in the app within {minutes} minutes to finish creating your account.",
            f"If you didn't sign up for {PRODUCT_NAME}, you can ignore this email.",
        ],
    )


def sign_in_email(name: str, code: str, minutes: int, device: str | None = None) -> Email:
    """Two-factor sign-in: the code for a new sign-in, and where it was asked for."""
    return _code_email(
        subject=f"Your {PRODUCT_NAME} sign-in code: {code}",
        preheader=f"Use {code} to finish signing in to {PRODUCT_NAME}.",
        eyebrow="Sign-in code",
        heading=f"Finish signing in to {PRODUCT_NAME}",
        name=name,
        intro="Someone, hopefully you, is signing in to your account. Enter this code to continue.",
        code=code,
        minutes=minutes,
        details=[("Device", device)] if device else [],
        safety="Didn't try to sign in? Don't share this code, and change your password from Settings.",
        text_lines=[
            f"Your {PRODUCT_NAME} sign-in code is {code}.",
            *([f"Requested from: {device}."] if device else []),
            f"It expires in {minutes} minutes. If you didn't try to sign in, change your password.",
        ],
    )
