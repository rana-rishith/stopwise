"""ASGI middleware: request size limit and security response headers.

Keywords and short forms used in this file
------------------------------------------
ASGI  : Asynchronous Server Gateway Interface - how uvicorn talks to FastAPI
CSP   : Content Security Policy - which sources a page may load scripts, styles, images from
413   : HTTP "Payload Too Large"
nosniff : X-Content-Type-Options header that stops browsers guessing file types
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import json

MAX_BODY_BYTES = 8 * 1024 * 1024  # 3 photos x 1 MB + signature + form fields, or a CSV up to 5 MB

CSP = "; ".join(
    [
        "default-src 'self'",
        # Leaflet from unpkg (version pinned, integrity-checked); inline handlers in templates
        "script-src 'self' 'unsafe-inline' https://unpkg.com",
        "style-src 'self' 'unsafe-inline' https://unpkg.com https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        # map tiles (OpenStreetMap), Leaflet's own icons, signature/photo previews
        "img-src 'self' data: blob: https://tile.openstreetmap.org https://unpkg.com",
        "connect-src 'self'",
        "worker-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
    ]
)


class RequestTooLarge(Exception):
    """Raised while reading a body that is bigger than the limit."""


class BodyLimitMiddleware:
    """Refuse oversized request bodies before they are parsed (SEC-8).

    Checks Content-Length up front, and also counts streamed bytes for
    requests without it (chunked uploads)."""

    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES):
        """Wrap the ASGI app with a byte limit."""
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        """Pass small requests through; answer 413 for large ones."""
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        length = headers.get(b"content-length")
        if length is not None and length.isdigit() and int(length) > self.max_bytes:
            return await _too_large(send, self.max_bytes)
        seen = 0

        async def limited_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    raise RequestTooLarge()
            return message

        try:
            await self.app(scope, limited_receive, send)
        except RequestTooLarge:
            await _too_large(send, self.max_bytes)


async def _too_large(send, limit: int) -> None:
    """Send a 413 JSON response."""
    body = json.dumps({"detail": f"Upload too large; the limit is {limit // (1024 * 1024)} MB."}).encode()
    await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})


class SecurityHeadersMiddleware:
    """Add defensive headers to every response (clickjacking, MIME sniffing, CSP)."""

    def __init__(self, app):
        """Wrap the ASGI app."""
        self.app = app

    async def __call__(self, scope, receive, send):
        """Inject the headers into the response start message."""
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                names = {k.lower() for k, _ in headers}
                extra = [
                    (b"x-frame-options", b"DENY"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"same-origin"),
                    (b"permissions-policy", b"camera=(self), geolocation=(self), microphone=()"),
                ]
                if not scope["path"].startswith("/api/docs"):  # Swagger UI loads its own CDN assets
                    extra.append((b"content-security-policy", CSP.encode()))
                headers += [(k, v) for k, v in extra if k not in names]
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)
