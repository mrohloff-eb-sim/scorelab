// Display server-owned job state so a run can be followed after closing and reopening this page.
const byId = id => document.getElementById(id);
const api = "/api/admin/training";
const activeStatuses = new Set(["queued", "running"]);
const sourceNames = {
  none: "No model yet",
  bundled: "Bundled synthetic baseline",
  local: "Locally activated model",
  configured: "Configured checkpoint",
};
const statusNames = {queued: "Queued", running: "Training", succeeded: "Completed", failed: "Failed"};
let state;
let pendingAction = false;
let online = false;
let timer;
let requestNumber = 0;
let actionError = "";
let lastCandidates = "";

function setText(element, value) {
  // Avoid repeated announcements and preserve selection between polls.
  if (element.textContent !== value) element.textContent = value;
}

async function request(path, options) {
  const response = await fetch(path, {cache: "no-store", ...options});
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = typeof data.detail === "string" ? data.detail
      : Array.isArray(data.detail) ? data.detail.map(issue => issue.msg).join(". ") : "";
    throw new Error(message || `Request failed (${response.status}).`);
  }
  return data;
}

function report(error) {
  const box = byId("request-error");
  box.hidden = !error;
  setText(box, error);
}

function countsText(counts) {
  // Older saved jobs have the split totals only. Keep those runs readable too.
  const splits = [
    ["Train", "train"], ["Validation", "val"], ["Test", "test"],
  ].map(([label, key]) => `${label}: ${counts[key]} (${counts["verified_" + key]} reviewed)`).join(" · ");
  if (!Number.isInteger(counts.region_reviews)) return splits;
  const unique = counts.verified_train + counts.verified_val + counts.verified_test;
  const reasons = [[counts.merged_reviews, "duplicate"], [counts.conflicting_reviews, "conflicting"],
    [counts.unusable_reviews, "unusable"]].filter(([count]) => count > 0).map(([count, label]) => `${count} ${label}`);
  const difference = reasons.length ? ` (${reasons.join(", ")})` : "";
  const heldOut = unique > 0 && counts.verified_train === 0
    ? " All reviewed images in this run were assigned to validation or testing." : "";
  return `${counts.region_reviews} region ${counts.region_reviews === 1 ? "review" : "reviews"} in this run produced ${unique} unique reviewed ${unique === 1 ? "image" : "images"}${difference}. ${splits}.${heldOut}`;
}

function make(tag, label, className) {
  const node = document.createElement(tag);
  if (label !== null) node.textContent = label;
  if (className) node.className = className;
  return node;
}

function metricText(label, m) {
  if (!Number.isFinite(m?.symbol_error_rate)) return `${label} was not measured`;
  const rate = (100*m.symbol_error_rate).toLocaleString(undefined, {maximumSignificantDigits:3});
  const groups = Number.isInteger(m.groups) ? `, ${m.groups} ${m.groups === 1 ? "work" : "works"}` : "";
  return `${label} ${rate}% symbol error (${m.token_edits} edits / ${m.reference_tokens} tokens, ${m.staves} crops${groups})`;
}

function createCandidate(item, disabled) {
  const row = make("article", null, "candidate");
  const info = make("div", null, "candidate-information");
  const date = new Date(item.created_at);
  const title = Number.isFinite(date.valueOf())
    ? date.toLocaleString(undefined, {dateStyle: "medium", timeStyle: "short"})
    : item.id;
  info.append(make("h3", title));
  const stats = [item.mode === "create" ? "Created from scratch" : "Retrained", `${item.epochs} epoch${item.epochs === 1 ? "" : "s"}`];
  stats.push(metricText("Validation", item.validation), metricText("Test", item.test));
  info.append(make("small", stats.join(" · ")));
  const details = make("details", null);
  details.dataset.candidate = item.id;
  details.append(make("summary", "Run details"), make("p", `Run ID: ${item.id}`));
  if (item.counts) details.append(make("p", countsText(item.counts)));
  if (item.seed != null) details.append(make("p", `Run seed ${item.seed} · Selected epoch ${item.selected_epoch}`));
  for (const [source, metric] of Object.entries(item.test?.by_source || {})) {
    details.append(make("p", metricText(`Test · ${source}`, metric)));
  }
  info.append(details);
  row.append(info);
  if (item.active) {
    row.append(make("span", "In use", "state"));
  } else {
    const button = make("button", "Activate", "btn small");
    button.type = "button";
    button.disabled = disabled || !item.can_activate;
    button.setAttribute("aria-label", `Activate model from ${title}`);
    button.addEventListener("click", () => change(`${api}/candidates/${encodeURIComponent(item.id)}/activate`, {}, "Candidate model activated."));
    row.append(button);
  }
  return row;
}

