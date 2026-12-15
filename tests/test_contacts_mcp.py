"""MCP surface for Contacts over the real FastMCP Streamable HTTP ASGI server."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, TypeVar
from uuid import uuid4

import httpx
import pytest
from anotherme_app_sdk import AppDatabase
from contacts_app.main import build_app
from contacts_app.models import Contact, ImportantDate, utc_now
from contacts_app.repository import ContactsRepository
from fastapi import FastAPI
from httpx import AsyncClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from conftest import PROXY_HEADERS, contact_payload, make_config

pytestmark = pytest.mark.anyio

T = TypeVar("T")

READ_TOOLS = {
    "contacts_search",
    "contacts_get",
    "contacts_important_dates",
    "contacts_interactions",
}
WRITE_TOOLS = {
    "contacts_create",
    "contacts_update",
    "contacts_merge",
    "contacts_record_interaction",
}


@asynccontextmanager
async def running_app(
    tmp_path: Path,
) -> AsyncIterator[tuple[FastAPI, AsyncClient, AppDatabase]]:
    database = AppDatabase(tmp_path / "contacts.db")
    app = build_app(config=make_config(tmp_path), db=database, static_dir=None)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://contacts",
            headers=PROXY_HEADERS,
        ) as client:
            yield app, client, database
    await database.close()


async def with_session(
    app: FastAPI, action: Callable[[ClientSession], Awaitable[T]]
) -> T:
    def factory(**kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", **kwargs
        )

    async with streamablehttp_client(
        "http://test/mcp/",
        headers={"Authorization": "Bearer proxy-token-not-secret"},
        httpx_client_factory=factory,
    ) as (read, write, _session_id):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await action(session)


async def call(
    app: FastAPI, name: str, arguments: dict[str, Any]
) -> dict[str, Any] | list:
    result = await with_session(app, lambda session: session.call_tool(name, arguments))
    assert result.isError is False, result
    return json.loads(result.content[0].text)


async def call_raw(app: FastAPI, name: str, arguments: dict[str, Any]) -> Any:
    return await with_session(app, lambda session: session.call_tool(name, arguments))


async def test_tools_expose_names_and_approval_metadata(tmp_path: Path) -> None:
    async with running_app(tmp_path) as (app, _client, _db):
        listed = await with_session(app, lambda session: session.list_tools())

    tools = {item.name: item for item in listed.tools}
    assert set(tools) == READ_TOOLS | WRITE_TOOLS
    for name in READ_TOOLS:
        assert tools[name].annotations.readOnlyHint is True
    for name in WRITE_TOOLS:
        assert tools[name].annotations.readOnlyHint is False
    # Core's bounded MCP schema validator refuses $ref: models are applied inside the tool.
    schema = tools["contacts_create"].inputSchema
    assert schema["properties"]["contact"]["type"] == "object"
    assert "$ref" not in json.dumps(schema)


async def test_create_search_get_and_important_dates_through_the_wire(
    tmp_path: Path,
) -> None:
    async with running_app(tmp_path) as (app, client, _db):
        created = await call(app, "contacts_create", {"contact": contact_payload()})
        assert created["display_name"] == "Ada Lovelace"

        found = await call(app, "contacts_search", {"q": "ada@example.com"})
        assert [item["id"] for item in found["items"]] == [created["id"]]

        got = await call(app, "contacts_get", {"contact_id": created["id"]})
        assert got["id"] == created["id"]

        dates = await call(app, "contacts_important_dates", {})
        assert dates["items"][0]["kind"] == "birthday"

        listed = (await client.get("/api/v1/contacts")).json()
        assert listed["total"] == 1


async def test_important_dates_reads_past_the_first_200_contacts(tmp_path: Path) -> None:
    async with running_app(tmp_path) as (app, _client, db):
        repository = ContactsRepository(db)
        now = utc_now()
        for index in range(201):
            await repository.insert(
                Contact(
                    id=uuid4(),
                    display_name=f"Person {index:03d}",
                    important_dates=(
                        [ImportantDate(kind="birthday", date=date(1990, 1, 1), label="Born")]
                        if index == 200
                        else []
                    ),
                    created_at=now,
                    updated_at=now,
                )
            )

        dates = await call(app, "contacts_important_dates", {})

    assert [item["display_name"] for item in dates["items"]] == ["Person 200"]


async def test_update_tool_changes_only_given_fields(tmp_path: Path) -> None:
    async with running_app(tmp_path) as (app, _client, _db):
        created = await call(app, "contacts_create", {"contact": contact_payload()})
        updated = await call(
            app,
            "contacts_update",
            {"contact_id": created["id"], "patch": {"display_name": "Ada King"}},
        )
        assert updated["display_name"] == "Ada King"
        assert updated["notes"] == created["notes"]


async def test_merge_tool_refuses_without_explicit_confirmation(
    tmp_path: Path,
) -> None:
    async with running_app(tmp_path) as (app, client, _db):
        survivor = await call(app, "contacts_create", {"contact": contact_payload()})
        other = await call(
            app,
            "contacts_create",
            {"contact": contact_payload(display_name="Ada King")},
        )

        preview = await call(
            app,
            "contacts_merge",
            {"request": {"surviving_id": survivor["id"], "merged_ids": [other["id"]]}},
        )
        assert preview["requires_confirmation"] is True
        assert "display_name" in {
            conflict["field"] for conflict in preview["preview"]["conflicts"]
        }
        still_two = (await client.get("/api/v1/contacts")).json()
        assert still_two["total"] == 2

        merged = await call(
            app,
            "contacts_merge",
            {
                "request": {
                    "surviving_id": survivor["id"],
                    "merged_ids": [other["id"]],
                    "confirmed": True,
                }
            },
        )
        assert merged["contact"]["id"] == survivor["id"]


async def test_record_and_read_interactions_through_mcp(tmp_path: Path) -> None:
    async with running_app(tmp_path) as (app, _client, _db):
        contact = await call(
            app, "contacts_create", {"contact": {"display_name": "Ada"}}
        )
        recorded = await call(
            app,
            "contacts_record_interaction",
            {
                "contact_id": contact["id"],
                "interaction": {
                    "occurred_at": "2026-12-12T09:00:00Z",
                    "summary": "call",
                },
            },
        )
        assert recorded["summary"] == "call"

        listed = await call(
            app, "contacts_interactions", {"contact_id": contact["id"]}
        )
        assert [row["summary"] for row in listed["items"]] == ["call"]

        missing = await call_raw(
            app,
            "contacts_record_interaction",
            {
                "contact_id": str(uuid4()),
                "interaction": {
                    "occurred_at": "2026-12-12T09:00:00Z",
                    "summary": "x",
                },
            },
        )
        assert missing.isError is True
        assert "not found" in json.dumps([item.text for item in missing.content]).lower()

        invalid = await call_raw(
            app,
            "contacts_record_interaction",
            {
                "contact_id": contact["id"],
                "interaction": {"occurred_at": "not-a-date", "summary": "x"},
            },
        )
        assert invalid.isError is True
        assert "not-a-date" not in json.dumps(
            [item.text for item in invalid.content]
        )


async def test_static_ui_shell_and_ui_config(tmp_path: Path) -> None:
    static = Path(__file__).resolve().parents[1] / "static"
    database = AppDatabase(tmp_path / "contacts.db")
    app = build_app(config=make_config(tmp_path), db=database, static_dir=static)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://contacts",
            headers=PROXY_HEADERS,
        ) as client:
            page = await client.get("/")
            script = await client.get("/app.js")
            ui_config = await client.get("/api/v1/ui/config")
    await database.close()

    assert page.status_code == 200
    assert 'id="contact-form"' in page.text
    assert "Merge" in page.text
    assert script.status_code == 200 and "textContent" in script.text
    assert ui_config.json()["views"] == ["list", "duplicates"]
