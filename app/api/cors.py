"""Public browser access is independent of participant/admin authorization."""

import re

from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings

_LOCAL = re.compile(r"https?://(localhost|127\.0\.0\.1)(:\d+)?")
_PUBLIC = {
    "auth/challenge": {"POST"},
    "auth/login": {"POST"},
    "auth/refresh": {"POST"},
    "participants": {"POST"},
    "participants/me": {"GET", "PATCH"},
    "trustlines": {"GET", "POST"},
    "payments": {"GET", "POST"},
    "balance": {"GET"},
    "balance/debts": {"GET"},
    "equivalents": {"GET"},
    "integrity/summary": {"GET"},
}
_HEALTH = {"health", "healthz", "health/db"}


def _is_public(path: str, method: str) -> bool:
    if not path.startswith("/api/v1/"):
        return method == "GET" and path.removeprefix("/") in _HEALTH
    route = path.removeprefix("/api/v1/")
    if route in _HEALTH:
        return method == "GET"
    if re.fullmatch(r"payments/[^/]+", route):
        return method == "GET"
    if re.fullmatch(r"trustlines/[^/]+", route):
        return method in {"GET", "PATCH", "DELETE"}
    return method in _PUBLIC.get(route, ())


class BrowserAccess:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.local = CORSMiddleware(
            app,
            allow_origin_regex=_LOCAL.pattern,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )
        public = dict(
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID"],
        )
        self.public = CORSMiddleware(
            app, allow_origins=settings.CORS_PUBLIC_API_ORIGINS, **public
        )
        self.discovery = CORSMiddleware(app, allow_origins=["*"], **public)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        target = self.app
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            path, method = scope["path"], scope["method"]
            if method == "OPTIONS":
                method = headers.get("access-control-request-method", "")
            if path == "/api/v1/hub-info" and method == "GET":
                target = self.discovery
            elif origin and _LOCAL.fullmatch(origin):
                target = self.local
            elif origin and _is_public(path, method):
                target = self.public
        await target(scope, receive, send)


class HubAPI(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        # Wrap Starlette's ServerErrorMiddleware too, including unhandled E010 responses.
        return BrowserAccess(super().build_middleware_stack())
