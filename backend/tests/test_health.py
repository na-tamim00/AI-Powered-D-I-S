import asyncio
import json
import logging
import sys

from httpx import ASGITransport, AsyncClient, Response

from app.config import Settings
from app.logging_config import SafeJsonFormatter
from app.main import create_app


def test_health_and_cors() -> None:
    origin = "http://localhost:3000"
    settings = Settings(_env_file=None, cors_origins=[origin], log_level="INFO")

    async def request_health() -> tuple[Response, Response]:
        transport = ASGITransport(app=create_app(settings))
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            allowed = await client.get("/api/v1/health", headers={"Origin": origin})
            denied = await client.get("/api/v1/health", headers={"Origin": "https://other.example"})
        return allowed, denied

    response, denied = asyncio.run(request_health())

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}
    assert response.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-origin" not in denied.headers


def test_logging_excludes_untrusted_content() -> None:
    try:
        raise ValueError("private invoice excerpt")
    except ValueError:
        record = logging.LogRecord(
            "private-supplier-name",
            logging.ERROR,
            __file__,
            1,
            "API key: %s",
            ("private-token",),
            sys.exc_info(),
        )

    entry = json.loads(SafeJsonFormatter().format(record))

    assert set(entry) == {"timestamp", "level", "event"}
    assert entry["event"] == "runtime_log"
    assert entry["level"] == "ERROR"
