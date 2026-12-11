"""HTTP hardening shared by every route: security headers, a request body size cap, and a
log filter that keeps keys, tokens and sign-in codes out of the logs."""

import json
import logging
import re

from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_REQUEST_BYTES = 8 * 1024 * 1024
"""Largest request body accepted (the biggest upload is a 5MB studio image, plus form overhead)."""
MAX_JSON_BYTES = 1024 * 1024
"""Largest JSON body: no JSON route needs more than a carousel's slides."""

_API_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
    (b"cross-origin-resource-policy", b"cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
]
_HSTS = (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
_DOCS_PATHS = ("/docs", "/redoc")


class SecurityHeadersMiddleware:
    """Adds the headers to every response. API answers are JSON or images, never pages, so
    the policy allows nothing to run or frame them. The docs pages (development only) need
    scripts, so they keep their own defaults."""

    def __init__(self, app: ASGIApp, hsts: bool) -> None:
        self.app, self.hsts = app, hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_docs = scope.get("path", "").startswith(_DOCS_PATHS)

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                extra = [h for h in _API_HEADERS if not (is_docs and h[0] == b"content-security-policy")]
                if self.hsts:
                    extra.append(_HSTS)
                headers += [h for h in extra if h[0] not in present]
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, with_headers)


class BodySizeLimitMiddleware:
    """Refuses a body over the limit with 413 before reading it all: on its declared length
    when it has one, else as soon as the streamed bytes pass the limit."""

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_REQUEST_BYTES, max_json_bytes: int = MAX_JSON_BYTES) -> None:
        self.app, self.max_bytes, self.max_json_bytes = app, max_bytes, max_json_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        is_json = headers.get(b"content-type", b"").startswith(b"application/json")
        limit = self.max_json_bytes if is_json else self.max_bytes
        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > limit
            except ValueError:
                too_big = True
            if too_big:
                await _too_large(send, limit)
                return

        seen = 0

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise BodyTooLargeError()
            return message

        try:
            await self.app(scope, counted, send)
        except BodyTooLargeError:
            await _too_large(send, limit)


class BodyTooLargeError(Exception):
    pass


async def _too_large(send: Send, limit: int) -> None:
    body = json.dumps({
        "detail": f"That request is too large (the limit is {limit // (1024 * 1024)}MB).",
        "code": "too_large",
    }).encode()
    await send({
        "type": "http.response.start", "status": 413,
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
    })
    await send({"type": "http.response.body", "body": body})


# --- Log redaction -----------------------------------------------------------------------------

_REDACTIONS = [
    # Query parameters and JSON or form fields that carry secrets.
    (re.compile(r"(?i)\b(api[_-]?key|apikey|token|access_token|refresh_token|password|secret|code|signature|x-amz-signature|x-amz-credential)=([^&\s\"']+)"), r"\1=[redacted]"),
    (re.compile(r'(?i)"(api[_-]?key|apikey|token|access_token|refresh_token|password|new_password|current_password|secret|code)"\s*:\s*"[^"]*"'), r'"\1": "[redacted]"'),
    # Bearer tokens, JWTs and provider key shapes.
    (re.compile(r"(?i)bearer\s+[a-z0-9._\-]+"), "Bearer [redacted]"),
    (re.compile(r"\beyJ[a-zA-Z0-9_\-]+\.[a-zA-Z0-9_\-]+\.[a-zA-Z0-9_\-]+"), "[redacted-jwt]"),
    (re.compile(r"\bsk-ant-[a-zA-Z0-9_\-]+"), "[redacted-key]"),
    (re.compile(r"\br8_[a-zA-Z0-9]+"), "[redacted-key]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted-key]"),
    # Approval and password-reset links carry their token in the path or fragment.
    (re.compile(r"(/approvals/review/|/review/|reset-password#token=)[A-Za-z0-9_\-.]+"), r"\1[redacted]"),
]


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFilter(logging.Filter):
    """Rewrites each record's final message (and exception text) with secrets masked."""

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn's access formatter unpacks (client, method, path, http version, status) from
        # record.args, so those keep their shape: each part masked on its own (the path carries
        # any query-string secrets).
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
            return True
        try:
            message = record.getMessage()
        except Exception:
            return True
        record.msg, record.args = redact(message), None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def install_log_redaction() -> None:
    """On the root handlers and every logger that propagates: uvicorn's access log included."""
    redacting = RedactingFilter()
    for name in ("", "app", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "anthropic"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactingFilter) for f in logger.filters):
            logger.addFilter(redacting)
        for handler in logger.handlers:
            if not any(isinstance(f, RedactingFilter) for f in handler.filters):
                handler.addFilter(redacting)
