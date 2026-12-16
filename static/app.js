/* AnotherMe Contacts shell. All untrusted text is rendered with textContent. */
"use strict";

const state = {
  view: "list",
  query: "",
  tag: "",
  includeMerged: false,
  merge: null,
  selectedId: null,
  mode: "view",
};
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
  const next = message || "";
  const node = byId("status");
  if (node.textContent === next) return;
  node.textContent = next;
}

function initials(name) {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  const letters = words.length > 1 ? words[0][0] + words[words.length - 1][0] : words[0].slice(0, 2);
  return letters.toUpperCase();
}

function primaryChannel(contact) {
  return contact.channels.find((channel) => channel.primary) || contact.channels[0] || null;
}

function markSelected(id) {
  for (const row of byId("view").querySelectorAll(".contact")) {
    if (id && row.dataset.contactId === id) row.setAttribute("aria-current", "true");
    else row.removeAttribute("aria-current");
  }
}

/* -- list -------------------------------------------------------------------- */

function contactButton(contact) {
  const button = element("button", { type: "button", class: "contact" });
  button.dataset.contactId = contact.id;
  const body = element("span", { class: "contact-body" });
  body.append(element("span", { class: "contact-name", text: contact.display_name }));
  const channel = primaryChannel(contact);
  if (channel) body.append(element("span", { class: "contact-channel", text: channel.value }));
  if (contact.tags.length) {
    body.append(element("span", { class: "contact-tags", text: contact.tags.join(", ") }));
  }
  if (contact.merged_into_id) {
    body.append(element("span", { class: "contact-merged", text: "merged" }));
  }
  button.append(
    element("span", { class: "avatar", "aria-hidden": "true", text: initials(contact.display_name) }),
    body,
  );
  button.addEventListener("click", () => openDetail(contact.id));
  return button;
}

let listRequest = 0;
let duplicatesRequest = 0;
let lastGroupCard = null;
const loaded = { items: [], total: 0, nextOffset: 0 };

function groupInitial(name) {
  const first = name.trim()[0] || "";
  return /[a-z]/i.test(first) ? first.toUpperCase() : "#";
}

function updateTagOptions(items) {
  const tags = [...new Set(items.flatMap((contact) => contact.tags))].sort();
  byId("tag-options").replaceChildren(...tags.map((tag) => element("option", { value: tag })));
}

function renderRows(items) {
  const container = byId("contact-rows");
  container.replaceChildren();
  if (!items.length) {
    const empty = element("div", { class: "empty" });
    empty.append(
      element("p", {
        text: state.query || state.tag ? "No contacts match." : "No contacts yet.",
      }),
    );
    const cta = element("button", { type: "button", text: "Add a contact" });
    cta.addEventListener("click", () => openEditor(null));
    empty.append(cta);
    container.append(empty);
    return;
  }
  const sorted = [...items].sort((a, b) => a.display_name.localeCompare(b.display_name));
  let current = null;
  for (const contact of sorted) {
    const initial = groupInitial(contact.display_name);
    if (initial !== current) {
      container.append(element("h2", { class: "group-heading", text: initial }));
      current = initial;
    }
    container.append(contactButton(contact));
  }
}

async function loadPage(offset) {
  const token = ++listRequest;
  const params = new URLSearchParams({ limit: "200", offset: String(offset) });
  if (state.query) params.set("q", state.query);
  if (state.tag) params.set("tag", state.tag);
  if (state.includeMerged) params.set("include_merged", "true");
  const body = await request(`api/v1/contacts?${params}`);
  if (token !== listRequest || state.view !== "list") return;
  loaded.items = offset === 0 ? body.items : loaded.items.concat(body.items);
  loaded.total = body.total;
  loaded.nextOffset = offset + body.items.length;
  renderRows(loaded.items);
  updateTagOptions(loaded.items);
  setStatus(`Showing ${loaded.items.length} of ${loaded.total}`);
  byId("load-more").hidden = loaded.items.length >= loaded.total;
  if (
    state.selectedId &&
    loaded.items.length >= loaded.total &&
    !loaded.items.some((contact) => contact.id === state.selectedId)
  ) {
    // A contact outside this page may still match the filter; only the full result proves it gone.
    showList();
  }
  markSelected(state.selectedId);
}

