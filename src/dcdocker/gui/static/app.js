const token = new URLSearchParams(window.location.search).get("token") || "";
const form = document.querySelector("#build-form");
const buildType = document.querySelector("#build-type");
const fullImageFields = document.querySelector("#full-image-fields");
const kosPathRow = document.querySelector("#kos-path-row");
const status = document.querySelector("#status");
const planCard = document.querySelector("#plan-card");
const previewButton = document.querySelector("#preview");

function updateFields() {
  const fullImage = buildType.value === "kos-image";
  fullImageFields.hidden = !fullImage;
  kosPathRow.hidden = fullImage;
}

function setStatus(message, error = false) {
  status.textContent = message;
  status.classList.toggle("error", error);
}

async function api(path, options = {}) {
  const headers = {
    "X-DCDocker-Token": token,
    ...(options.headers || {}),
  };
  const response = await fetch(path, {...options, headers});
  const data = await response.json().catch(() => ({error: "Invalid server response"}));
  if (!response.ok) {
    throw new Error(data.error || `Request failed (HTTP ${response.status})`);
  }
  return data;
}

function formPayload() {
  const payload = {
    build_type: buildType.value,
    namespace: document.querySelector("#namespace").value,
    profile: document.querySelector("#profile").value,
    gdb: document.querySelector("#gdb").checked,
  };
  if (buildType.value === "dc-chain") {
    const kosPath = document.querySelector("#kos-path").value;
    if (kosPath) payload.kos_path = kosPath;
  } else {
    for (const [name, id] of [
      ["kos_ref", "kos-ref"],
      ["kos_ports_ref", "kos-ports-ref"],
      ["gldc_ref", "gldc-ref"],
      ["base_image", "base-image"],
    ]) {
      const value = document.querySelector(`#${id}`).value;
      if (value) payload[name] = value;
    }
  }
  return payload;
}

function fillOptions(listId, entries) {
  const list = document.querySelector(`#${listId}`);
  list.replaceChildren(...entries.map(entry => {
    const option = document.createElement("option");
    option.value = entry.ref || entry.name;
    if (entry.kind) option.label = entry.kind;
    return option;
  }));
}

async function discoverProfiles() {
  setStatus("Discovering profiles...");
  try {
    const entries = await api("/api/profiles");
    fillOptions("profiles", entries);
    setStatus(`Found ${entries.length} profiles. Choose one or type a custom value.`);
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function discoverSnapshots(button) {
  const source = button.dataset.source;
  setStatus(`Discovering ${source} refs...`);
  try {
    const entries = await api(`/api/snapshots/${encodeURIComponent(source)}`);
    fillOptions(button.dataset.target, entries);
    setStatus(`Found ${entries.length} ${source} refs.`);
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function preview(event) {
  event.preventDefault();
  previewButton.disabled = true;
  setStatus("Preparing build plan...");
  planCard.hidden = true;
  try {
    const result = await api("/api/plan", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(formPayload()),
    });
    document.querySelector("#plan-image").textContent = result.plan.image;
    document.querySelector("#plan-base").textContent =
      result.base_image || result.source.path;
    document.querySelector("#plan-command").textContent = result.plan.display_command;
    planCard.hidden = false;
    setStatus("Plan ready. No Docker build has started.");
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    previewButton.disabled = false;
  }
}

buildType.addEventListener("change", updateFields);
document.querySelector("#discover-profiles").addEventListener("click", discoverProfiles);
document.querySelectorAll(".discover").forEach(button => {
  button.addEventListener("click", () => discoverSnapshots(button));
});
form.addEventListener("submit", preview);
updateFields();
