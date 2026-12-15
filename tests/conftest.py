from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from anotherme_app_sdk import AppDatabase, Config, load_migrations
from contacts_app.main import MIGRATIONS_DIR, build_app
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.anyio

#: What Core's reverse proxy adds after stripping any browser-supplied copy.
PROXY_HEADERS = {"x-anotherme-core-token": "proxy-token-not-secret"}


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on asyncio only; the app has no trio requirement."""
    return "asyncio"


def make_config(tmp_path: Path) -> Config:
    return Config(
        app_id="io.anotherme.contacts",
        core_url="http://core:8000",
        app_token="app-token-not-secret",
        proxy_token="proxy-token-not-secret",
        root_path="/apps/io.anotherme.contacts/",
        data_dir=tmp_path,
    )


@dataclass
class Contacts:
    client: AsyncClient
    db: AppDatabase
    app: object


@pytest.fixture
async def contacts(tmp_path: Path) -> AsyncIterator[Contacts]:
    database = AppDatabase(tmp_path / "contacts.db")
    app = build_app(config=make_config(tmp_path), db=database, static_dir=None)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://contacts",
            headers=PROXY_HEADERS,
        ) as client:
            yield Contacts(client=client, db=database, app=app)
    await database.close()


@pytest.fixture
async def client(contacts: Contacts) -> AsyncClient:
    return contacts.client


@pytest.fixture
async def contacts_factory(tmp_path: Path) -> AsyncIterator[Callable[..., object]]:
    running: list[tuple[AsyncClient, AppDatabase]] = []

    async def make(name: str) -> AsyncClient:
        directory = tmp_path / name
        directory.mkdir()
        database = AppDatabase(directory / "contacts.db")
        app = build_app(config=make_config(directory), db=database, static_dir=None)
        await database.migrate(load_migrations(MIGRATIONS_DIR))
        client = AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://contacts",
            headers=PROXY_HEADERS,
        )
        await client.__aenter__()
        running.append((client, database))
        return client

    yield make
    for client, database in running:
        await client.__aexit__(None, None, None)
        await database.close()


def contact_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "display_name": "Ada Lovelace",
        "given_name": "Ada",
        "family_name": "Lovelace",
        "channels": [
            {"kind": "email", "value": "ada@example.com", "label": "work", "primary": True}
        ],
        "relationships": [{"name": "Charles Babbage", "label": "colleague"}],
        "notes": "Met at a conference",
        "important_dates": [{"kind": "birthday", "date": "1815-12-10", "label": "Born"}],
        "tags": ["math", "history"],
        "interaction_context": "introduced by a friend",
        "source": {
            "app_id": "io.anotherme.diary",
            "record_id": "entry-7",
            "passage": "I met Ada",
            "confidence": 0.8,
        },
        "custom_fields": {},
    }
    payload.update(overrides)
    return payload