async function renderDuplicates() {
  const token = ++duplicatesRequest;
  const body = await request("api/v1/contacts/duplicates");
  if (token !== duplicatesRequest || state.view !== "duplicates") return;
  const container = byId("contact-rows");
  container.replaceChildren();
  byId("load-more").hidden = true;
  setStatus(`${body.groups.length} duplicate group(s)`);
  if (!body.groups.length) {
    container.append(element("p", { class: "empty", text: "No duplicates found." }));
    return;
  }
  for (const group of body.groups) container.append(duplicateGroupCard(group));
}

function duplicateGroupCard(group) {
  const card = element("button", { type: "button", class: "duplicate-group" });
  card.append(
    element("span", { class: "duplicate-reason", text: group.reason }),
    element("span", { class: "duplicate-key", text: group.key }),
    element("span", { class: "duplicate-count", text: `${group.contact_ids.length} contact(s)` }),
  );
  card.addEventListener("click", () => {
    lastGroupCard = card;
    previewMerge(group);
  });
  return card;
}

/* -- detail pane ------------------------------------------------------------- */

function detailSection(title, ...children) {
  const section = element("section", { class: "detail-section" });
  section.append(element("h3", { text: title }));
  for (const child of children) section.append(child);
  return section;
}

function detailList(lines) {
  const list = element("ul", { class: "detail-list" });
  for (const line of lines) list.append(element("li", { text: line }));
  return list;
}

function technicalField(term, value) {
  return [element("dt", { text: term }), element("dd", { text: value })];
}

function renderDetail(contact) {
  const view = byId("contact-fields");
  view.replaceChildren();
  const channel = primaryChannel(contact);
  if (channel) view.append(element("p", { class: "detail-lead", text: channel.value }));
  if (contact.channels.length) {
    view.append(
      detailSection(
        "Channels",
        detailList(
          contact.channels.map(
            (item) =>
              `${item.kind}: ${item.value}${item.label ? ` (${item.label})` : ""}${
                item.primary ? " · primary" : ""
              }`,
          ),
        ),
      ),
    );
  }
  if (contact.important_dates.length) {
    view.append(
      detailSection(
        "Important dates",
        detailList(
          contact.important_dates.map(
            (item) => `${item.kind}: ${item.date}${item.label ? ` · ${item.label}` : ""}`,
          ),
        ),
      ),
    );
  }
  if (contact.relationships.length) {
    view.append(
      detailSection(
        "Relationships",
        detailList(
          contact.relationships.map(
            (item) =>
              `${item.name}${item.label ? ` · ${item.label}` : ""}${
                item.contact_id ? ` · ${item.contact_id}` : ""
              }`,
          ),
        ),
      ),
    );
  }
  if (contact.notes) {
    view.append(detailSection("Notes", element("p", { class: "detail-notes", text: contact.notes })));
  }
  if (contact.tags.length) {
    view.append(
      detailSection("Tags", element("p", { class: "detail-tags", text: contact.tags.join(" · ") })),
    );
  }
  if (!view.children.length) view.append(element("p", { class: "empty", text: "No details yet." }));

  // Same values the edit form shows, read-only.
  const technical = byId("technical-fields");
  technical.replaceChildren();
  const source = contact.source;
  const fields = element("dl", { class: "detail-list" });
  fields.append(
    ...technicalField("Source", source ? `${source.app_id} · ${source.record_id}` : "None"),
  );
  if (source && source.confidence !== null && source.confidence !== undefined) {
    fields.append(...technicalField("Confidence", String(source.confidence)));
  }
  if (source && source.passage) fields.append(...technicalField("Source passage", source.passage));
  const custom = contact.custom_fields || {};
  fields.append(
    ...technicalField(
      "Custom fields",
      Object.keys(custom).length ? JSON.stringify(custom) : "None",
    ),
  );
  fields.append(
    ...technicalField(
      "Merged state",
      contact.merged_into_id ? `Merged into ${contact.merged_into_id}` : "Not merged",
    ),
  );
  technical.append(fields);
}

