from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient

from conftest import Contacts, contact_payload

pytestmark = pytest.mark.anyio

PROXY_TOKEN = "proxy-token-not-secret"

VCARD3 = """BEGIN:VCARD
VERSION:3.0
FN:Ada Lovelace
N:Lovelace;Ada;;;
EMAIL;TYPE=WORK:ada@example.com
TEL;TYPE=CELL:+44 20 7946 0000
NOTE:Met at a conference\\, London
BDAY:1815-12-10
CATEGORIES:math,history
X-CUSTOM:kept
END:VCARD
"""

VCARD4 = """BEGIN:VCARD
VERSION:4.0
FN:Grace Hopper
N:Hopper;Grace;;;
EMAIL;PREF=1:grace@example.com
URL:https://example.com
ADR;TYPE=HOME:;;1 Navy St;Arlington;VA;22201;USA
END:VCARD
"""


async def create(client: AsyncClient, **overrides: object) -> dict:
    response = await client.post("/api/v1/contacts", json=contact_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


async def record_interaction(
    client: AsyncClient, contact_id: str, **overrides: object
) -> dict:
    payload: dict[str, object] = {
        "occurred_at": "2026-12-01T09:00:00Z",
        "summary": "met",
    }
    payload.update(overrides)
    response = await client.post(
        f"/api/v1/contacts/{contact_id}/interactions", json=payload
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_and_get_round_trip_all_fields(client: AsyncClient) -> None:
    created = await create(client)

    assert created["display_name"] == "Ada Lovelace"
    assert created["channels"][0]["kind"] == "email"
    assert created["important_dates"][0]["date"] == "1815-12-10"
    assert created["source"]["confidence"] == 0.8
    assert created["merged_into_id"] is None

    got = await client.get(f"/api/v1/contacts/{created['id']}")
    assert got.status_code == 200
    assert got.json()["id"] == created["id"]
    assert got.json()["relationships"][0]["label"] == "colleague"


@pytest.mark.parametrize(
    "overrides",
    [
        {"display_name": ""},
        {"channels": [{"kind": "carrier-pigeon", "value": "x"}]},
        {"important_dates": [{"kind": "birthday", "date": "not-a-date"}]},
        {
            "source": {
                "app_id": "io.anotherme.diary",
                "record_id": "r",
                "confidence": 1.5,
            }
        },
    ],
)
async def test_validation_rejects_bad_contacts_without_echoing(
    client: AsyncClient, overrides: dict
) -> None:
    response = await client.post("/api/v1/contacts", json=contact_payload(**overrides))
    assert response.status_code == 422
    for value in overrides.values():
        assert str(value) not in response.text or value == ""


async def test_at_most_one_primary_channel_per_kind(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/contacts",
        json=contact_payload(
            channels=[
                {"kind": "email", "value": "a@example.com", "primary": True},
                {"kind": "email", "value": "b@example.com", "primary": True},
            ]
        ),
    )
    assert response.status_code == 422

    ok = await client.post(
        "/api/v1/contacts",
        json=contact_payload(
            channels=[
                {"kind": "email", "value": "a@example.com", "primary": True},
                {"kind": "phone", "value": "+1", "primary": True},
            ]
        ),
    )
    assert ok.status_code == 201


async def test_search_tag_filter_and_include_merged(client: AsyncClient) -> None:
    ada = await create(client, display_name="Ada Lovelace")
    grace = await create(
        client,
        display_name="Grace Hopper",
        channels=[{"kind": "email", "value": "grace@navy.mil"}],
        tags=["navy"],
        notes="Compiler pioneer",
    )

    by_name = await client.get("/api/v1/contacts", params={"q": "grace"})
    assert [item["id"] for item in by_name.json()["items"]] == [grace["id"]]

    by_channel = await client.get("/api/v1/contacts", params={"q": "navy.mil"})
    assert [item["id"] for item in by_channel.json()["items"]] == [grace["id"]]

    by_note = await client.get("/api/v1/contacts", params={"q": "compiler"})
    assert [item["id"] for item in by_note.json()["items"]] == [grace["id"]]

    by_tag = await client.get("/api/v1/contacts", params={"tag": "navy"})
    assert [item["id"] for item in by_tag.json()["items"]] == [grace["id"]]

    await client.post(
        "/api/v1/contacts/merge",
        json={"surviving_id": ada["id"], "merged_ids": [grace["id"]], "confirmed": True},
    )
    default = await client.get("/api/v1/contacts")
    assert [item["id"] for item in default.json()["items"]] == [ada["id"]]
    everything = await client.get("/api/v1/contacts", params={"include_merged": True})
    assert {item["id"] for item in everything.json()["items"]} == {ada["id"], grace["id"]}


async def test_pagination_bounds(client: AsyncClient) -> None:
    for index in range(3):
        await create(client, display_name=f"Person {index}")

    first = await client.get("/api/v1/contacts", params={"limit": 2})
    assert first.json()["total"] == 3
    assert len(first.json()["items"]) == 2
    second = await client.get("/api/v1/contacts", params={"limit": 2, "offset": 2})
    assert len(second.json()["items"]) == 1
    for params in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
        assert (await client.get("/api/v1/contacts", params=params)).status_code == 422


async def test_interactions_are_bounded_listed_newest_first_and_scoped_to_their_contact(
    client: AsyncClient,
) -> None:
    from uuid import uuid4

    first = await create(client, display_name="Ada")
    second = await create(client, display_name="Grace")
    older = await record_interaction(
        client, first["id"], summary="call about the roof", occurred_at="2026-12-01T09:00:00Z"
    )
    newer = await record_interaction(
        client,
        first["id"],
        summary="lunch",
        occurred_at="2026-12-10T12:00:00Z",
        source="diary",
        source_ref="entry-1",
    )

    listed = await client.get(f"/api/v1/contacts/{first['id']}/interactions")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()["items"]] == [newer["id"], older["id"]]
    assert listed.json()["total"] == 2
    page = await client.get(
        f"/api/v1/contacts/{first['id']}/interactions", params={"limit": 1}
    )
    assert page.json()["total"] == 2
    assert [row["id"] for row in page.json()["items"]] == [newer["id"]]
    second_page = await client.get(
        f"/api/v1/contacts/{first['id']}/interactions",
        params={"limit": 1, "offset": 1},
    )
    assert [row["id"] for row in second_page.json()["items"]] == [older["id"]]
    assert (
        await client.get(f"/api/v1/contacts/{second['id']}/interactions")
    ).json()["items"] == []
    assert (await client.get(f"/api/v1/contacts/{uuid4()}/interactions")).status_code == 404

    naive = await client.post(
        f"/api/v1/contacts/{first['id']}/interactions",
        json={"occurred_at": "2026-12-12T09:00:00", "summary": "no timezone"},
    )
    assert naive.status_code == 422

    assert (
        await client.post(
            f"/api/v1/contacts/{first['id']}/interactions",
            json={"occurred_at": "2026-12-12T09:00:00Z", "summary": "\x00bad"},
        )
    ).status_code == 422
    long = await client.post(
        f"/api/v1/contacts/{first['id']}/interactions",
        json={"occurred_at": "2026-12-12T09:00:00Z", "summary": "x" * 2001},
    )
    assert long.status_code == 422

    assert (
        await client.delete(f"/api/v1/contacts/{first['id']}/interactions/{older['id']}")
    ).status_code == 204
    assert (
        await client.delete(f"/api/v1/contacts/{first['id']}/interactions/{older['id']}")
    ).status_code == 404

    foreign = await record_interaction(client, second["id"], summary="owned by Grace")
    assert (
        await client.delete(f"/api/v1/contacts/{first['id']}/interactions/{foreign['id']}")
    ).status_code == 404
    assert [
        row["id"]
        for row in (await client.get(f"/api/v1/contacts/{second['id']}/interactions")).json()[
            "items"
        ]
    ] == [foreign["id"]]


async def test_interaction_occurred_at_is_utc_normalized_for_post_and_get(
    client: AsyncClient,
) -> None:
    created = await create(client)
    recorded = await record_interaction(
        client,
        created["id"],
        occurred_at="2026-12-01T11:00:00+02:00",
        summary="call",
    )
    assert datetime.fromisoformat(recorded["occurred_at"]) == datetime(
        2026, 12, 1, 9, 0, tzinfo=UTC
    )
    listed = (await client.get(f"/api/v1/contacts/{created['id']}/interactions")).json()
    assert listed["items"][0]["occurred_at"] == recorded["occurred_at"]


async def test_deleting_a_contact_cascades_its_interactions(contacts: Contacts) -> None:
    client = contacts.client
    created = await create(client)
    await record_interaction(client, created["id"], summary="call")

    assert (await client.delete(f"/api/v1/contacts/{created['id']}")).status_code == 204

    row = await contacts.db.fetch_one(
        "SELECT COUNT(*) AS n FROM contact_interactions WHERE contact_id = ?",
        (created["id"],),
    )
    assert row["n"] == 0


async def test_patch_updates_only_given_fields(client: AsyncClient) -> None:
    created = await create(client)
    response = await client.patch(
        f"/api/v1/contacts/{created['id']}", json={"display_name": "Ada King"}
    )
    assert response.status_code == 200
    updated = response.json()
    assert updated["display_name"] == "Ada King"
    assert updated["notes"] == created["notes"]


async def test_delete_refuses_merged_and_survivor_contacts(client: AsyncClient) -> None:
    survivor = await create(client, display_name="Survivor")
    merged = await create(client, display_name="Merged")
    await client.post(
        "/api/v1/contacts/merge",
        json={
            "surviving_id": survivor["id"],
            "merged_ids": [merged["id"]],
            "confirmed": True,
        },
    )

    assert (await client.delete(f"/api/v1/contacts/{survivor['id']}")).status_code == 409
    assert (await client.delete(f"/api/v1/contacts/{merged['id']}")).status_code == 409

    ordinary = await create(client, display_name="Ordinary")
    assert (await client.delete(f"/api/v1/contacts/{ordinary['id']}")).status_code == 204
    assert (await client.get(f"/api/v1/contacts/{ordinary['id']}")).status_code == 404


async def test_duplicates_are_reported_but_never_merged(client: AsyncClient) -> None:
    first = await create(
        client,
        display_name="Ada One",
        channels=[{"kind": "email", "value": "shared@example.com"}],
    )
    second = await create(
        client,
        display_name="Ada Two",
        channels=[{"kind": "email", "value": "SHARED@example.com"}],
    )
    await create(client, display_name="Unique", channels=[{"kind": "email", "value": "u@example.com"}])

    response = await client.get("/api/v1/contacts/duplicates")
    assert response.status_code == 200
    groups = response.json()["groups"]
    assert len(groups) == 1
    assert groups[0]["reason"] == "email"
    assert set(groups[0]["contact_ids"]) == {first["id"], second["id"]}

    unchanged = await client.get(f"/api/v1/contacts/{second['id']}")
    assert unchanged.json()["merged_into_id"] is None


async def test_merge_preview_shows_conflicts_without_mutating(client: AsyncClient) -> None:
    survivor = await create(client, display_name="Ada Lovelace")
    other = await create(client, display_name="Ada King", tags=["royalty"])

    preview = await client.post(
        "/api/v1/contacts/merge/preview",
        json={"surviving_id": survivor["id"], "merged_ids": [other["id"]]},
    )
    assert preview.status_code == 200
    body = preview.json()
    fields = {conflict["field"] for conflict in body["conflicts"]}
    assert "display_name" in fields
    assert body["requires_confirmation"] is True

    still_two = await client.get("/api/v1/contacts")
    assert still_two.json()["total"] == 2


async def test_merge_requires_confirmation_and_applies_field_choices(
    client: AsyncClient,
) -> None:
    survivor = await create(client, display_name="Ada Lovelace", tags=["math"])
    other = await create(client, display_name="Ada King", tags=["royalty"])
    witness = await create(
        client,
        display_name="Witness",
        relationships=[{"name": "Ada", "contact_id": other["id"], "label": "friend"}],
    )

    refused = await client.post(
        "/api/v1/contacts/merge",
        json={"surviving_id": survivor["id"], "merged_ids": [other["id"]]},
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "CONFIRM_REQUIRED"

    merged = await client.post(
        "/api/v1/contacts/merge",
        json={
            "surviving_id": survivor["id"],
            "merged_ids": [other["id"]],
            "confirmed": True,
            "field_choices": {"display_name": other["id"]},
        },
    )
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["contact"]["display_name"] == "Ada King"
    assert set(body["contact"]["tags"]) == {"math", "royalty"}
    assert body["rewritten_relationships"] == 1

    updated_witness = (await client.get(f"/api/v1/contacts/{witness['id']}")).json()
    assert updated_witness["relationships"][0]["contact_id"] == survivor["id"]

    merged_record = (await client.get(f"/api/v1/contacts/{other['id']}")).json()
    assert merged_record["merged_into_id"] == survivor["id"]


async def test_merge_rejects_unknown_or_self_ids(client: AsyncClient) -> None:
    created = await create(client)
    unknown = await client.post(
        "/api/v1/contacts/merge",
        json={
            "surviving_id": created["id"],
            "merged_ids": ["00000000-0000-0000-0000-000000000000"],
            "confirmed": True,
        },
    )
    assert unknown.status_code == 404
    itself = await client.post(
        "/api/v1/contacts/merge",
        json={"surviving_id": created["id"], "merged_ids": [created["id"]], "confirmed": True},
    )
    assert itself.status_code == 422


async def test_vcard3_import_maps_common_fields(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/import/vcf",
        content=VCARD3.encode(),
        headers={"content-type": "text/vcard"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 1

    listed = (await client.get("/api/v1/contacts")).json()["items"]
    ada = listed[0]
    assert ada["display_name"] == "Ada Lovelace"
    assert ada["family_name"] == "Lovelace"
    assert ada["given_name"] == "Ada"
    kinds = {channel["kind"] for channel in ada["channels"]}
    assert kinds == {"email", "phone"}
    assert "London" in ada["notes"]
    assert ada["important_dates"][0]["kind"] == "birthday"
    assert set(ada["tags"]) == {"math", "history"}
    assert ada["custom_fields"]["X-CUSTOM"] == "kept"


async def test_vcard4_import_maps_pref_and_address(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/import/vcf",
        content=VCARD4.encode(),
        headers={"content-type": "text/vcard"},
    )
    assert response.status_code == 200, response.text
    grace = (await client.get("/api/v1/contacts")).json()["items"][0]
    assert grace["display_name"] == "Grace Hopper"
    by_kind = {channel["kind"]: channel for channel in grace["channels"]}
    assert by_kind["email"]["primary"] is True
    assert by_kind["url"]["value"] == "https://example.com"
    assert "Navy St" in by_kind["address"]["value"]


async def test_vcard_round_trip_preserves_escaping(
    client: AsyncClient, contacts_factory
) -> None:
    tricky = await create(
        client,
        display_name="Comma, Semicolon; Backslash \\ Name",
        notes="Line one\nLine two; with, punctuation \\ backslash",
    )
    exported = await client.get("/api/v1/export.vcf")
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/vcard")
    assert "BEGIN:VCARD" in exported.text

    fresh = await contacts_factory("fresh-vcf")
    imported = await fresh.post(
        "/api/v1/import/vcf",
        content=exported.text.encode(),
        headers={"content-type": "text/vcard"},
    )
    assert imported.status_code == 200, imported.text
    restored = (await fresh.get(f"/api/v1/contacts/{tricky['id']}")).json()
    assert restored["display_name"] == tricky["display_name"]
    assert restored["notes"] == tricky["notes"]


async def test_json_export_import_round_trip(
    client: AsyncClient, contacts_factory
) -> None:
    created = await create(client)
    exported = await client.get("/api/v1/export.json")
    assert exported.status_code == 200
    document = exported.json()
    assert document["version"] == 1

    fresh = await contacts_factory("fresh-json")
    imported = await fresh.post("/api/v1/import/json", json=document)
    assert imported.status_code == 200, imported.text
    assert imported.json()["imported"] == 1
    restored = (await fresh.get(f"/api/v1/contacts/{created['id']}")).json()
    assert restored["display_name"] == created["display_name"]
    assert restored["source"] == created["source"]


async def test_json_export_import_restores_a_merged_alias(
    client: AsyncClient, contacts_factory
) -> None:
    survivor = await create(client, display_name="Zoe")
    alias = await create(client, display_name="Aaron")
    merged = await client.post(
        "/api/v1/contacts/merge",
        json={
            "surviving_id": survivor["id"],
            "merged_ids": [alias["id"]],
            "confirmed": True,
        },
    )
    assert merged.status_code == 200, merged.text

    document = (await client.get("/api/v1/export.json")).json()
    # list_all orders by display_name, so the alias is exported before its survivor.
    assert [item["display_name"] for item in document["contacts"]] == ["Aaron", "Zoe"]

    fresh = await contacts_factory("fresh-merged")
    imported = await fresh.post("/api/v1/import/json", json=document)
    assert imported.status_code == 200, imported.text
    assert imported.json() == {"imported": 2, "skipped": 0}

    restored_alias = (await fresh.get(f"/api/v1/contacts/{alias['id']}")).json()
    restored_survivor = (await fresh.get(f"/api/v1/contacts/{survivor['id']}")).json()
    assert restored_alias["merged_into_id"] == survivor["id"]
    # The alias row is the exported one, not a copy of its survivor.
    assert restored_alias["display_name"] == "Aaron"
    assert restored_survivor["merged_into_id"] is None


async def test_vcard_export_handles_a_custom_field_named_like_a_standard_property(
    client: AsyncClient, contacts_factory
) -> None:
    created = await create(
        client, display_name="Ada Lovelace", custom_fields={"N": "text"}
    )

    exported = await client.get("/api/v1/export.vcf")

    assert exported.status_code == 200, exported.text
    assert "x-anotherme-custom" in exported.text.lower()
    assert "text" in exported.text

    fresh = await contacts_factory("fresh-vcf-custom")
    imported = await fresh.post(
        "/api/v1/import/vcf",
        content=exported.text.encode(),
        headers={"content-type": "text/vcard"},
    )
    assert imported.status_code == 200, imported.text
    restored = (await fresh.get(f"/api/v1/contacts/{created['id']}")).json()
    assert restored["custom_fields"]["N"] == "text"


async def test_vcard_export_restores_every_json_carried_custom_field(
    client: AsyncClient, contacts_factory
) -> None:
    created = await create(
        client,
        display_name="Ada Lovelace",
        custom_fields={"N": "text", "ORG": "Example"},
    )

    exported = await client.get("/api/v1/export.vcf")
    assert exported.text.lower().count("x-anotherme-custom") == 2

    fresh = await contacts_factory("fresh-vcf-customs")
    imported = await fresh.post(
        "/api/v1/import/vcf",
        content=exported.text.encode(),
        headers={"content-type": "text/vcard"},
    )
    assert imported.status_code == 200, imported.text
    restored = (await fresh.get(f"/api/v1/contacts/{created['id']}")).json()
    assert restored["custom_fields"] == {"N": "text", "ORG": "Example"}


async def test_import_preserves_unknown_json_fields(
    client: AsyncClient, contacts_factory
) -> None:
    from uuid import uuid4

    contact_id = str(uuid4())
    document = {
        "version": 1,
        "contacts": [
            {
                "id": contact_id,
                "display_name": "With extras",
                "x_custom": {"a": 1},
            }
        ],
    }
    fresh = await contacts_factory("fresh-extras")
    assert (
        await fresh.post("/api/v1/import/json", json=document)
    ).status_code == 200
    restored = (await fresh.get(f"/api/v1/contacts/{contact_id}")).json()
    assert restored["custom_fields"] == {"x_custom": {"a": 1}}


async def test_a_failed_import_writes_nothing(client: AsyncClient, contacts_factory) -> None:
    from uuid import uuid4

    fresh = await contacts_factory("atomic-import")
    first_id = str(uuid4())
    document = {
        "version": 1,
        "contacts": [
            {"id": first_id, "display_name": "Valid person"},
            {"id": str(uuid4()), "display_name": ""},  # invalid: a name is required
        ],
    }

    response = await fresh.post("/api/v1/import/json", json=document)

    assert response.status_code == 400
    assert (await fresh.get("/api/v1/contacts")).json()["total"] == 0
    assert (await fresh.get(f"/api/v1/contacts/{first_id}")).status_code == 404


async def test_import_rejects_oversized_and_malformed_payloads(
    client: AsyncClient,
) -> None:
    oversized = await client.post(
        "/api/v1/import/json",
        content=b"x" * (5 * 1024 * 1024 + 1),
        headers={"content-type": "application/json"},
    )
    assert oversized.status_code == 413

    malformed = await client.post(
        "/api/v1/import/json",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert malformed.status_code == 400

    bad_vcf = await client.post(
        "/api/v1/import/vcf",
        content=b"BEGIN:VCARD\nnot really",
        headers={"content-type": "text/vcard"},
    )
    assert bad_vcf.status_code == 400


async def test_internal_endpoints_require_proxy_token(client: AsyncClient) -> None:
    assert (await client.get("/internal/config")).status_code == 401
    headers = {"Authorization": f"Bearer {PROXY_TOKEN}"}
    config = await client.get("/internal/config", headers=headers)
    assert config.status_code == 200
    assert config.json()["app_id"] == "io.anotherme.contacts"
    migrations = await client.get("/internal/migrations", headers=headers)
    assert migrations.json()["applied"] == ["0001_initial", "0002_interactions"]


def test_app_never_imports_core() -> None:
    root = Path(__file__).resolve().parents[1] / "contacts_app"
    forbidden = re.compile(
        r"^\s*(?:from|import)\s+(?:app|kernel|core|anotherme_platform)(?:\.[A-Za-z0-9_]+)*\b",
        re.MULTILINE,
    )
    offenders = [
        path.name
        for path in sorted(root.rglob("*.py"))
        if forbidden.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


async def test_merge_demotes_duplicate_primary_channels(client: AsyncClient) -> None:
    survivor = await create(
        client,
        display_name="Ada Lovelace",
        channels=[{"kind": "email", "value": "ada@work.example", "primary": True}],
    )
    other = await create(
        client,
        display_name="Ada King",
        channels=[{"kind": "email", "value": "ada@home.example", "primary": True}],
    )

    merged = await client.post(
        "/api/v1/contacts/merge",
        json={
            "surviving_id": survivor["id"],
            "merged_ids": [other["id"]],
            "confirmed": True,
        },
    )
    assert merged.status_code == 200, merged.text
    emails = [
        channel for channel in merged.json()["contact"]["channels"] if channel["kind"] == "email"
    ]
    assert len(emails) == 2
    assert [channel["primary"] for channel in emails].count(True) == 1
    assert emails[0]["primary"] is True


async def test_merge_drops_the_survivors_relationship_to_a_merged_contact(
    client: AsyncClient,
) -> None:
    survivor = await create(client, display_name="Ada", relationships=[])
    alias = await create(
        client,
        display_name="Ada L.",
        relationships=[{"name": "Ada", "contact_id": survivor["id"], "label": "self"}],
    )
    updated = await client.patch(
        f"/api/v1/contacts/{survivor['id']}",
        json={
            "relationships": [
                {"name": "Ada L.", "contact_id": alias["id"], "label": "friend"}
            ]
        },
    )
    assert updated.status_code == 200, updated.text

    merged = await client.post(
        "/api/v1/contacts/merge",
        json={
            "surviving_id": survivor["id"],
            "merged_ids": [alias["id"]],
            "confirmed": True,
        },
    )
    assert merged.status_code == 200, merged.text

    stored = (await client.get(f"/api/v1/contacts/{survivor['id']}")).json()
    # The alias is the survivor now, so a link to it (or to the survivor itself) means nothing.
    assert [item["contact_id"] for item in stored["relationships"]] == []


async def test_import_refuses_an_alias_whose_survivor_is_missing(
    client: AsyncClient, contacts_factory
) -> None:
    survivor = await create(client, display_name="Zoe")
    alias = await create(client, display_name="Aaron")
    merged = await client.post(
        "/api/v1/contacts/merge",
        json={
            "surviving_id": survivor["id"],
            "merged_ids": [alias["id"]],
            "confirmed": True,
        },
    )
    assert merged.status_code == 200, merged.text
    document = (await client.get("/api/v1/export.json")).json()
    for item in document["contacts"]:
        if item["merged_into_id"] is not None:
            item["merged_into_id"] = str(uuid4())

    fresh = await contacts_factory("fresh-dangling-alias")
    response = await fresh.post("/api/v1/import/json", json=document)

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "INVALID_IMPORT"


async def test_search_returns_normalized_items(client: AsyncClient) -> None:
    created = await create(client, display_name="Grace Hopper")
    response = await client.get("/api/v1/search", params={"q": "hopper"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [created["id"]]
    assert items[0]["title"] == "Grace Hopper"
    assert items[0]["detail"] == " · ".join(channel["value"] for channel in created["channels"])


async def test_an_unrepresentable_vcard_channel_is_a_400_not_a_500(
    client: AsyncClient,
) -> None:
    """An over-long EMAIL is bad input, not a server fault; the import says so."""
    card = "BEGIN:VCARD\nVERSION:4.0\nFN:Long\nEMAIL:" + "a" * 2001 + "@example.com\nEND:VCARD\n"
    response = await client.post(
        "/api/v1/import/vcf",
        content=card.encode(),
        headers={"content-type": "text/vcard"},
    )
    assert response.status_code == 400, response.text


async def test_a_chunked_oversized_import_stops_at_the_limit(client: AsyncClient) -> None:
    """Chunked uploads carry no Content-Length; the reader must refuse without draining them."""
    consumed = 0

    async def chunks():
        nonlocal consumed
        for _ in range(10):
            consumed += 1
            yield b"x" * (1024 * 1024)

    response = await client.post("/api/v1/import/vcf", content=chunks())
    assert response.status_code == 413
    assert consumed < 10
