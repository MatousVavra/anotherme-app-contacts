-- Contacts-owned interaction history. Provenance is plain text: another app is referenced
-- by id, never read.
CREATE TABLE contact_interactions (
    id TEXT PRIMARY KEY,
    contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    occurred_at TEXT NOT NULL,
    summary TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    source_ref TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX ix_contact_interactions_contact
    ON contact_interactions (contact_id, occurred_at DESC, id);
