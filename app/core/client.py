"""Who is calling: IP address, browser (user agent) and client type. Stored on sessions, login history
and audit rows. Used by every module's router: `client_info(request)`."""

from dataclasses import dataclass

from fastapi import Request

# Sent by the frontend in the `X-Client-Type` header; anything else counts as "web".
CLIENT_TYPES = {"web", "portal", "admin", "field", "mobile"}


@dataclass
class ClientInfo:
    ip: str | None = None
    user_agent: str | None = None
    client_type: str = "web"


def client_info(request: Request) -> ClientInfo:
    """Read IP, user agent and `X-Client-Type` (web | portal | admin | field | mobile) from the request."""
    client_type = request.headers.get("X-Client-Type", "web").lower()
    return ClientInfo(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("User-Agent"),
        client_type=client_type if client_type in CLIENT_TYPES else "web",
    )
