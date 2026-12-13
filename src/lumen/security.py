"""Token and Origin/Host checks. Stops CSRF and DNS rebinding against the local API."""

from __future__ import annotations

import secrets

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

TOKEN_HEADER = "x-lumen-token"
TOKEN_COOKIE = "lumen_token"
VITE_PORT = 5173
LOOPBACK_NAMES = ("127.0.0.1", "localhost")


def allowed_hosts(port: int, dev: bool) -> set[str]:
    """Host header values (host:port) the server answers to."""
    ports = [port] + ([VITE_PORT] if dev else [])
    return {f"{name}:{p}" for name in LOOPBACK_NAMES for p in ports}


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, token: str, port: int, dev: bool = False) -> None:
        super().__init__(app)
        self.token = token
        self.hosts = allowed_hosts(port, dev)
        self.origins = {f"http://{h}" for h in self.hosts}

    def _valid_token(self, candidate: str | None) -> bool:
        return candidate is not None and secrets.compare_digest(candidate, self.token)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.headers.get("host", "") not in self.hosts:
            return JSONResponse({"detail": "bad host"}, status_code=403)
        origin = request.headers.get("origin")
        if origin is not None and origin not in self.origins:
            return JSONResponse({"detail": "bad origin"}, status_code=403)

        url_token = request.query_params.get("token")
        if request.url.path.startswith("/api/"):
            supplied = request.headers.get(TOKEN_HEADER) or request.cookies.get(TOKEN_COOKIE)
            if not self._valid_token(supplied):
                return JSONResponse({"detail": "invalid token"}, status_code=401)

        response = await call_next(request)
        if self._valid_token(url_token):
            response.set_cookie(
                TOKEN_COOKIE, self.token, httponly=True, samesite="strict", path="/"
            )
        return response
