"""Grey Matter's transactional emails: one branded layout for every code we send.

Each email has a plain-text part (for clients that don't show HTML, and for previews) and
an HTML part laid out with tables and inline styles, so it looks the same in Gmail, Outlook
and Apple Mail. The Grey Matter mark travels inside the email (an inline image referenced by
Content-ID), so it shows without the reader's client fetching anything from our server.

Styling follows the EmergeFlow design system: Sora headings and Manrope body text (with
safe fallbacks, since most mail clients don't load web fonts), cool neutrals, 14px card
corners, sentence case and short, direct copy."""

from dataclasses import dataclass, field
from html import escape
from pathlib import Path

PRODUCT_NAME = "Grey Matter"
TAGLINE = "Patient-education content for doctors"

LOGO_CID = "greymatter-mark"
_LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "greymatter-mark.png"

# EmergeFlow tokens (Neutral-900, Neutral-600, Neutral-25 and the cool line colour); the
# accent is the product blue used across the web app.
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
    body = f"""<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="margin:22px 0 0;">
          <tr><td align="center" style="background:{_ACCENT_TINT};border:1px solid {_ACCENT_LINE};border-radius:14px;padding:22px 12px;">
            <div style="font:700 36px/1 {_CODE_FONT};letter-spacing:0.32em;padding-left:0.32em;color:{_INK};">{escape(code)}</div>
            <div style="margin-top:10px;font:500 13px/1.4 {_BODY_FONT};color:{_SLATE};">Expires in {minutes} minutes</div>
          </td></tr>
        </table>
        {details_block}"""
    return _email(
        subject=subject, preheader=preheader, eyebrow=eyebrow, heading=heading, name=name, intro=intro, body=body,
        safety=safety, text_lines=text_lines,
        footer=(
            f"We sent this because of an action on your {PRODUCT_NAME} account. Never share this code: "
            f"{PRODUCT_NAME} will never ask you for it."
        ),
    )


def _email(
    *, subject: str, preheader: str, eyebrow: str, heading: str, name: str, intro: str, body: str, safety: str,
    footer: str, text_lines: list[str],
) -> Email:
    """The branded layout every email shares: the mark, a card with the eyebrow, heading,
    greeting and intro, then `body` (already-escaped HTML), the safety line and the footer."""
    who = _first_name(name)
    greeting = f"Hi {who}," if who else "Hi,"
    logo = _logo()
    mark = (
        f'<img src="cid:{LOGO_CID}" width="49" height="36" alt="" '
        'style="display:block;width:49px;height:36px;border:0;outline:none;" />'
        if logo else ""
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
        {body}
        <p style="margin:22px 0 0;font:400 13px/1.6 {_BODY_FONT};color:{_MUTED};">{escape(safety)}</p>
      </td></tr>
      <tr><td style="padding:20px 4px 0;font:400 12px/1.6 {_BODY_FONT};color:{_MUTED};">
        <strong style="color:{_SLATE};font-weight:600;">{PRODUCT_NAME}</strong> · {TAGLINE}<br>
        {escape(footer)}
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


def sign_in_email(name: str, code: str, minutes: int, device: str | None = None, passwordless: bool = False) -> Email:
    """A sign-in code: the second step of a two-factor sign-in, or (passwordless) the whole
    sign-in by email code. Says where it was asked for."""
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
        safety=(
            "Didn't try to sign in? Don't share this code. Nobody can sign in without it."
            if passwordless else "Didn't try to sign in? Don't share this code, and change your password from Settings."
        ),
        text_lines=[
            f"Your {PRODUCT_NAME} sign-in code is {code}.",
            *([f"Requested from: {device}."] if device else []),
            f"It expires in {minutes} minutes. "
            + ("If you didn't try to sign in, don't share it." if passwordless else "If you didn't try to sign in, change your password."),
        ],
    )