function setMode(mode) {
  state.mode = mode;
  const editing = mode === "edit";
  byId("contact-view").hidden = editing;
  byId("interactions").hidden = editing;
  byId("contact-form").hidden = !editing;
  byId("contact-actions").hidden = editing;
  byId("detail-back").hidden = editing;
}

let detailRequest = 0;

async function openDetail(id) {
  const token = ++detailRequest;
  try {
    const contact = await request(`api/v1/contacts/${id}`);
    if (token !== detailRequest) return;
    // The merge pane owns #detail while it is open.
    if (state.merge) return;
    state.selectedId = contact.id;
    byId("contact-id").value = contact.id;
    byId("detail-title").textContent = contact.display_name;
    renderDetail(contact);
    byId("contact-actions").replaceChildren();
    const edit = element("button", { type: "button", text: "Edit" });
    edit.addEventListener("click", () => openEditor(contact));
    byId("contact-actions").append(edit);
    byId("merge-panel").hidden = true;
    mergeRequest += 1;
    state.merge = null;
    byId("detail").hidden = false;
    byId("contacts-layout").dataset.pane = "detail";
    markSelected(contact.id);
    setMode("view");
    loadInteractions(contact.id);
    byId("detail-title").focus();
  } catch (error) {
    if (token !== detailRequest) return;
    setStatus(error.message);
  }
}

function showList() {
  mergeRequest += 1;
  state.selectedId = null;
  state.merge = null;
  setMode("view");
  markSelected(null);
  byId("merge-panel").hidden = true;
  byId("detail").hidden = true;
  byId("contacts-layout").dataset.pane = "list";
}

/* -- merge ------------------------------------------------------------------- */

let mergeRequest = 0;

function resetMergePreview() {
  byId("merge-preview").hidden = true;
  byId("confirm-merge").checked = false;
  byId("apply-merge").disabled = true;
  byId("merge-conflicts").replaceChildren();
  byId("merge-summary").textContent = "";
}

function mergeMember(contact, first) {
  const label = element("label", { class: "merge-member" });
  const radio = element("input", { type: "radio", name: "survivor", value: contact.id });
  radio.checked = first;
  radio.addEventListener("change", () => {
    if (radio.checked) selectSurvivor(contact.id);
  });
  label.append(radio, element("span", { text: contact.display_name }));
  const channel = primaryChannel(contact);
  if (channel) label.append(element("span", { class: "merge-member-channel", text: channel.value }));
  return label;
}

function selectSurvivor(id) {
  if (!state.merge) return;
  state.merge.survivingId = id;
  state.merge.mergedIds = state.merge.members
    .filter((member) => member.id !== id)
    .map((member) => member.id);
  resetMergePreview();
  byId("merge-summary").textContent = `${state.merge.group.reason}: ${state.merge.group.key}`;
}

async function previewMerge(group) {
  const token = ++mergeRequest;
  try {
    const members = await Promise.all(
      group.contact_ids.map((id) => request(`api/v1/contacts/${id}`)),
    );
    if (token !== mergeRequest || state.view !== "duplicates" || !members.length) return;
    state.merge = {
      group,
      members,
      survivingId: members[0].id,
      mergedIds: members.slice(1).map((member) => member.id),
    };
    byId("detail-title").textContent = "Merge duplicates";
    resetMergePreview();
    byId("merge-members-list").replaceChildren(
      ...members.map((member, index) => mergeMember(member, index === 0)),
    );
    byId("merge-summary").textContent = `${group.reason}: ${group.key}`;
    byId("merge-panel").hidden = false;
    byId("detail").hidden = false;
    byId("contacts-layout").dataset.pane = "detail";
    setMode("view");
    byId("contact-view").hidden = true;
    byId("interactions").hidden = true;
    byId("contact-actions").hidden = true;
    byId("detail-title").focus();
    byId("merge-panel").scrollIntoView({ block: "start" });
  } catch (error) {
    if (token !== mergeRequest) return;
    setStatus(error.message);
  }
}

