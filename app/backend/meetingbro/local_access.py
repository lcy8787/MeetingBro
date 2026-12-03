import os
import re
from secrets import compare_digest

from starlette.datastructures import Headers
from starlette.responses import JSONResponse


def valid_token(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{32,128}", value))


def matches_token(value: str, expected: str) -> bool:
    return valid_token(expected) and compare_digest(
        value.encode("utf-8"), expected.encode("ascii")
    )


class LocalAccessMiddleware:
    def __init__(self, app, *, origin: str):
        self.app = app
        self.origin = origin

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)

        headers = Headers(scope=scope)
        origins = headers.getlist("origin")
        origin_allowed = not origins or origins == [self.origin]
        expected = os.environ.get("MEETINGBRO_BACKEND_TOKEN", "")
        scheme, _, token = headers.get("authorization", "").partition(" ")
        authenticated = scheme.lower() == "bearer" and matches_token(token, expected)
        websocket = scope["type"] == "websocket"
        protocols = scope.get("subprotocols", ())
        negotiate = websocket and "meetingbro.v1" in protocols
        if negotiate and origins == [self.origin]:
            authenticated = authenticated or any(
                protocol.startswith("meetingbro.auth.")
                and matches_token(protocol.removeprefix("meetingbro.auth."), expected)
                for protocol in protocols
            )

        if origin_allowed and authenticated:
            if negotiate:
                async def accept_protocol(message):
                    if message["type"] == "websocket.accept":
                        message = {**message, "subprotocol": "meetingbro.v1"}
                    await send(message)

                return await self.app(scope, receive, accept_protocol)
            return await self.app(scope, receive, send)
        if websocket:
            await send({"type": "websocket.close", "code": 1008})
        else:
            status = 401 if origin_allowed else 403
            await JSONResponse({"detail": "Backend access denied"}, status_code=status)(scope, receive, send)
