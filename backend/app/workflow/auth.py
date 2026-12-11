import secrets

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse, Response


class AdminTokenMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method == "GET" and request.url.path == "/api/v1/health":
            return await call_next(request)
        configured = request.app.state.settings.admin_api_key
        scheme, _, supplied = request.headers.get("Authorization", "").partition(" ")
        expected = configured.get_secret_value() if configured else ""
        if (not expected or scheme.lower() != "bearer" or not supplied
                or not secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))):
            return JSONResponse(
                status_code=401, content={"detail": "UNAUTHORIZED"},
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        return response
