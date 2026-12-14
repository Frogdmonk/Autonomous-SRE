"""FastAPI application factory for the Autonomous SRE Platform API."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from apps.api.config import Settings, get_settings
from apps.api.db import init_db
from apps.api.errors import register_error_handlers
from apps.api.logging_config import configure_logging, request_id_ctx
from apps.api.routers import health

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(level=cfg.log_level, service_name=cfg.app_name)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = cfg
        app.state.engine = init_db(cfg)
        if cfg.database_url.startswith("sqlite"):
            from sqlalchemy import select

            from apps.api.db import get_session_factory
            from apps.api.models import Base, HistoricalIncidentRow
            from memory.ingest import load_seed_records

            Base.metadata.create_all(app.state.engine)
            with get_session_factory()() as db:
                existing = db.execute(select(HistoricalIncidentRow.id).limit(1)).first()
                if existing is None:
                    for rec in load_seed_records():
                        db.add(
                            HistoricalIncidentRow(
                                slug=rec.id,
                                title=rec.title,
                                symptoms=rec.symptoms,
                                root_cause_category=rec.root_cause_category,
                                culprit_service=rec.culprit_service,
                                root_cause=rec.root_cause,
                                resolution=rec.resolution,
                                resolution_actions=[
                                    a.model_dump(mode="json") for a in rec.resolution_actions
                                ],
                                severity=rec.severity,
                                occurred_at=rec.occurred_at,
                                tags=rec.tags,
                                source=rec.source,
                            )
                        )
                    db.commit()
        detector_task: asyncio.Task[None] | None = None
        monitor_task: asyncio.Task[None] | None = None
        if cfg.detector_enabled:
            from apps.api.detector import run_detector_loop
            from apps.api.monitor import run_target_monitor_loop

            detector_task = asyncio.create_task(run_detector_loop(cfg))
            monitor_task = asyncio.create_task(run_target_monitor_loop(cfg))
            logger.info("Incident detector & live target monitor background tasks started")
        try:
            yield
        finally:
            for bg in (detector_task, monitor_task):
                if bg is not None:
                    bg.cancel()
                    try:
                        await bg
                    except asyncio.CancelledError:
                        pass

    app = FastAPI(
        title="Autonomous SRE & Incident Response Agent API",
        version="0.1.0",
        description=(
            "Local prototype API for simulated incident detection, investigation, RAG, "
            "human-approved remediation, verification, and postmortems."
        ),
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.engine = init_db(cfg)

    register_error_handlers(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(chrome-extension://.*|https?://(127\.0\.0\.1|localhost)(:\d+)?)$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next) -> Response:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        token = request_id_ctx.set(req_id)
        try:
            response: Response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            return response
        finally:
            request_id_ctx.reset(token)

    app.include_router(health.router)

    # Register additional routers when available (Days 3–6)
    for router_mod in (
        "apps.api.routers.incidents",
        "apps.api.routers.runs",
        "apps.api.routers.remediation",
        "apps.api.routers.postmortem",
        "apps.api.routers.dashboard",
        "apps.api.routers.sim",
        "apps.api.routers.observability",
        "apps.api.routers.connect",
    ):
        try:
            mod = __import__(router_mod, fromlist=["router"])
            app.include_router(mod.router)
        except ModuleNotFoundError:
            pass

    return app


app = create_app()
