/* AnotherMe Contacts shell. All untrusted text is rendered with textContent. */
"use strict";

const state = { view: "list", query: "", tag: "", includeMerged: false, merge: null };
const byId = (id) => document.getElementById(id);

function element(tag, attributes = {}, children = []) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name === "text") node.textContent = value;
    else if (name === "class") node.className = value;
    else node.setAttribute(name, value);
  }
  for (const child of children) node.append(child);
  return node;
}

function apiUrl(path) {
  return new URL(path, document.baseURI);
}

let csrfToken = null;

function coreBase() {
  // Core serves the app at /apps/<id>/; the CSRF token lives on Core's own API.
  const marker = window.location.pathname.indexOf("/apps/");
  return marker > 0 ? window.location.pathname.slice(0, marker + 1) : "/";
}

async function csrfTokenValue() {
  if (csrfToken) return csrfToken;
  const core = new URL(coreBase(), window.location.origin);
  const response = await fetch(new URL("api/v1/auth/session", core), {
    credentials: "same-origin",
  });
  if (!response.ok) throw new Error("The Core session is not available.");
  const body = await response.json();
  csrfToken = body.csrf_token;
  return csrfToken;
}

async function request(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = { ...(options.headers || {}) };
  if (options.body) headers["Content-Type"] = headers["Content-Type"] || "application/json";
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    headers["X-CSRF-Token"] = await csrfTokenValue();
  }
  const response = await fetch(apiUrl(path), { ...options, headers });
  const text = await response.text();
  const body = text ? JSON.parse(text) : null;
  if (!response.ok) {
    const detail = body && body.detail;
    const message =
      typeof detail === "string"
        ? detail
        : detail && detail.message
          ? detail.message
          : `Request failed (${response.status})`;
    throw new Error(message);
  }
  return body;
}

function setStatus(message) {
  byId("status").textContent = message || "";
}

function contactButton(contact) {
  const button = element("button", { type: "button", class: "contact" });
  button.append(
    element("span", { class: "contact-name", text: contact.display_name }),
    element("span", {
      class: "contact-channels",
      text: contact.channels.map((channel) => channel.value).join(" · "),
    }),
  );
  if (contact.tags.length) {
    button.append(element("span", { class: "contact-tags", text: contact.tags.join(", ") }));
  }
  if (contact.merged_into_id) {
    button.append(element("span", { class: "contact-merged", text: "merged" }));
  }
  button.addEventListener("click", () => openEditor(contact));
  return button;
}

async function renderList() {
  const params = new URLSearchParams({ limit: "200" });
  if (state.query) params.set("q", state.query);
  if (state.tag) params.set("tag", state.tag);
  if (state.includeMerged) params.set("include_merged", "true");
  const body = await request(`api/v1/contacts?${params}`);
  const container = byId("view");
  container.replaceChildren();
  if (!body.items.length) {
    container.append(element("p", { class: "empty", text: "No contacts yet." }));
    return;
  }
  for (const contact of body.items) container.append(contactButton(contact));
  setStatus(`${body.total} contact(s)`);
}

async function renderDuplicates() {
  const body = await request("api/v1/contacts/duplicates");
  const container = byId("view");
  container.replaceChildren();
  if (!body.groups.length) {
    container.append(element("p", { class: "empty", text: "No duplicates found." }));
    return;
  }
  for (const [index, group] of body.groups.entries()) {
    const card = element("section", { class: "duplicate-group" });
    card.append(
      element("h2", { text: `${group.reason}: ${group.key}` }),
    );
    const rows = element("div", { class: "duplicate-rows" });
    for (const id of group.contact_ids) {
      const contact = await request(`api/v1/contacts/${id}`);
      const label = element("label", {});
      const radio = element("input", {
        type: "radio",
        // Index-keyed: a display name may hold quotes or repeat across groups.
        name: `survivor-${index}`,
        value: id,
      });
      label.append(radio, document.createTextNode(` ${contact.display_name}`));
      rows.append(label);
    }
    card.append(rows);
    const button = element("button", { type: "button", text: "Preview merge" });
    button.addEventListener("click", () => previewMerge(group, card));
    card.append(button);
    container.append(card);
  }
  setStatus(`${body.groups.length} duplicate group(s)`);
}

