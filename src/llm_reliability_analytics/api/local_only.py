"""Keeps other websites out: there is no login, and any page open in the user's browser can send requests to a local address."""

from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

ALLOWED_HOSTS_ENV = "LLM_RELIABILITY_ALLOWED_HOSTS"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class LocalOnly:
    """Answers only under its own names (a site can point its name at 127.0.0.1) and lets no other site change anything."""

    def __init__(self, app: ASGIApp, hosts: set[str], origins: list[str]) -> None:
        self.app, self.hosts, self.origins = app, {host.lower() for host in hosts}, origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        refusal = self._refusal(scope["method"], Headers(scope=scope)) if scope["type"] == "http" else None
        await (JSONResponse({"detail": refusal}, 403) if refusal else self.app)(scope, receive, send)

    def _refusal(self, method: str, headers: Headers) -> str | None:
        address, origin = headers.get("host", ""), headers.get("origin")
        try:
            host = urlsplit(f"//{address}").hostname
        except ValueError:
            host = None
        if host not in self.hosts:
            return f"The tester does not answer to the host name '{host or address}'. If it is yours, add it to {ALLOWED_HOSTS_ENV}."
        same_site = origin is None or urlsplit(origin).netloc == address or origin in self.origins or "*" in self.origins
        return None if same_site or method in {"GET", "HEAD", "OPTIONS"} else f"Requests from {origin} may not change anything here."
