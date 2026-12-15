"""Contacts domain rules: search, duplicate review, explicit merges and vCard fidelity.

Merging is never automatic: a preview lists the conflicting values, the merge itself
requires ``confirmed: true``, runs in one transaction, and keeps the merged rows as
aliases (``merged_into_id``) so provenance and history survive.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Callable
from uuid import UUID, uuid4

import vobject
from pydantic import ValidationError

from .models import (
    LIST_MERGE_FIELDS,
    SCALAR_MERGE_FIELDS,
    Channel,
    Contact,
    ContactCreate,
    ContactUpdate,
    ImportantDate,
    Interaction,
    InteractionCreate,
    MergePreviewRequest,
    MergeRequest,
    utc_now,
)
from .repository import ContactsRepository

MAX_IMPORT_BYTES = 5 * 1024 * 1024


class ContactsError(Exception):
    """A domain failure with an HTTP status and a safe, structured detail."""

    def __init__(
        self, status_code: int, code: str, message: str, **extra: Any
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


def _safe_validation(error: ValidationError, status_code: int = 422) -> ContactsError:
    """Never quote the submitted value back; only the location and error kind."""
    errors = [
        {"loc": list(item["loc"]), "type": item["type"]}
        for item in error.errors(include_url=False, include_input=False)
    ]
    return ContactsError(
        status_code, "INVALID", "The submitted contact is invalid", errors=errors
    )


def _one_primary_per_kind(channels: list[Channel]) -> list[Channel]:
    seen: set[str] = set()
    result: list[Channel] = []
    for channel in channels:
        if channel.primary and channel.kind in seen:
            result.append(channel.model_copy(update={"primary": False}))
        else:
            if channel.primary:
                seen.add(channel.kind)
            result.append(channel)
    return result


def _dedupe(values: list[Any]) -> list[Any]:
    seen: list[Any] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def _normalized_phone(value: str) -> str:
    return re.sub(r"\D", "", value)


class ContactsService:
    def __init__(
        self,
        repository: ContactsRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.clock = clock or utc_now

    # -- reading -------------------------------------------------------------------------

    async def get(self, contact_id: UUID) -> Contact:
        contact = await self.repository.get(contact_id)
        if contact is None:
            raise ContactsError(404, "NOT_FOUND", "Contact not found")
        return contact

    async def list_contacts(
        self,
        *,
        q: str | None = None,
        tag: str | None = None,
        include_merged: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        contacts = await self.repository.list_all()
        filtered = [
            contact
            for contact in contacts
            if (include_merged or contact.merged_into_id is None)
            and _matches(contact, q, tag)
        ]
        return {
            "items": filtered[offset : offset + limit],
            "total": len(filtered),
            "limit": limit,
            "offset": offset,
        }

    async def duplicates(self) -> dict[str, Any]:
        contacts = [
            contact
            for contact in await self.repository.list_all()
            if contact.merged_into_id is None
        ]
        buckets: dict[tuple[str, str], list[UUID]] = {}
        for contact in contacts:
            for channel in contact.channels:
                if channel.kind == "email":
                    key = channel.value.strip().casefold()
                elif channel.kind == "phone":
                    key = _normalized_phone(channel.value)
                else:
                    continue
                if key:
                    buckets.setdefault((channel.kind, key), []).append(contact.id)
            buckets.setdefault(("name", contact.display_name.casefold()), []).append(
                contact.id
            )
        groups = [
            {"reason": reason, "key": key, "contact_ids": [str(item) for item in _dedupe(ids)]}
            for (reason, key), ids in sorted(buckets.items())
            if len(_dedupe(ids)) >= 2
        ]
        return {"groups": groups}

    # -- writing -------------------------------------------------------------------------

    async def create(self, payload: ContactCreate) -> Contact:
        now = self.clock()
        contact = Contact(**payload.model_dump(), id=uuid4(), created_at=now, updated_at=now)
        await self.repository.insert(contact)
        return contact

    async def update(self, contact_id: UUID, patch: ContactUpdate) -> Contact:
        contact = await self.get(contact_id)
        merged = contact.model_dump()
        merged.update(patch.model_dump(exclude_unset=True))
        merged["updated_at"] = self.clock()
        try:
            updated = Contact.model_validate(merged)
        except ValidationError as error:
            raise _safe_validation(error) from None
        await self.repository.update(updated)
        return updated

    async def delete(self, contact_id: UUID) -> None:
        contact = await self.get(contact_id)
        if contact.merged_into_id is not None:
            raise ContactsError(
                409, "MERGED_CONTACT", "A merged contact is history; edit the survivor instead"
            )
        if await self.repository.count_merged_children(contact.id):
            raise ContactsError(
                409, "MERGE_SURVIVOR", "The contact is the survivor of a merge"
            )
        await self.repository.delete(contact.id)

    # -- interactions --------------------------------------------------------------------

    async def record_interaction(
        self, contact_id: UUID, payload: InteractionCreate
    ) -> Interaction:
        contact = await self.get(contact_id)
        interaction = Interaction(
            **payload.model_dump(),
            id=uuid4(),
            contact_id=contact.id,
            created_at=self.clock(),
        )
        await self.repository.insert_interaction(interaction)
        return interaction

    async def list_interactions(
        self, contact_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        contact = await self.get(contact_id)
        return {
            "items": await self.repository.list_interactions(contact.id, limit, offset),
            "total": await self.repository.count_interactions(contact.id),
            "limit": limit,
            "offset": offset,
        }

    async def delete_interaction(self, contact_id: UUID, interaction_id: UUID) -> None:
        contact = await self.get(contact_id)
        if not await self.repository.delete_interaction(contact.id, interaction_id):
            raise ContactsError(404, "NOT_FOUND", "Interaction not found")

    # -- merge ---------------------------------------------------------------------------

    async def _merge_participants(
        self, request: MergePreviewRequest
    ) -> tuple[Contact, list[Contact]]:
        survivor = await self.get(request.surviving_id)
        if survivor.merged_into_id is not None:
            raise ContactsError(409, "MERGED_CONTACT", "The survivor is itself merged")
        if survivor.id in request.merged_ids:
            raise ContactsError(422, "INVALID_MERGE", "A contact cannot be merged into itself")
        merged = [await self.get(item) for item in _dedupe(list(request.merged_ids))]
        for contact in merged:
            if contact.merged_into_id is not None:
                raise ContactsError(409, "MERGED_CONTACT", "A contact is already merged")
        return survivor, merged

    async def merge_preview(self, request: MergePreviewRequest) -> dict[str, Any]:
        survivor, merged = await self._merge_participants(request)
        participants = [survivor, *merged]
        conflicts = []
        for field in SCALAR_MERGE_FIELDS:
            values = [
                {"contact_id": str(contact.id), "value": getattr(contact, field)}
                for contact in participants
            ]
            if len({item["value"] for item in values if item["value"]}) > 1:
                conflicts.append({"field": field, "values": values})
        combined: dict[str, Any] = {}
        for field in LIST_MERGE_FIELDS:
            combined[field] = _dedupe(
                [_jsonable(item) for contact in participants for item in getattr(contact, field)]
            )
        custom: dict[str, Any] = {}
        for contact in reversed(participants):
            custom.update(contact.custom_fields)
        combined["custom_fields"] = custom
        combined["source"] = next(
            (contact.source for contact in participants if contact.source is not None), None
        )
        return {
            "survivor": survivor,
            "merged": merged,
            "conflicts": conflicts,
            "combined": combined,
            "requires_confirmation": True,
        }

    async def merge(self, request: MergeRequest) -> dict[str, Any]:
        preview = await self.merge_preview(request)
        if not request.confirmed:
            raise ContactsError(
                409,
                "CONFIRM_REQUIRED",
                "Merging contacts requires confirmed=true after reviewing the preview",
                conflicts=preview["conflicts"],
            )
        survivor: Contact = preview["survivor"]
        merged: list[Contact] = preview["merged"]
        participants = {contact.id: contact for contact in [survivor, *merged]}
        for field, chosen in request.field_choices.items():
            if field not in SCALAR_MERGE_FIELDS:
                raise ContactsError(
                    422, "INVALID_FIELD_CHOICE", f"{field} cannot be chosen in a merge"
                )
            if chosen not in participants:
                raise ContactsError(
                    404, "NOT_FOUND", "The chosen contact is not part of the merge"
                )

        now = self.clock()
        merged_ids = {contact.id for contact in merged}
        async with self.repository.db.transaction():
            data = survivor.model_dump()
            for field, chosen in request.field_choices.items():
                data[field] = getattr(participants[chosen], field)
            for field in LIST_MERGE_FIELDS:
                data[field] = _dedupe(
                    [
                        item
                        for contact in [survivor, *merged]
                        for item in getattr(contact, field)
                    ]
                )
            # Two contacts may each have a primary email; the survivor's wins.
            data["channels"] = _one_primary_per_kind(data["channels"])
            custom: dict[str, Any] = {}
            for contact in reversed([survivor, *merged]):
                custom.update(contact.custom_fields)
            data["custom_fields"] = custom
            if data["source"] is None:
                data["source"] = preview["combined"]["source"]
            # The merged contacts are the survivor now: a link to one (or to itself) is nonsense.
            data["relationships"] = [
                item
                for item in data["relationships"]
                if item.contact_id not in merged_ids and item.contact_id != survivor.id
            ]
            data["updated_at"] = now
            updated = Contact.model_validate(data)
            await self.repository.update(updated)
            for contact in merged:
                await self.repository.mark_merged(contact.id, survivor.id, now)

            rewritten = 0
            for contact in await self.repository.list_all():
                if contact.id == survivor.id or contact.id in merged_ids:
                    continue
                changed = False
                for relationship in contact.relationships:
                    if relationship.contact_id in merged_ids:
                        relationship.contact_id = survivor.id
                        changed = True
                        rewritten += 1
                if changed:
                    contact.updated_at = now
                    await self.repository.update(contact)
        return {
            "contact": updated,
            "merged_ids": [str(item) for item in merged_ids],
            "rewritten_relationships": rewritten,
        }

    # -- import / export -----------------------------------------------------------------

    async def export_json(self) -> dict[str, Any]:
        return {
            "version": 1,
            "exported_at": self.clock().isoformat(),
            "contacts": [
                contact.model_dump(mode="json")
                for contact in await self.repository.list_all()
            ],
        }

    async def import_json(self, document: Any) -> dict[str, int]:
        if (
            not isinstance(document, dict)
            or document.get("version") != 1
            or not isinstance(document.get("contacts"), list)
        ):
            raise ContactsError(
                400, "INVALID_IMPORT", "Expected a version 1 contacts export"
            )
        imported = 0
        skipped = 0
        now = self.clock()
        # One transaction: a bad record halfway through must not leave half an address book.
        async with self.repository.db.transaction():
            contacts = [
                self._contact_from_document(raw, now, status_code=400)
                for raw in document["contacts"]
            ]
            document_ids = {contact.id for contact in contacts}
            aliases: list[Contact] = []
            for contact in contacts:
                if await self.repository.get(contact.id) is not None:
                    skipped += 1
                    continue
                if contact.merged_into_id is not None:
                    # merged_into_id is a self-FK and the survivor may come later in the document.
                    if (
                        contact.merged_into_id not in document_ids
                        and await self.repository.get(contact.merged_into_id) is None
                    ):
                        raise ContactsError(
                            400,
                            "INVALID_IMPORT",
                            "An alias names a contact that is not in the import",
                        )
                    aliases.append(contact)
                await self.repository.insert(
                    contact.model_copy(update={"merged_into_id": None})
                )
                imported += 1
            for contact in aliases:
                await self.repository.update(contact)
        return {"imported": imported, "skipped": skipped}

    def _contact_from_document(
        self, raw: Any, now: datetime, *, status_code: int
    ) -> Contact:
        if not isinstance(raw, dict):
            raise ContactsError(400, "INVALID_IMPORT", "Every contact must be an object")
        known = {
            key: value
            for key, value in raw.items()
            if key in Contact.model_fields and key != "custom_fields"
        }
        custom: dict[str, Any] = {}
        if isinstance(raw.get("custom_fields"), dict):
            custom.update(raw["custom_fields"])
        custom.update(
            {key: value for key, value in raw.items() if key not in Contact.model_fields}
        )
        known["custom_fields"] = custom
        known.setdefault("id", str(uuid4()))
        known.setdefault("created_at", now.isoformat())
        known.setdefault("updated_at", now.isoformat())
        try:
            return Contact.model_validate(known)
        except ValidationError as error:
            raise _safe_validation(error, status_code) from None

    async def export_vcf(self) -> str:
        chunks = [
            _vcard_for(contact)
            for contact in await self.repository.list_all()
            if contact.merged_into_id is None
        ]
        return "".join(chunks)

    async def import_vcf(self, text: str) -> dict[str, int]:
        try:
            components = list(vobject.readComponents(text))
        except Exception:
            raise ContactsError(400, "INVALID_IMPORT", "The file is not valid vCard") from None
        cards = [item for item in components if getattr(item, "name", "") == "VCARD"]
        if not cards:
            raise ContactsError(400, "INVALID_IMPORT", "The file has no vCards")
        imported = 0
        skipped = 0
        async with self.repository.db.transaction():
            for card in cards:
                contact = _contact_from_vcard(card, self.clock())
                if await self.repository.get(contact.id) is not None:
                    skipped += 1
                    continue
                await self.repository.insert(contact)
                imported += 1
        return {"imported": imported, "skipped": skipped}


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


def _matches(contact: Contact, q: str | None, tag: str | None) -> bool:
    if tag is not None and tag not in contact.tags:
        return False
    if q:
        needle = q.casefold()
        haystack = "\n".join(
            [
                contact.display_name,
                contact.given_name,
                contact.family_name,
                contact.additional_name,
                contact.notes,
                contact.interaction_context,
                *[channel.value for channel in contact.channels],
                *contact.tags,
            ]
        ).casefold()
        if needle not in haystack:
            return False
    return True


def _vcard_for(contact: Contact) -> str:
    card = vobject.vCard()
    card.add("fn").value = contact.display_name
    name = card.add("n")
    name.value = vobject.vcard.Name(
        family=contact.family_name,
        given=contact.given_name,
        additional=contact.additional_name,
    )
    card.add("uid").value = str(contact.id)
    if contact.notes:
        card.add("note").value = contact.notes
    for channel in contact.channels:
        if channel.kind == "email":
            prop = card.add("email")
            prop.value = channel.value
        elif channel.kind == "phone":
            prop = card.add("tel")
            prop.value = channel.value
        elif channel.kind == "url":
            prop = card.add("url")
            prop.value = channel.value
        elif channel.kind == "address":
            prop = card.add("adr")
            prop.value = vobject.vcard.Address(street=channel.value)
        else:
            prop = card.add("x-anotherme-channel")
            prop.value = json.dumps(channel.model_dump(mode="json"))
        if channel.label:
            prop.type_param = re.sub(r"[^A-Z0-9-]", "-", channel.label.upper()) or "OTHER"
        if channel.primary:
            prop.params["PREF"] = ["1"]
    if contact.tags:
        card.add("categories").value = contact.tags
    for entry in contact.important_dates:
        if entry.kind == "birthday":
            card.add("bday").value = entry.date.isoformat()
    for key, value in contact.custom_fields.items():
        if key.lower().startswith("x-") and re.fullmatch(r"[A-Za-z0-9-]+", key):
            prop = card.add(key.lower())
            prop.value = value if isinstance(value, str) else json.dumps(value)
        else:
            # A plain key may collide with a standard property ("N" would need a
            # structured Name), so carry the original key and value as JSON instead.
            prop = card.add("x-anotherme-custom")
            prop.value = json.dumps({"key": key, "value": value})
    return card.serialize()


def _first(card: Any, name: str) -> Any:
    items = card.contents.get(name) or []
    return items[0].value if items else None


def _contact_from_vcard(card: Any, now: datetime) -> Contact:
    display = str(_first(card, "fn") or "").strip()
    name = _first(card, "n")
    family = getattr(name, "family", "") or "" if name is not None else ""
    given = getattr(name, "given", "") or "" if name is not None else ""
    additional = getattr(name, "additional", "") or "" if name is not None else ""
    if not display:
        display = " ".join(part for part in (given, family) if part) or "Unnamed"

    channels: list[Channel] = []
    for prop_name, kind in (
        ("email", "email"),
        ("tel", "phone"),
        ("url", "url"),
        ("adr", "address"),
    ):
        for item in card.contents.get(prop_name) or []:
            if prop_name == "adr":
                address = item.value
                value = ", ".join(
                    str(part)
                    for part in (
                        getattr(address, "box", ""),
                        getattr(address, "extended", ""),
                        getattr(address, "street", ""),
                        getattr(address, "city", ""),
                        getattr(address, "region", ""),
                        getattr(address, "code", ""),
                        getattr(address, "country", ""),
                    )
                    if part
                )
            else:
                value = str(item.value)
            if not value.strip():
                continue
            types = item.params.get("TYPE") or []
            try:
                channel = Channel(
                    kind=kind,
                    value=value.strip(),
                    label=str(types[0]).lower() if types else "",
                    primary="1" in [str(pref) for pref in item.params.get("PREF") or []],
                )
            except ValidationError:
                raise ContactsError(
                    400, "INVALID_IMPORT", "A contact channel is not valid"
                ) from None
            channels.append(channel)
    for item in card.contents.get("x-anotherme-channel") or []:
        try:
            channels.append(Channel.model_validate(json.loads(str(item.value))))
        except (ValueError, ValidationError):
            continue

    tags: list[str] = []
    categories = _first(card, "categories")
    if isinstance(categories, list):
        tags = [str(item).strip() for item in categories]
    elif categories:
        tags = [part.strip() for part in str(categories).split(",")]

    important_dates: list[ImportantDate] = []
    birthday = _first(card, "bday")
    if birthday is not None:
        parsed: date | None = None
        try:
            parsed = date.fromisoformat(str(birthday))
        except ValueError:
            parsed = None
        if parsed is not None:
            important_dates.append(
                ImportantDate(kind="birthday", date=parsed, label="Birthday")
            )

    custom_fields: dict[str, Any] = {}
    for key, items in card.contents.items():
        if key.startswith("x-") and key != "x-anotherme-channel":
            for item in items:
                text = str(item.value)
                if key == "x-anotherme-custom":
                    try:
                        payload = json.loads(text)
                    except ValueError:
                        payload = None
                    if isinstance(payload, dict) and "key" in payload:
                        custom_fields[str(payload["key"])] = payload.get("value")
                        continue
                custom_fields[key.upper()] = text
                break
    uid = _first(card, "uid")
    contact_id = uuid4()
    if uid:
        try:
            contact_id = UUID(str(uid))
        except ValueError:
            custom_fields["UID"] = str(uid)

    try:
        return Contact(
            id=contact_id,
            display_name=display,
            given_name=given,
            family_name=family,
            additional_name=additional,
            channels=channels,
            notes=str(_first(card, "note") or ""),
            important_dates=important_dates,
            tags=tags,
            custom_fields=custom_fields,
            created_at=now,
            updated_at=now,
        )
    except ValidationError as error:
        raise _safe_validation(error, 400) from None
