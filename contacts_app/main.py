"""Composition root: build the Contacts FastAPI app around the shared SDK shell."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from anotherme_app_sdk import (
    AppDatabase,
    Config,
    create_app as sdk_create_app,
    load_migrations,
    ui_config_router,
)
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .api import build_router
from .mcp_tools import create_contacts_mcp
from .repository import ContactsRepository
from .service import ContactsError, ContactsService

DEFAULT_STATIC_DIR = Path("/app/static")
MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
VIEWS = ("list", "duplicates")


def _contacts_error_handler(_request: Request, exc: ContactsError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail()})


def build_app(
    *,
    config: Config | None = None,
    db: AppDatabase | None = None,
    static_dir: str | Path | None = DEFAULT_STATIC_DIR,
) -> FastAPI:
    resolved = config if config is not None else Config.from_env()
    database = db if db is not None else AppDatabase(resolved.data_dir / "contacts.db")
    service = ContactsService(ContactsRepository(database))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await database.migrate(load_migrations(MIGRATIONS_DIR))
        yield

    app = sdk_create_app(
        "AnotherMe Contacts",
        config=resolved,
        routes=(
            build_router(service, resolved, database),
            ui_config_router(resolved, VIEWS),
        ),
        mcp_factory=lambda: create_contacts_mcp(service),
        db=database,
        lifespan=lifespan,
        static_dir=static_dir,
    )
    app.add_exception_handler(ContactsError, _contacts_error_handler)
    return app


def create_app() -> FastAPI:
    """Uvicorn factory used by the production image."""
    return build_app()