async function previewMerge(group, card) {
  const survivor = card.querySelector('input[type="radio"]:checked');
  if (!survivor) {
    setStatus("Choose which contact should survive.");
    return;
  }
  const mergedIds = group.contact_ids.filter((id) => id !== survivor.value);
  const preview = await request("api/v1/contacts/merge/preview", {
    method: "POST",
    body: JSON.stringify({ surviving_id: survivor.value, merged_ids: mergedIds }),
  });
  state.merge = { survivingId: survivor.value, mergedIds, preview };
  byId("merge-panel").hidden = false;
  byId("merge-summary").textContent =
    `Keep ${preview.survivor.display_name}; merge ${preview.merged.length} contact(s).`;
  const list = byId("merge-conflicts");
  list.replaceChildren();
  for (const conflict of preview.conflicts) {
    list.append(
      element("li", {
        text: `${conflict.field}: ${conflict.values.map((item) => item.value).join(" | ")}`,
      }),
    );
  }
  byId("confirm-merge").checked = false;
  byId("apply-merge").disabled = true;
}

async function applyMerge() {
  if (!state.merge) return;
  try {
    const result = await request("api/v1/contacts/merge", {
      method: "POST",
      body: JSON.stringify({
        surviving_id: state.merge.survivingId,
        merged_ids: state.merge.mergedIds,
        confirmed: true,
      }),
    });
    setStatus(`Merged into ${result.contact.display_name}.`);
    byId("merge-panel").hidden = true;
    state.merge = null;
    await renderDuplicates();
  } catch (error) {
    setStatus(error.message);
  }
}

function channelRow(channel = { kind: "email", value: "", label: "", primary: false }) {
  const row = element("div", { class: "channel-row" });
  const kind = element("select", { "aria-label": "Channel kind" });
  for (const option of ["email", "phone", "address", "url", "other"]) {
    const node = element("option", { value: option, text: option });
    if (option === channel.kind) node.selected = true;
    kind.append(node);
  }
  const value = element("input", { "aria-label": "Channel value", value: channel.value });
  const label = element("input", { "aria-label": "Channel label", value: channel.label });
  const primary = element("input", { type: "checkbox", "aria-label": "Primary" });
  primary.checked = Boolean(channel.primary);
  const remove = element("button", { type: "button", text: "Remove" });
  remove.addEventListener("click", () => row.remove());
  row.append(kind, value, label, primary, remove);
  return row;
}

function dateRow(entry = { kind: "birthday", date: "", label: "" }) {
  const row = element("div", { class: "channel-row" });
  const kind = element("input", { "aria-label": "Date kind", value: entry.kind });
  const date = element("input", { type: "date", "aria-label": "Date", value: entry.date });
  const label = element("input", { "aria-label": "Date label", value: entry.label });
  const remove = element("button", { type: "button", text: "Remove" });
  remove.addEventListener("click", () => row.remove());
  row.append(kind, date, label, remove);
  return row;
}

function relationshipRow(relationship = { name: "", label: "", contact_id: "" }) {
  const row = element("div", { class: "channel-row" });
  const name = element("input", { "aria-label": "Name", value: relationship.name });
  const label = element("input", { "aria-label": "Relationship label", value: relationship.label });
  const contactId = element("input", {
    "aria-label": "Contact id",
    value: relationship.contact_id || "",
  });
  const remove = element("button", { type: "button", text: "Remove" });
  remove.addEventListener("click", () => row.remove());
  row.append(name, label, contactId, remove);
  return row;
}

async function renderInteractions(contactId) {
  const list = byId("interaction-list");
  list.replaceChildren();
  byId("interaction-status").textContent = "";
  byId("interaction-count").textContent = "";
  if (!contactId) return;
  const body = await request(
    `api/v1/contacts/${contactId}/interactions?limit=200&offset=0`,
  );
  if (byId("contact-id").value !== contactId) return;
  byId("interaction-count").textContent = `Showing ${body.items.length} of ${body.total}`;
  if (!body.items.length) {
    list.append(element("li", { class: "empty", text: "No interactions recorded." }));
    return;
  }
  for (const interaction of body.items) {
    const details = element("div", { class: "interaction-details" });
    details.append(
      element("span", {
        class: "interaction-when",
        text: new Date(interaction.occurred_at).toLocaleString(),
      }),
      element("span", { class: "interaction-summary", text: interaction.summary }),
      element("span", {
        class: "interaction-source",
        text: interaction.source_ref
          ? `${interaction.source} · ${interaction.source_ref}`
          : interaction.source,
      }),
    );
    const remove = element("button", {
      type: "button",
      text: "Delete",
      "aria-label": `Delete interaction: ${interaction.summary}`,
    });
    remove.addEventListener("click", () => deleteInteraction(contactId, interaction.id));
    const row = element("li", { class: "interaction-row" });
    row.append(details, remove);
    list.append(row);
  }
}

