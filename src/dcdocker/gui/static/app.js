const token = new URLSearchParams(window.location.search).get("token") || "";
const form = document.querySelector("#build-form");
const buildType = document.querySelector("#build-type");
const fullImageFields = document.querySelector("#full-image-fields");
const kosPathRow = document.querySelector("#kos-path-row");
const status = document.querySelector("#status");
const planCard = document.querySelector("#plan-card");
const previewButton = document.querySelector("#preview");
const startButton = document.querySelector("#start-build");
const cancelButton = document.querySelector("#cancel-build");
const jobLog = document.querySelector("#job-log");
const MAX_LOG_LINES = 2000;
const MAX_POLL_FAILURES = 5;
let currentJobId = null;
let logLines = [];
let nextLogLine = 0;
let pollFailures = 0;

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
    throw new Error(data.error || "Request failed (HTTP " + response.status + ")");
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
      const value = document.querySelector("#" + id).value;
      if (value) payload[name] = value;
    }
  }
  return payload;
}

// A datalist cannot hold headings, so each suggestion names its group (PRD R3).
function groupLabel(entry) {
  if (entry.ref === "master") return "original, moving branch";
  if (entry.kind === "release") return "original release";
  return "fork snapshot";
}

function fillOptions(listId, entries) {
  const list = document.querySelector("#" + listId);
  list.replaceChildren(...entries.map(entry => {
    const option = document.createElement("option");
    option.value = entry.ref || entry.name;
    if (entry.kind) option.label = groupLabel(entry);
    return option;
  }));
}

async function discoverProfiles() {
  setStatus("Discovering profiles...");
  try {
    const entries = await api("/api/profiles?refresh=1");
    fillOptions("profiles", entries);
    setStatus("Found " + entries.length +
      " profiles. Choose one or type a custom value.");
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function discoverSnapshots(button) {
  const source = button.dataset.source;
  setStatus("Discovering " + source + " refs...");
  try {
    const result = await api("/api/snapshots/" + encodeURIComponent(source) + "?refresh=1");
    fillOptions(button.dataset.target, result.entries);
    const failed = Object.entries(result.errors).filter(([, message]) => message);
    if (failed.length) {
      setStatus("Found " + result.entries.length + " " + source + " refs; " +
        failed.map(([group, message]) => group + " unavailable: " + message).join(" "), true);
    } else {
      setStatus("Found " + result.entries.length + " " + source +
        " refs: master, original releases, then fork snapshots.");
    }
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function preview(event) {
  event.preventDefault();
  previewButton.disabled = true;
  startButton.hidden = true;
  cancelButton.hidden = true;
  jobLog.hidden = true;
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
    startButton.hidden = false;
    startButton.textContent = buildType.value === "dc-chain"
      ? "Build toolchain" : "Build complete image";
    setStatus("Plan ready. No Docker build has started.");
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    previewButton.disabled = false;
  }
}

async function pollJob() {
  if (!currentJobId) return;
  try {
    const job = await api("/api/jobs/" + currentJobId + "?since=" + nextLogLine);
    pollFailures = 0;
    if (job.log_start > nextLogLine) {
      logLines.push("... " + (job.log_start - nextLogLine) + " lines skipped ...");
    }
    if (job.logs.length || job.log_start > nextLogLine) {
      logLines = logLines.concat(job.logs).slice(-MAX_LOG_LINES);
      jobLog.textContent = logLines.join("\n");
    }
    nextLogLine = job.log_end;
    jobLog.hidden = false;
    if (["succeeded", "failed", "cancelled"].includes(job.state)) {
      startButton.disabled = false;
      cancelButton.hidden = true;
      if (job.state === "succeeded") {
        setStatus("Build completed: " + job.image);
      } else {
        let message = job.error || "Build " + job.state + ".";
        if (job.summary && job.summary.headline) message += " " + job.summary.headline;
        if (job.log_path) message += " Full log: " + job.log_path;
        setStatus(message, job.state === "failed");
      }
      return;
    }
    cancelButton.hidden = false;
    cancelButton.disabled = job.state === "cancelling";
    setStatus(job.state === "cancelling" ? "Cancelling build..." : "Build running...");
    window.setTimeout(pollJob, 500);
  } catch (error) {
    pollFailures += 1;
    if (pollFailures > MAX_POLL_FAILURES) {
      setStatus(error.message + " Check that dcdocker gui is still running.", true);
      startButton.disabled = false;
      cancelButton.hidden = true;
      return;
    }
    setStatus("Lost contact with the GUI server; retrying...", true);
    window.setTimeout(pollJob, 500 * 2 ** pollFailures);
  }
}

async function startBuild() {
  startButton.disabled = true;
  setStatus("Starting Docker build...");
  try {
    const job = await api("/api/jobs", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(formPayload()),
    });
    currentJobId = job.job_id;
    logLines = [];
    nextLogLine = 0;
    pollFailures = 0;
    jobLog.textContent = "";
    await pollJob();
  } catch (error) {
    startButton.disabled = false;
    setStatus(error.message, true);
  }
}

async function cancelBuild() {
  if (!currentJobId) return;
  cancelButton.disabled = true;
  try {
    await api("/api/jobs/" + currentJobId + "/cancel", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: "{}",
    });
    setStatus("Cancellation requested...");
  } catch (error) {
    cancelButton.disabled = false;
    setStatus(error.message, true);
  }
}

buildType.addEventListener("change", updateFields);
document.querySelector("#discover-profiles").addEventListener("click", discoverProfiles);
document.querySelectorAll(".discover").forEach(button => {
  button.addEventListener("click", () => discoverSnapshots(button));
});
startButton.addEventListener("click", startBuild);
cancelButton.addEventListener("click", cancelBuild);
form.addEventListener("submit", preview);
updateFields();