async function loadMergePreview() {
  if (!state.merge) return;
  const { survivingId, mergedIds } = state.merge;
  const button = byId("preview-merge");
  button.disabled = true;
  try {
    const preview = await request("api/v1/contacts/merge/preview", {
      method: "POST",
      body: JSON.stringify({ surviving_id: survivingId, merged_ids: mergedIds }),
    });
    if (!state.merge || state.merge.survivingId !== survivingId) return;
    byId("merge-summary").textContent =
      `Keep ${preview.survivor.display_name}; merge ${preview.merged.length} contact(s).`;
    const list = byId("merge-conflicts");
    list.replaceChildren();
    if (!preview.conflicts.length) list.append(element("li", { text: "No conflicts." }));
    for (const conflict of preview.conflicts) {
      list.append(
        element("li", {
          text: `${conflict.field}: ${conflict.values.map((item) => item.value).join(" | ")}`,
        }),
      );
    }
    byId("merge-preview").hidden = false;
    byId("confirm-merge").checked = false;
    byId("apply-merge").disabled = true;
  } catch (error) {
    setStatus(error.message);
  } finally {
    button.disabled = false;
  }
}

function cancelMerge() {
  showList();
  if (lastGroupCard && lastGroupCard.isConnected) lastGroupCard.focus();
}

async function applyMerge() {
  if (!state.merge) return;
  const { survivingId, mergedIds } = state.merge;
  const button = byId("apply-merge");
  const cancel = byId("cancel-merge");
  const preview = byId("preview-merge");
  button.disabled = true;
  cancel.disabled = true;
  preview.disabled = true;
  try {
    const result = await request("api/v1/contacts/merge", {
      method: "POST",
      body: JSON.stringify({ surviving_id: survivingId, merged_ids: mergedIds, confirmed: true }),
    });
    showList();
    if (await refresh()) setStatus(`Merged into ${result.contact.display_name}.`);
  } catch (error) {
    setStatus(error.message);
    button.disabled = !byId("confirm-merge").checked;
  } finally {
    cancel.disabled = false;
    preview.disabled = false;
  }
}

/* -- editor ------------------------------------------------------------------ */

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
    custom_fields: contact ? JSON.stringify(contact.custom_fields, null, 2) : "{}",
  };
  for (const [id, value] of Object.entries(fields)) byId(id).value = value;
  byId("channels").replaceChildren(
    ...(contact && contact.channels.length ? contact.channels : [{}]).map(channelRow),
  );
  byId("dates").replaceChildren(
    ...(contact && contact.important_dates.length ? contact.important_dates : []).map(dateRow),
  );
  byId("relationships").replaceChildren(
    ...(contact && contact.relationships.length ? contact.relationships : []).map(relationshipRow),
  );
  byId("contact-danger").hidden = !contact;
  byId("delete-contact").hidden = !contact;
  byId("editor-title").textContent = contact ? "Edit contact" : "New contact";
  byId("editor-status").textContent = "";
  byId("interaction-form").reset();
  byId("interaction-source").value = "manual";
  state.selectedId = contact ? contact.id : null;
  markSelected(state.selectedId);
  byId("detail-title").textContent = contact ? contact.display_name : "New contact";
  byId("merge-panel").hidden = true;
  mergeRequest += 1;
  state.merge = null;
  byId("detail").hidden = false;
  byId("contacts-layout").dataset.pane = "detail";
  setMode("edit");
  byId("display_name").focus();
}