def approval_request_email(name: str, projects: list[str], url: str, days: int, message: str | None = None) -> Email:
    """Content waiting on the doctor's approval: the projects, an optional note from whoever
    sent it, and one button to the review page (no sign-in needed; the link is the key)."""
    count = len(projects)
    what = f"{count} pieces of content are" if count > 1 else "Your content is"
    rows = "".join(
        f'<tr><td style="padding:9px 0;border-top:1px solid {_LINE};font:600 14px/1.45 {_BODY_FONT};color:{_INK};">'
        f"{escape(project)}</td></tr>"
        for project in projects
    )
    note = (
        f'<p style="margin:18px 0 0;padding:12px 14px;background:{_PAGE};border-radius:10px;'
        f'font:400 14px/1.6 {_BODY_FONT};color:{_SLATE};white-space:pre-line;">{escape(message)}</p>'
        if message else ""
    )
    body = f"""{note}
        <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="margin:20px 0 0;">{rows}</table>
        <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="margin:24px 0 0;">
          <tr><td align="center">
            <a href="{escape(url)}" style="display:inline-block;background:{_ACCENT};color:#FFFFFF;text-decoration:none;border-radius:12px;padding:15px 34px;font:700 16px/1 {_BODY_FONT};">Review content</a>
          </td></tr>
          <tr><td align="center" style="padding-top:12px;font:500 13px/1.4 {_BODY_FONT};color:{_SLATE};">The link works for {days} days</td></tr>
        </table>"""
    return _email(
        subject=f"{what} ready for your approval" if count > 1 else f"Approve your content: {projects[0]}",
        preheader=f"Review and approve {count} item{'s' if count > 1 else ''} on {PRODUCT_NAME}.",
        eyebrow="Approval needed",
        heading=f"{what} ready for your approval",
        name=name,
        intro=(
            "Take a look before it goes out. Approve each one, or tell us what to change and it goes back "
            "for editing."
        ),
        body=body,
        safety="If the button doesn't work, copy this link into your browser: " + url,
        footer=(
            f"We sent this because someone asked for your approval on {PRODUCT_NAME}. Anyone with this link can "
            "review this content, so please don't forward it."
        ),
        text_lines=[
            f"{what} ready for your approval on {PRODUCT_NAME}:",
            *[f"- {project}" for project in projects],
            *(["", f"Note: {message}"] if message else []),
            "",
            f"Review content: {url}",
            f"The link works for {days} days. Please don't forward it: anyone with it can review this content.",
        ],
    )


def _button(url: str, label: str) -> str:
    return f"""<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="margin:24px 0 0;">
          <tr><td align="center">
            <a href="{escape(url)}" style="display:inline-block;background:{_ACCENT};color:#FFFFFF;text-decoration:none;border-radius:12px;padding:15px 34px;font:700 16px/1 {_BODY_FONT};">{escape(label)}</a>
          </td></tr>
        </table>"""


def account_exists_email(name: str, sign_in_url: str, reset_url: str) -> Email:
    """Sign-up with an address that already has an account. The sign-up form answers the
    same either way, so only the address's owner learns the account exists."""
    return _email(
        subject=f"You already have a {PRODUCT_NAME} account",
        preheader=f"Someone tried to sign up for {PRODUCT_NAME} with this email.",
        eyebrow="Account already exists",
        heading=f"You already have a {PRODUCT_NAME} account",
        name=name,
        intro="Someone, hopefully you, tried to create a new account with this email. Sign in instead, or reset your password if you've forgotten it.",
        body=_button(sign_in_url, "Sign in"),
        safety=f"Forgot your password? Reset it here: {reset_url}",
        footer="If this wasn't you, you can ignore this email. Your account hasn't changed.",
        text_lines=[
            f"Someone tried to create a {PRODUCT_NAME} account with this email, which already has one.",
            f"Sign in: {sign_in_url}",
            f"Reset your password: {reset_url}",
            "If this wasn't you, you can ignore this email.",
        ],
    )


