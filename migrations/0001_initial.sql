-- Contacts-owned schema. People are app data, never Core data. Merged contacts stay as
-- aliases (merged_into_id) so provenance and history survive a merge.
CREATE TABLE contacts (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    given_name TEXT NOT NULL DEFAULT '',
    family_name TEXT NOT NULL DEFAULT '',
    additional_name TEXT NOT NULL DEFAULT '',
    channels_json TEXT NOT NULL DEFAULT '[]',
    relationships_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    important_dates_json TEXT NOT NULL DEFAULT '[]',
    tags_json TEXT NOT NULL DEFAULT '[]',
    interaction_context TEXT NOT NULL DEFAULT '',
    source_json TEXT,
    custom_fields_json TEXT NOT NULL DEFAULT '{}',
    merged_into_id TEXT REFERENCES contacts(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX ix_contacts_display_name ON contacts (display_name);
CREATE INDEX ix_contacts_merged_into ON contacts (merged_into_id);