function renderCandidates(items, disabled) {
  const key = JSON.stringify([items, disabled, state.activation_pinned]);
  if (key === lastCandidates) return;
  lastCandidates = key;
  const container = byId("candidates");
  const expanded = new Set([...container.querySelectorAll("details[open]")].map(el => el.dataset.candidate));
  container.replaceChildren(...items.map(item => createCandidate(item, disabled)));
  for (const el of container.querySelectorAll("details")) el.open = expanded.has(el.dataset.candidate);
  const intro = byId("candidate-intro");
  intro.hidden = Boolean(items.length && state.activation_pinned);
  setText(intro, items.length ? "Activate a candidate to use it for subsequent scans."
    : "Completed candidates will appear here for review.");
}

function render() {
  if (!state) return;
  const {job, model} = state;
  const hasModel = model.source !== "none";
  const running = Boolean(job && activeStatuses.has(job.status));
  const disabled = pendingAction || !online || running || !state.ml_available;
  byId("start").disabled = disabled;
  byId("epochs").disabled = disabled;
  byId("seed").disabled = disabled;
  setText(byId("start"), hasModel ? "Retrain model" : "Create model");
  setText(byId("run-description"), hasModel
    ? "Continue from the scanner in use with generated samples and eligible reviewed regions."
    : "Train a new scanner from generated samples and eligible reviewed regions.");
  byId("dependencies").hidden = state.ml_available;
  setText(byId("model-name"), sourceNames[model.source] ?? model.source);
  byId("model-version-row").hidden = !model.version;
  byId("model-pin").hidden = !state.activation_pinned;
  setText(byId("model-version"), model.version || "");
  setText(byId("review-count"), String(state.eligible_reviews));
  const coverage = state.review_coverage;
  byId("review-coverage-row").hidden = !coverage;
  if (coverage) setText(byId("review-coverage"), `${coverage.bars} across ${coverage.scores} ${coverage.scores === 1 ? "score" : "scores"}`);

  byId("job").hidden = !job;
  if (job) {
    setText(byId("job-status"), statusNames[job.status] || job.status);
    byId("job-status").dataset.status = job.status;
    byId("job-stage").hidden = job.stage === statusNames[job.status];
    setText(byId("job-stage"), job.stage);
    setText(byId("epoch-label"), `Epochs completed: ${job.epoch} of ${job.epochs}`);
    const progress = byId("epoch-progress");
    progress.max = job.epochs;
    progress.value = job.epoch;
    byId("job-error").hidden = !job.error;
    setText(byId("job-error"), job.error || "");
    byId("job-counts").hidden = !job.counts;
    setText(byId("job-counts"), job.counts ? countsText(job.counts) : "");
    byId("job-metrics").hidden = !job.latest_validation && !job.validation;
    const metrics = running ? metricText("Latest validation", job.latest_validation)
      : [metricText("Selected validation", job.validation), metricText("Test", job.test)].join(" · ");
    setText(byId("job-metrics"), metrics);
  }
  renderCandidates(state.candidates, disabled);
}

async function refresh() {
  // Ignore older responses if a user starts a job while a background poll is in flight.
  const ticket = ++requestNumber;
  try {
    const data = await request(api);
    if (ticket !== requestNumber) return;
    state = data;
    online = true;
    report(actionError);
  } catch (error) {
    if (ticket !== requestNumber) return;
    online = false;
    report([actionError, `Could not refresh training settings. ${error.message} Retrying…`].filter(Boolean).join(" "));
  }
  render();
  const running = state?.job && activeStatuses.has(state.job.status);
  timer = setTimeout(refresh, running || !online ? 1200 : 8000);
}

async function change(path, body, successMessage) {
  if (pendingAction) return;
  pendingAction = true;
  clearTimeout(timer);
  requestNumber++;
  actionError = "";
  report("");
  render();
  try {
    await request(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    setText(byId("action-result"), successMessage);
  } catch (error) {
    actionError = error.message;
  } finally {
    pendingAction = false;
    await refresh();
  }
}

// Workspace selection is a server setting. This page only displays the active database.
async function showLibraryLocation() {
  const database = byId("workspace-database");
  try {
    const location = await request("/api/admin/workspace");
    database.textContent = location.database_path;
    byId("workspace-scores").textContent = String(location.score_count);
    byId("workspace-source").textContent = location.source;
  } catch (error) {
    database.textContent = "Could not read the active workspace. " + error.message;
  }
}
if (location.hash === "#workspace-recovery") byId("workspace-recovery").open = true;
showLibraryLocation();

byId("start-form").addEventListener("submit", event => {
  event.preventDefault();
  if (!byId("start").disabled) {
    const seed = byId("seed");
    change(`${api}/jobs`, {epochs: byId("epochs").valueAsNumber, seed: seed.value === "" ? null : seed.valueAsNumber}, "Training job requested.");
  }
});
refresh();
