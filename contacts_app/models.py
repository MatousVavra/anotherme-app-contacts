"""Contacts domain types.

People are plain text plus structured channels; source provenance is retained for
AI-assisted records and merges never delete history: merged rows stay as aliases that
point at the survivor.
"""

from __future__ import annotations

import json
import unicodedata
from datetime import UTC, date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ChannelKind = Literal["email", "phone", "address", "url", "other"]


class Channel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ChannelKind
    value: str = Field(min_length=1, max_length=2000)
    label: str = Field(default="", max_length=100)
    primary: bool = False


class Relationship(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    contact_id: UUID | None = None
    label: str = Field(default="", max_length=100)


class ImportantDate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=50)
    date: date
    label: str = Field(default="", max_length=200)


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app_id: str = Field(min_length=1, max_length=253)
    record_id: str = Field(min_length=1, max_length=512)
    passage: str | None = Field(default=None, max_length=4000)
    confidence: float | None = Field(default=None, ge=0, le=1)


class ContactFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=1, max_length=300)
    given_name: str = Field(default="", max_length=200)
    family_name: str = Field(default="", max_length=200)
    additional_name: str = Field(default="", max_length=200)
    channels: list[Channel] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)
    notes: str = Field(default="", max_length=100_000)
    important_dates: list[ImportantDate] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    interaction_context: str = Field(default="", max_length=10_000)
    source: Source | None = None
    custom_fields: dict[str, Any] = Field(default_factory=dict)

    @field_validator("channels")
    @classmethod
    def _one_primary_per_kind(cls, value: list[Channel]) -> list[Channel]:
        primaries = [channel.kind for channel in value if channel.primary]
        if len(primaries) != len(set(primaries)):
            raise ValueError("at most one primary channel per kind")
        return value

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for tag in value:
            text = tag.strip()
            if not text or len(text) > 50:
                raise ValueError("each tag must be 1..50 characters")
            if text not in cleaned:
                cleaned.append(text)
        return cleaned

    @field_validator("custom_fields")
    @classmethod
    def _plain_json(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not all(isinstance(key, str) for key in value):
            raise ValueError("custom_fields keys must be strings")
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            raise ValueError("custom_fields must be plain JSON") from None
        return value


class ContactCreate(ContactFields):
    pass


class ContactUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = None
    given_name: str | None = None
    family_name: str | None = None
    additional_name: str | None = None
    channels: list[Channel] | None = None
    relationships: list[Relationship] | None = None
    notes: str | None = None
    important_dates: list[ImportantDate] | None = None
    tags: list[str] | None = None
    interaction_context: str | None = None
    source: Source | None = None
    custom_fields: dict[str, Any] | None = None


class Contact(ContactFields):
    id: UUID
    merged_into_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class InteractionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occurred_at: datetime
    summary: str = Field(min_length=1, max_length=2000)
    source: str = Field(
        default="manual", min_length=1, max_length=50, pattern=r"^[a-z0-9._-]+$"
    )
    source_ref: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("occurred_at")
    @classmethod
    def _aware_and_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must include a timezone offset")
        return value.astimezone(UTC)

    @field_validator("summary")
    @classmethod
    def _no_control_characters(cls, value: str) -> str:
        if any(
            unicodedata.category(character) == "Cc" and character not in "\n\t"
            for character in value
        ):
            raise ValueError("summary must not contain control characters")
        return value


class Interaction(InteractionCreate):
    id: UUID
    contact_id: UUID
    created_at: datetime


class MergePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    surviving_id: UUID
    merged_ids: list[UUID] = Field(min_length=1)


class MergeRequest(MergePreviewRequest):
    confirmed: bool = False
    field_choices: dict[str, UUID] = Field(default_factory=dict)


SCALAR_MERGE_FIELDS = (
    "display_name",
    "given_name",
    "family_name",
    "additional_name",
    "notes",
    "interaction_context",
)
LIST_MERGE_FIELDS = ("channels", "relationships", "important_dates", "tags")


def utc_now() -> datetime:
    return datetime.now(UTC)


__all__ = [
    "Channel",
    "Contact",
    "ContactCreate",
    "ContactFields",
    "ContactUpdate",
    "ImportantDate",
    "Interaction",
    "InteractionCreate",
    "MergePreviewRequest",
    "MergeRequest",
    "Relationship",
    "Source",
    "utc_now",
]