function loadInteractions(contactId) {
  renderInteractions(contactId).catch((error) => {
    byId("interaction-status").textContent = error.message;
  });
}

async function deleteInteraction(contactId, interactionId) {
  if (!window.confirm("Delete this interaction?")) return;
  try {
    await request(`api/v1/contacts/${contactId}/interactions/${interactionId}`, {
      method: "DELETE",
    });
    await renderInteractions(contactId);
    byId("interaction-status").textContent = "Interaction deleted.";
  } catch (error) {
    byId("interaction-status").textContent = error.message;
  }
}

async function addInteraction(event) {
  event.preventDefault();
  const contactId = byId("contact-id").value;
  if (!contactId) return;
  const occurredAt = byId("interaction-occurred-at").value;
  const summary = byId("interaction-summary").value.trim();
  if (!occurredAt || !summary) {
    byId("interaction-status").textContent = "When and summary are required.";
    return;
  }
  const payload = {
    occurred_at: new Date(occurredAt).toISOString(),
    summary,
    source: byId("interaction-source").value.trim() || "manual",
  };
  const sourceRef = byId("interaction-source-ref").value.trim();
  if (sourceRef) payload.source_ref = sourceRef;
  try {
    await request(`api/v1/contacts/${contactId}/interactions`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    byId("interaction-form").reset();
    byId("interaction-source").value = "manual";
    await renderInteractions(contactId);
    byId("interaction-status").textContent = "Interaction added.";
  } catch (error) {
    byId("interaction-status").textContent = error.message;
  }
}

function openEditor(contact) {
  const fields = {
    "contact-id": contact ? contact.id : "",
    display_name: contact ? contact.display_name : "",
    given_name: contact ? contact.given_name : "",
    family_name: contact ? contact.family_name : "",
    additional_name: contact ? contact.additional_name : "",
    notes: contact ? contact.notes : "",
    interaction_context: contact ? contact.interaction_context : "",
    tags: contact ? contact.tags.join(", ") : "",
    source_app: contact && contact.source ? contact.source.app_id : "",
    source_record: contact && contact.source ? contact.source.record_id : "",
    source_confidence:
      contact && contact.source && contact.source.confidence !== null
        ? String(contact.source.confidence)
        : "",
    source_passage: contact && contact.source ? contact.source.passage || "" : "",
    custom_fields: contact
      ? JSON.stringify(contact.custom_fields, null, 2)
      : "{}",
  };
  for (const [id, value] of Object.entries(fields)) byId(id).value = value;
  byId("channels").replaceChildren(
    ...(contact && contact.channels.length ? contact.channels : [{}]).map(channelRow),
  );
  byId("dates").replaceChildren(
    ...(contact && contact.important_dates.length
      ? contact.important_dates
      : []
    ).map(dateRow),
  );
  byId("relationships").replaceChildren(
    ...(contact && contact.relationships.length
      ? contact.relationships
      : []
    ).map(relationshipRow),
  );
  byId("delete-contact").hidden = !contact;
  byId("editor-title").textContent = contact ? "Edit contact" : "New contact";
  byId("interactions").hidden = !contact;
  byId("interaction-form").reset();
  byId("interaction-source").value = "manual";
  if (contact) loadInteractions(contact.id);
  byId("editor").showModal();
}

function readRows(container, reader) {
  return [...container.children].map(reader).filter((item) => item !== null);
}

function editorPayload() {
  const channels = readRows(byId("channels"), (row) => {
    const [kind, value, label, primary] = row.children;
    return value.value.trim()
      ? {
          kind: kind.value,
          value: value.value.trim(),
          label: label.value.trim(),
          primary: primary.checked,
        }
      : null;
  });
  const dates = readRows(byId("dates"), (row) => {
    const [kind, date, label] = row.children;
    return date.value ? { kind: kind.value, date: date.value, label: label.value } : null;
  });
  const relationships = readRows(byId("relationships"), (row) => {
    const [name, label, contactId] = row.children;
    return name.value.trim()
      ? {
          name: name.value.trim(),
          label: label.value,
          contact_id: contactId.value.trim() || null,
        }
      : null;
  });
  const sourceApp = byId("source_app").value.trim();
  let customFields;
  try {
    customFields = JSON.parse(byId("custom_fields").value || "{}");
  } catch {
    throw new Error("Custom fields must be valid JSON.");
  }
  return {
    display_name: byId("display_name").value,
    given_name: byId("given_name").value,
    family_name: byId("family_name").value,
    additional_name: byId("additional_name").value,
    channels,
    important_dates: dates,
    relationships,
    notes: byId("notes").value,
    interaction_context: byId("interaction_context").value,
    tags: byId("tags")
      .value.split(",")
      .map((tag) => tag.trim())
      .filter(Boolean),
    source: sourceApp
      ? {
          app_id: sourceApp,
          record_id: byId("source_record").value || "unknown",
          passage: byId("source_passage").value || null,
          confidence: byId("source_confidence").value
            ? Number(byId("source_confidence").value)
            : null,
        }
      : null,
    custom_fields: customFields,
  };
}

async function save(event) {
  event.preventDefault();
  const id = byId("contact-id").value;
  try {
    const payload = editorPayload();
    if (id) {
      await request(`api/v1/contacts/${id}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
    } else {
      await request("api/v1/contacts", { method: "POST", body: JSON.stringify(payload) });
    }
    byId("editor").close();
    setStatus("Saved.");
    await refresh();
  } catch (error) {
    setStatus(error.message);
  }
}

async function removeContact() {
  const id = byId("contact-id").value;
  if (!id) return;
  try {
    await request(`api/v1/contacts/${id}`, { method: "DELETE" });
    byId("editor").close();
    setStatus("Contact deleted.");
    await refresh();
  } catch (error) {
    setStatus(error.message);
  }
}

async function importFile(event) {
  event.preventDefault();
  const file = byId("import-file").files[0];
  if (!file) return;
  const text = await file.text();
  const isVcard = file.name.toLowerCase().endsWith(".vcf");
  try {
    const body = await request(isVcard ? "api/v1/import/vcf" : "api/v1/import/json", {
      method: "POST",
      headers: { "Content-Type": isVcard ? "text/vcard" : "application/json" },
      body: text,
    });
    setStatus(`Imported ${body.imported}, skipped ${body.skipped}.`);
    await refresh();
  } catch (error) {
    setStatus(error.message);
  }
}

async function refresh() {
  try {
    if (state.view === "duplicates") await renderDuplicates();
    else await renderList();
  } catch (error) {
    setStatus(error.message);
  }
}

byId("search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  state.query = byId("search").value;
  state.tag = byId("tag-filter").value;
  refresh();
});
byId("include-merged").addEventListener("change", (event) => {
  state.includeMerged = event.target.checked;
  refresh();
});
for (const button of document.querySelectorAll("[data-view]")) {
  button.addEventListener("click", () => {
    state.view = button.dataset.view;
    for (const other of document.querySelectorAll("[data-view]")) {
      other.setAttribute("aria-pressed", String(other === button));
    }
    refresh();
  });
}
byId("new-contact").addEventListener("click", () => openEditor(null));
byId("add-channel").addEventListener("click", () => byId("channels").append(channelRow()));
byId("add-date").addEventListener("click", () => byId("dates").append(dateRow()));
byId("add-relationship").addEventListener("click", () =>
  byId("relationships").append(relationshipRow()),
);
byId("contact-form").addEventListener("submit", save);
byId("delete-contact").addEventListener("click", removeContact);
byId("close-editor").addEventListener("click", () => byId("editor").close());
byId("confirm-merge").addEventListener("change", (event) => {
  byId("apply-merge").disabled = !event.target.checked;
});
byId("apply-merge").addEventListener("click", applyMerge);
byId("import-form").addEventListener("submit", importFile);
byId("interaction-form").addEventListener("submit", addInteraction);

refresh();