function cancelEdit() {
  if (state.selectedId) openDetail(state.selectedId);
  else showList();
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
  const submit = byId("save-contact");
  if (submit.disabled) return;
  const label = submit.textContent;
  submit.disabled = true;
  submit.textContent = "Saving…";
  try {
    const payload = editorPayload();
    const saved = id
      ? await request(`api/v1/contacts/${id}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        })
      : await request("api/v1/contacts", { method: "POST", body: JSON.stringify(payload) });
    byId("editor-status").textContent = "";
    // The list's own status ("Showing N of M") must not swallow the action's message.
    if (await refresh()) setStatus("Saved.");
    await openDetail(saved.id);
  } catch (error) {
    byId("editor-status").textContent = error.message;
  } finally {
    submit.disabled = false;
    submit.textContent = label;
  }
}

async function removeContact() {
  const id = byId("contact-id").value;
  if (!id) return;
  if (!window.confirm("Delete this contact?")) return;
  try {
    await request(`api/v1/contacts/${id}`, { method: "DELETE" });
    showList();
    if (await refresh()) setStatus("Contact deleted.");
  } catch (error) {
    // The edit footer has its own alert; the view-mode danger zone reports to the page.
    if (byId("contact-form").hidden) setStatus(error.message);
    else byId("editor-status").textContent = error.message;
  }
}

/* -- interactions ------------------------------------------------------------ */

async function renderInteractions(contactId) {
  const list = byId("interaction-list");
  list.replaceChildren();
  byId("interaction-status").textContent = "";
  byId("interaction-count").textContent = "";
  if (!contactId) return;
  const body = await request(`api/v1/contacts/${contactId}/interactions?limit=200&offset=0`);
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

/* -- import / export --------------------------------------------------------- */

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
    if (await refresh()) setStatus(`Imported ${body.imported}, skipped ${body.skipped}.`);
  } catch (error) {
    setStatus(error.message);
  }
}

async function refresh() {
  try {
    if (state.view === "duplicates") await renderDuplicates();
    else await loadPage(0);
    return true;
  } catch (error) {
    setStatus(error.message);
    return false;
  }
}

/* -- wiring ------------------------------------------------------------------ */

let searchTimer = null;

function applySearch() {
  clearTimeout(searchTimer);
  const query = byId("search").value;
  const tag = byId("tag-filter").value;
  if (query === state.query && tag === state.tag) return;
  state.query = query;
  state.tag = tag;
  refresh();
}

function queueSearch() {
  clearTimeout(searchTimer);
  if (byId("search").value === state.query && byId("tag-filter").value === state.tag) return;
  searchTimer = setTimeout(applySearch, 250);
}

byId("search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  applySearch();
});
byId("search").addEventListener("input", queueSearch);
byId("tag-filter").addEventListener("input", queueSearch);
byId("search-clear").addEventListener("click", () => {
  byId("search").value = "";
  byId("tag-filter").value = "";
  byId("search").focus();
  applySearch();
});
byId("load-more").addEventListener("click", () =>
  loadPage(loaded.nextOffset).catch((error) => setStatus(error.message)),
);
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
    showList();
    refresh();
  });
}
byId("new-contact").addEventListener("click", () => openEditor(null));
byId("detail-back").addEventListener("click", () => {
  const id = state.selectedId;
  showList();
  const row = [...byId("view").querySelectorAll(".contact")].find(
    (item) => item.dataset.contactId === id,
  );
  if (row) row.focus();
  else if (lastGroupCard && lastGroupCard.isConnected) lastGroupCard.focus();
});
byId("add-channel").addEventListener("click", () => byId("channels").append(channelRow()));
byId("add-date").addEventListener("click", () => byId("dates").append(dateRow()));
byId("add-relationship").addEventListener("click", () =>
  byId("relationships").append(relationshipRow()),
);
byId("contact-form").addEventListener("submit", save);
byId("delete-contact").addEventListener("click", removeContact);
byId("delete-contact-view").addEventListener("click", removeContact);
byId("close-editor").addEventListener("click", cancelEdit);
byId("confirm-merge").addEventListener("change", (event) => {
  byId("apply-merge").disabled = !event.target.checked;
});
byId("preview-merge").addEventListener("click", loadMergePreview);
byId("apply-merge").addEventListener("click", applyMerge);
byId("cancel-merge").addEventListener("click", cancelMerge);
byId("import-form").addEventListener("submit", importFile);
byId("interaction-form").addEventListener("submit", addInteraction);

refresh();
