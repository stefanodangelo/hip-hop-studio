"""Phone access over the home network.

`hhs serve --lan` listens on every network interface and asks for an access token from any
device that is not the PC itself. The token travels once in the link (`?token=...`); the
browser then keeps it in a cookie. This is a guard against a neighbour or a guest on the
Wi-Fi, not a defence against someone who can read the network traffic: the link is plain
http."""

from __future__ import annotations

import hmac
import secrets
import socket
from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response

COOKIE = "hhs_token"
LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}
LOCKED_PAGE = (
    "HipHop Studio is locked. Open the link that `hhs serve --lan` printed on the PC: "
    "it ends with ?token=... and unlocks this device."
)


def new_token() -> str:
    return secrets.token_urlsafe(12)


def lan_address() -> str | None:
    """The PC's address on the home network, or None when it cannot be found. No packet is
    sent: connecting a UDP socket only picks the outgoing interface."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
    except OSError:
        return None
    return None if ip.startswith("127.") else ip


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def token_guard(
    token: str,
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """An http middleware function. The PC itself never needs the token."""

    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        client = request.client.host if request.client else ""
        if client in LOOPBACK:
            return await call_next(request)
        given = request.query_params.get("token")
        if given is not None and _same(given, token):
            # Drop the token from the address bar and keep it in a cookie.
            query = [(k, v) for k, v in request.query_params.multi_items() if k != "token"]
            target = request.url.path + (
                "?" + "&".join(f"{k}={v}" for k, v in query) if query else ""
            )
            redirect = RedirectResponse(target, status_code=303)
            redirect.set_cookie(
                COOKIE, token, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30
            )
            return redirect
        cookie = request.cookies.get(COOKIE)
        header = request.headers.get("x-hhs-token")
        if (cookie and _same(cookie, token)) or (header and _same(header, token)):
            return await call_next(request)
        if request.url.path.startswith(("/api", "/jobs", "/engines", "/health")):
            return JSONResponse({"detail": "locked: open the link from the PC"}, status_code=401)
        return PlainTextResponse(LOCKED_PAGE, status_code=401)

    return guard