def no_account_email(sign_up_url: str) -> Email:
    """A sign-in code was asked for an address with no account. The sign-in form answers the
    same either way, so only the address's owner learns there is no account."""
    return _email(
        subject=f"No {PRODUCT_NAME} account uses this email",
        preheader=f"Someone asked for a {PRODUCT_NAME} sign-in code for this email.",
        eyebrow="No account found",
        heading=f"There's no {PRODUCT_NAME} account for this email",
        name="there",
        intro="Someone, hopefully you, asked for a sign-in code with this email, but no account uses it. Sign up in a minute, or sign in with the email you registered with.",
        body=_button(sign_up_url, "Sign up"),
        safety="Signed up with a different email? Use that one to sign in.",
        footer="If this wasn't you, you can ignore this email.",
        text_lines=[
            f"Someone asked for a {PRODUCT_NAME} sign-in code with this email, but no account uses it.",
            f"Sign up: {sign_up_url}",
            "If this wasn't you, you can ignore this email.",
        ],
    )


def password_sign_in_email(name: str, sign_in_url: str) -> Email:
    """A sign-in code was asked for an account with two-step sign-in on. An emailed code
    alone would skip the password, so no code is sent; the sign-in form answers the same
    either way, so only the address's owner learns why."""
    return _email(
        subject=f"Sign in to {PRODUCT_NAME} with your password",
        preheader=f"Someone asked for a {PRODUCT_NAME} sign-in code for this email.",
        eyebrow="Two-step sign-in is on",
        heading="Sign in with your password",
        name=name,
        intro="Someone, hopefully you, asked for an email sign-in code. Your account has two-step sign-in turned on, so it needs your password first. Sign in with your password and we'll then email you a code.",
        body=_button(sign_in_url, "Sign in"),
        safety="Never share your password or sign-in codes with anyone.",
        footer="If this wasn't you, you can ignore this email. Your account hasn't changed.",
        text_lines=[
            f"Someone asked for a {PRODUCT_NAME} sign-in code with this email.",
            "Your account has two-step sign-in on, so it needs your password first, then a code.",
            f"Sign in: {sign_in_url}",
            "If this wasn't you, you can ignore this email.",
        ],
    )


def password_reset_email(name: str, url: str, minutes: int) -> Email:
    """A link to choose a new password. Single use: it stops working once the password changes."""
    return _email(
        subject=f"Reset your {PRODUCT_NAME} password",
        preheader=f"Choose a new {PRODUCT_NAME} password. The link works for {minutes} minutes.",
        eyebrow="Password reset",
        heading="Choose a new password",
        name=name,
        intro=f"Use the button to choose a new password. The link works for {minutes} minutes and only once.",
        body=_button(url, "Reset password"),
        safety="Didn't ask for this? You can ignore this email; your password stays the same.",
        footer="Resetting your password signs you out on every device.",
        text_lines=[
            f"Choose a new {PRODUCT_NAME} password: {url}",
            f"The link works for {minutes} minutes and only once.",
            "If you didn't ask for this, ignore this email.",
        ],
    )


def password_changed_email(name: str) -> Email:
    """Sent after a password change or reset, so a change the owner didn't make is noticed."""
    return _email(
        subject=f"Your {PRODUCT_NAME} password was changed",
        preheader=f"Your {PRODUCT_NAME} password was just changed.",
        eyebrow="Security notice",
        heading="Your password was changed",
        name=name,
        intro="Your password was just changed, and other devices were signed out.",
        body="",
        safety="If you didn't do this, reset your password now and contact support.",
        footer="We send this for every password change.",
        text_lines=["Your password was just changed, and other devices were signed out.",
                    "If you didn't do this, reset your password now."],
    )


def two_factor_off_email(name: str) -> Email:
    return _email(
        subject=f"Two-factor sign-in was turned off on {PRODUCT_NAME}",
        preheader="Two-factor sign-in was turned off for your account.",
        eyebrow="Security notice",
        heading="Two-factor sign-in is off",
        name=name,
        intro="Two-factor sign-in was just turned off. Signing in now needs only your password.",
        body="",
        safety="If you didn't do this, change your password and turn two-factor sign-in back on.",
        footer="We send this whenever a security setting changes.",
        text_lines=["Two-factor sign-in was just turned off for your account.",
                    "If you didn't do this, change your password and turn it back on."],
    )
