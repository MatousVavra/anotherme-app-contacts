"""Parameterized SQL access to the Contacts-owned SQLite file.

No domain rule lives here: the repository only maps rows to models and back.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from anotherme_app_sdk import AppDatabase

from .models import Contact, Interaction

_COLUMNS = (
    "id",
    "display_name",
    "given_name",
    "family_name",
    "additional_name",
    "channels_json",
    "relationships_json",
    "notes",
    "important_dates_json",
    "tags_json",
    "interaction_context",
    "source_json",
    "custom_fields_json",
    "merged_into_id",
    "created_at",
    "updated_at",
)
_JSON_COLUMNS = {
    "channels",
    "relationships",
    "important_dates",
    "tags",
    "source",
    "custom_fields",
}
_TIME_COLUMNS = {"created_at", "updated_at"}


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _field(column: str) -> str:
    return column.removesuffix("_json") if column.endswith("_json") else column


def _to_row(contact: Contact) -> dict[str, Any]:
    data = contact.model_dump(mode="json")
    row: dict[str, Any] = {}
    for column in _COLUMNS:
        field = _field(column)
        value = data[field]
        if field in _JSON_COLUMNS:
            row[column] = None if value is None else json.dumps(value, ensure_ascii=False)
        elif isinstance(value, UUID):
            row[column] = str(value)
        else:
            row[column] = value
    return row


def _from_row(row: Any) -> Contact:
    data: dict[str, Any] = {}
    for column in _COLUMNS:
        field = _field(column)
        value = row[column]
        if field in _JSON_COLUMNS:
            data[field] = None if value is None else json.loads(value)
        elif field in _TIME_COLUMNS:
            data[field] = datetime.fromisoformat(value)
        else:
            data[field] = value
    return Contact.model_validate(data)


_INTERACTION_COLUMNS = (
    "id",
    "contact_id",
    "occurred_at",
    "summary",
    "source",
    "source_ref",
    "created_at",
)
_INTERACTION_TIME_COLUMNS = {"occurred_at", "created_at"}


def _interaction_to_row(interaction: Interaction) -> dict[str, Any]:
    return {
        "id": str(interaction.id),
        "contact_id": str(interaction.contact_id),
        "occurred_at": _iso(interaction.occurred_at),
        "summary": interaction.summary,
        "source": interaction.source,
        "source_ref": interaction.source_ref,
        "created_at": _iso(interaction.created_at),
    }


def _interaction_from_row(row: Any) -> Interaction:
    data = {
        column: (
            datetime.fromisoformat(row[column])
            if column in _INTERACTION_TIME_COLUMNS
            else row[column]
        )
        for column in _INTERACTION_COLUMNS
    }
    return Interaction.model_validate(data)


class ContactsRepository:
    def __init__(self, db: AppDatabase) -> None:
        self.db = db

    async def insert(self, contact: Contact) -> None:
        row = _to_row(contact)
        columns = ", ".join(row)
        placeholders = ", ".join("?" for _ in row)
        await self.db.execute(
            f"INSERT INTO contacts ({columns}) VALUES ({placeholders})",
            tuple(row.values()),
        )

    async def update(self, contact: Contact) -> None:
        row = _to_row(contact)
        assignments = ", ".join(f"{column} = ?" for column in row if column != "id")
        values = tuple(value for column, value in row.items() if column != "id")
        await self.db.execute(
            f"UPDATE contacts SET {assignments} WHERE id = ?", (*values, str(contact.id))
        )

    async def delete(self, contact_id: UUID) -> None:
        await self.db.execute("DELETE FROM contacts WHERE id = ?", (str(contact_id),))

    async def get(self, contact_id: UUID) -> Contact | None:
        row = await self.db.fetch_one(
            "SELECT * FROM contacts WHERE id = ?", (str(contact_id),)
        )
        return None if row is None else _from_row(row)

    async def list_all(self) -> list[Contact]:
        rows = await self.db.fetch_all(
            "SELECT * FROM contacts ORDER BY display_name, id"
        )
        return [_from_row(row) for row in rows]

    async def count_merged_children(self, contact_id: UUID) -> int:
        row = await self.db.fetch_one(
            "SELECT COUNT(*) AS n FROM contacts WHERE merged_into_id = ?",
            (str(contact_id),),
        )
        return int(row["n"]) if row is not None else 0

    async def mark_merged(self, contact_id: UUID, survivor_id: UUID, now: datetime) -> None:
        await self.db.execute(
            "UPDATE contacts SET merged_into_id = ?, updated_at = ? WHERE id = ?",
            (str(survivor_id), _iso(now), str(contact_id)),
        )

    async def insert_interaction(self, interaction: Interaction) -> None:
        row = _interaction_to_row(interaction)
        columns = ", ".join(row)
        placeholders = ", ".join("?" for _ in row)
        await self.db.execute(
            f"INSERT INTO contact_interactions ({columns}) VALUES ({placeholders})",
            tuple(row.values()),
        )

    async def list_interactions(
        self, contact_id: UUID, limit: int, offset: int
    ) -> list[Interaction]:
        rows = await self.db.fetch_all(
            "SELECT * FROM contact_interactions WHERE contact_id = ? "
            "ORDER BY occurred_at DESC, id DESC LIMIT ? OFFSET ?",
            (str(contact_id), limit, offset),
        )
        return [_interaction_from_row(row) for row in rows]

    async def count_interactions(self, contact_id: UUID) -> int:
        row = await self.db.fetch_one(
            "SELECT COUNT(*) AS n FROM contact_interactions WHERE contact_id = ?",
            (str(contact_id),),
        )
        return int(row["n"]) if row is not None else 0

    async def delete_interaction(self, contact_id: UUID, interaction_id: UUID) -> bool:
        cursor = await self.db.execute(
            "DELETE FROM contact_interactions WHERE id = ? AND contact_id = ?",
            (str(interaction_id), str(contact_id)),
        )
        return cursor.rowcount > 0
