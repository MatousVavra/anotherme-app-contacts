# AnotherMe Contacts

An independent, single-user contacts application. It owns its domain data in
`/data/contacts.db` (SQLite, WAL) and speaks to Core only through the AnotherMe App SDK
contract: health probes, token-gated `/internal` endpoints, `/mcp` tools and the
OpenAI-compatible model gateway. It never imports Core, reads another app's data or sees
provider credentials.

## What it stores

Contacts with a display name, structured name parts, channels (`email`, `phone`,
`address`, `url`, `other`, with a label and at most one primary per kind), relationship
labels (optionally pointing at another contact), notes, important dates, tags,
interaction context, a source/provenance record with confidence for AI-assisted entries,
and free-form custom fields. Each contact also keeps a dated interaction history (summary,
source and optional source reference), and deleting a contact cascades its interactions.
Merged contacts stay as aliases (`merged_into_id`) so history is never destroyed.

## API

- `GET /api/v1/contacts?q=&tag=&include_merged=&limit=&offset=`
- `POST /api/v1/contacts`, `GET|PATCH|DELETE /api/v1/contacts/{id}`
- `GET|POST /api/v1/contacts/{id}/interactions` (newest first, `limit`/`offset`,
  `total` in the response), `DELETE /api/v1/contacts/{id}/interactions/{interaction_id}`
- `GET /api/v1/contacts/duplicates` (candidate groups only; never merges)
- `POST /api/v1/contacts/merge/preview`, `POST /api/v1/contacts/merge`
  (`confirmed: true` and an optional `field_choices` map are required)
- `GET /api/v1/export.json`, `GET /api/v1/export.vcf`,
  `POST /api/v1/import/json`, `POST /api/v1/import/vcf` (5 MiB limit)
- `GET /api/v1/ui/config`
- `GET /health/live`, `GET /health/ready`, `GET /internal/config`,
  `GET /internal/migrations` (internal endpoints require the proxy bearer token)

Deleting a contact is refused while it is a merge survivor or an alias; edit the
survivor instead. Merge rewrites other contacts' relationship links to the survivor and
returns how many were rewritten.

## MCP tools

Read-only: `contacts_search`, `contacts_get`, `contacts_interactions`,
`contacts_important_dates`. Writes (approval-required): `contacts_create`,
`contacts_update`, `contacts_record_interaction`, `contacts_merge`.
`contacts_merge` returns a preview and merges nothing until it is called again with
`confirmed: true`.


The web shell is served same-origin behind Core's authenticated proxy. Core requires CSRF protection on mutating requests, so the shell reads the session's CSRF token from Core's `GET /api/v1/auth/session` (same origin, derived from the `/apps/<id>/` prefix) and sends it as `X-CSRF-Token`.

## Backups and limits

Back up the `/data` volume (or `contacts.db` while stopped). JSON export preserves every
field; vCard export round-trips common fields and custom `X-` properties. The web UI is a
static shell served same-origin behind Core's authenticated proxy; untrusted text is
rendered with `textContent`.

## Development

```sh
python -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt -r requirements-test.txt
.venv/bin/pip install --no-deps ./sdk
.venv/bin/python -m pytest -q
```

Build the image from this repository root:

```sh
docker build -t anotherme-app-contacts .
```

## Releases

1. Bump `version` in `plugin.json` and tag `vX.Y.Z` (the tag must match).
2. The `release` workflow builds `linux/amd64` and `linux/arm64` and pushes
   `ghcr.io/matousvavra/anotherme-app-contacts` to GHCR using the repository's
   `GITHUB_TOKEN`.
3. Read the digest from the run summary and generate the catalog entry:

   ```sh
   python3 scripts/index-entry.py sha256:<64 hex>
   ```

4. Add or update that entry in Core's bundled `core/app/apps/catalog.json`.
