"""Optional invite gate for HTTPS staging. Only health probes are anonymous."""
import base64
import hmac
import os

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse

class PilotAccess:
    def __init__(self, app):
        self.app = app
        password = os.getenv("PARTH_PILOT_PASSWORD", "")
        if (password or os.getenv("PARTH_PRIVATE") == "1") and len(password) < 16:
            raise ValueError("Private pilot requires a password of at least 16 characters")
        self.expected = b"Basic " + base64.b64encode(("parth:" + password).encode()) if password else None

    async def __call__(self, scope, receive, send):
        if self.expected and scope["type"] == "http" and scope["path"] not in {"/readyz","/healthz"}:
            supplied = Headers(scope=scope).get("authorization", "").encode("latin1")
            if not hmac.compare_digest(supplied, self.expected):
                response = PlainTextResponse("Private Parth pilot", 401, headers={
                    "WWW-Authenticate": 'Basic realm="Parth pilot"', "Cache-Control":"no-store"})
                return await response(scope, receive, send)
        await self.app(scope, receive, send)
