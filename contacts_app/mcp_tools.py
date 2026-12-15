"""MCP tools: read tools plus approval-gated writes; merge is never unattended."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from anotherme_app_sdk import create_mcp, dump_json, tool, validate_model
from mcp.server.fastmcp import FastMCP

from .models import ContactCreate, ContactUpdate, InteractionCreate, MergeRequest
from .service import ContactsService


def create_contacts_mcp(service: ContactsService) -> FastMCP:
    mcp = create_mcp(
        "AnotherMe Contacts",
        instructions=(
            "Read and manage the user's contacts. Reads are safe; writes change the "
            "user's data and require approval. Merging is destructive-ish and always "
            "requires an explicit confirmation after a preview."
        ),
    )

    @tool(mcp, read_only=True)
    async def contacts_search(q: str, limit: int = 20) -> str:
        """Search contacts by name, channel, note or tag."""
        return dump_json(
            await service.list_contacts(q=q, limit=min(max(limit, 1), 200))
        )

    @tool(mcp, read_only=True)
    async def contacts_get(contact_id: str) -> str:
        """Read one contact by id."""
        return dump_json(await service.get(UUID(contact_id)))

    @tool(mcp, read_only=True)
    async def contacts_interactions(contact_id: str, limit: int = 20) -> str:
        """Read a contact's interaction history, newest first."""
        return dump_json(
            await service.list_interactions(
                UUID(contact_id), limit=min(max(limit, 1), 200)
            )
        )

    @tool(mcp, read_only=True)
    async def contacts_important_dates() -> str:
        """List important dates (birthdays, anniversaries) across active contacts."""
        items: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = await service.list_contacts(limit=200, offset=offset)
            items.extend(
                {
                    "contact_id": str(contact.id),
                    "display_name": contact.display_name,
                    "kind": entry.kind,
                    "date": entry.date.isoformat(),
                    "label": entry.label,
                }
                for contact in page["items"]
                for entry in contact.important_dates
            )
            if len(page["items"]) < 200:
                break
            offset += 200
        return dump_json({"items": items})

    @tool(mcp)
    async def contacts_create(contact: dict[str, Any]) -> str:
        """Create a contact. Changes the user's data; requires approval."""
        return dump_json(await service.create(validate_model(ContactCreate, contact)))

    @tool(mcp)
    async def contacts_record_interaction(
        contact_id: str, interaction: dict[str, Any]
    ) -> str:
        """Record an interaction with a contact. Changes the user's data; requires approval.

        `interaction` fields: `occurred_at` (ISO datetime with a timezone offset, e.g.
        2026-12-12T09:00:00Z), `summary` (1..2000 characters), `source` (optional,
        `^[a-z0-9._-]+$`, default "manual"), `source_ref` (optional bounded text,
        1..200 characters).
        """
        return dump_json(
            await service.record_interaction(
                UUID(contact_id), validate_model(InteractionCreate, interaction)
            )
        )

    @tool(mcp)
    async def contacts_update(contact_id: str, patch: dict[str, Any]) -> str:
        """Update fields of a contact. Changes the user's data; requires approval."""
        return dump_json(await service.update(UUID(contact_id), validate_model(ContactUpdate, patch)))

    @tool(mcp)
    async def contacts_merge(request: dict[str, Any]) -> str:
        """Merge contacts. Without confirmed=true it returns a preview and merges nothing;
        with it, the merge is final (merged rows remain as aliases). Requires approval."""
        validated = validate_model(MergeRequest, request)
        if not validated.confirmed:
            preview = await service.merge_preview(validated)
            return dump_json({"requires_confirmation": True, "preview": preview})
        return dump_json(await service.merge(validated))

    return mcp
