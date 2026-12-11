import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .config import Settings
from .db import create_database_engine, create_session_factory
from .discovery.routes import router as discovery_router
from .extraction.routes import router as extraction_router
from .ingestion.routes import router as ingestion_router
from .ledger.routes import router as ledger_router
from .logging_config import APP_LOGGER, configure_logging
from .validation.routes import router as validation_router
from .workflow.auth import AdminTokenMiddleware
from .workflow.routes import router as workflow_router


class HealthResponse(BaseModel):
    status: Literal["healthy"] = "healthy"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logging.getLogger(APP_LOGGER).info("api_started")
    try:
        yield
    finally:
        app.state.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    configure_logging(settings.log_level)
    app = FastAPI(title="Document Intelligence API", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = create_database_engine(settings)
    app.state.sessions = create_session_factory(app.state.engine)
    app.include_router(ingestion_router)
    app.include_router(extraction_router)
    app.include_router(validation_router)
    app.include_router(workflow_router)
    app.include_router(discovery_router)
    app.include_router(ledger_router)
    app.add_middleware(AdminTokenMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.get("/api/v1/health")
    def health() -> HealthResponse:
        return HealthResponse()

    return app
