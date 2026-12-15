"""HTTP surface: the domain API plus the two internal endpoints Core reads."""

from __future__ import annotations

import json
from uuid import UUID

from anotherme_app_sdk import AppDatabase, Config
from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from .models import (
    ContactCreate,
    ContactUpdate,
    InteractionCreate,
    MergePreviewRequest,
    MergeRequest,
)
from .service import MAX_IMPORT_BYTES, ContactsService

CONTACTS_VERSION = "0.1.0"


def build_router(
    service: ContactsService, config: Config, db: AppDatabase
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/contacts")
    async def list_contacts(
        q: str | None = Query(default=None, max_length=200),
        tag: str | None = Query(default=None, max_length=50),
        include_merged: bool = False,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict:
        return await service.list_contacts(
            q=q, tag=tag, include_merged=include_merged, limit=limit, offset=offset
        )

    @router.get("/api/v1/search")
    async def search(q: str = Query(min_length=1, max_length=200)) -> dict:
        found = await service.list_contacts(q=q, limit=10)
        return {
            "items": [
                {
                    "id": str(contact.id),
                    "title": contact.display_name,
                    "detail": " · ".join(channel.value for channel in contact.channels),
                }
                for contact in found["items"]
            ]
        }

    @router.post("/api/v1/contacts", status_code=status.HTTP_201_CREATED)
    async def create_contact(payload: ContactCreate) -> object:
        return await service.create(payload)

    @router.get("/api/v1/contacts/duplicates")
    async def duplicates() -> dict:
        return await service.duplicates()

    @router.post("/api/v1/contacts/merge/preview")
    async def merge_preview(payload: MergePreviewRequest) -> dict:
        return await service.merge_preview(payload)

    @router.post("/api/v1/contacts/merge")
    async def merge(payload: MergeRequest) -> dict:
        return await service.merge(payload)

    @router.get("/api/v1/contacts/{contact_id}")
    async def get_contact(contact_id: UUID) -> object:
        return await service.get(contact_id)

    @router.patch("/api/v1/contacts/{contact_id}")
    async def update_contact(contact_id: UUID, payload: ContactUpdate) -> object:
        return await service.update(contact_id, payload)

    @router.delete("/api/v1/contacts/{contact_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_contact(contact_id: UUID) -> Response:
        await service.delete(contact_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get("/api/v1/contacts/{contact_id}/interactions")
    async def list_interactions(
        contact_id: UUID,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict:
        return await service.list_interactions(contact_id, limit=limit, offset=offset)

    @router.post(
        "/api/v1/contacts/{contact_id}/interactions",
        status_code=status.HTTP_201_CREATED,
    )
    async def record_interaction(contact_id: UUID, payload: InteractionCreate) -> object:
        return await service.record_interaction(contact_id, payload)

    @router.delete(
        "/api/v1/contacts/{contact_id}/interactions/{interaction_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    async def delete_interaction(contact_id: UUID, interaction_id: UUID) -> Response:
        await service.delete_interaction(contact_id, interaction_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.get("/api/v1/export.json")
    async def export_json() -> dict:
        return await service.export_json()

    @router.get("/api/v1/export.vcf")
    async def export_vcf() -> Response:
        return Response(content=await service.export_vcf(), media_type="text/vcard")

    @router.post("/api/v1/import/json")
    async def import_json(request: Request) -> dict:
        body = await _read_body(request)
        try:
            document = json.loads(body)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The import is not valid JSON",
            ) from None
        return await service.import_json(document)

    @router.post("/api/v1/import/vcf")
    async def import_vcf(request: Request) -> dict:
        body = await _read_body(request)
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The import is not UTF-8 text",
            ) from None
        return await service.import_vcf(text)

    @router.get("/internal/config")
    async def internal_config() -> dict:
        return {
            "app_id": config.app_id,
            "contacts_version": CONTACTS_VERSION,
            "root_path": config.root_path,
            "data_dir": str(config.data_dir),
        }

    @router.get("/internal/migrations")
    async def internal_migrations() -> dict:
        return {"applied": await db.applied_versions()}

    return router


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_IMPORT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="The import exceeds 5 MiB",
        )
    # Core's proxy sends the body chunked and without Content-Length, so the declared check
    # above cannot fire there: refuse as soon as the running total passes the limit instead of
    # buffering the whole upload first.
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_IMPORT_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="The import exceeds 5 MiB",
            )
    return bytes(body)
