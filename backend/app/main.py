from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.app.config import REPO_ROOT, settings
from backend.app.db import book_count, init_db
from backend.app.errors import ApiError
from backend.app.routers import books, health, query, samples, tts, upload, voice
from backend.app.services.sarvam import create_http_client, warmup_offline_models
from scripts.ingest_assets import ingest_default_notes

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("melo")


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings.ensure_directories()
    try:
        init_db()
        if book_count() == 0 and (settings.tamil_assets_dir / "notes.txt").exists():
            ingest_default_notes()
        logger.info(
            "Melo ready (%s mode, db=%s)",
            "fallback" if settings.is_fallback else "live-sarvam",
            settings.db_path,
        )
    except Exception:
        logger.exception("SQLite initialization failed")

    if settings.is_fallback:
        warmup_offline_models()

    with create_http_client() as http_client:
        application.state.http_client = http_client
        yield
        application.state.http_client = None


def create_app() -> FastAPI:
    application = FastAPI(
        title="Melo — Tamil Class 10 Science Study Companion",
        version="0.2.0",
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(ApiError)
    async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message},
        )

    application.include_router(health.router)
    application.include_router(books.router)
    application.include_router(samples.router)
    application.include_router(query.router)
    application.include_router(tts.router)
    application.include_router(upload.router)
    application.include_router(voice.router)
    web_dir = REPO_ROOT / "web"
    if web_dir.exists():
        application.mount(
            "/",
            StaticFiles(directory=str(web_dir), html=True),
            name="web",
        )
    return application


app = create_app()
