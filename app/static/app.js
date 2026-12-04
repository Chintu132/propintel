"use strict";

const referenceDate = "2026-06-30";
const worksheetCatalog = {
  dataset: "Illustrative worksheet",
  properties: [
    { id: "sample-cove", region: "harbor", name: "Cove Terrace" },
    { id: "sample-pier", region: "harbor", name: "Pier Court" },
    { id: "sample-grove", region: "foothills", name: "Grove House" },
    { id: "sample-meadow", region: "inland", name: "Meadow Place" },
  ],
};

const worksheetRows = {
  "sample-cove": [[90, 18, 20], [42000, 1, 240000, 4], [75, 3, 4], [2, 8, 0, null]],
  "sample-pier": [[95, 19, 20], [0, 0, 180000, 3], [50, 1, 2], [1, 5, 1, 12]],
  harbor: [[92.5, 37, 40], [42000, 1, 420000, 7], [66.67, 4, 6], [3, 7, 1, 12]],
  "sample-grove": [[null, 0, 0], [0, 0, 0, 0], [null, 0, 0], [0, null, 0, null]],
};

const metrics = [
  {
    tool: "get_occupancy", name: "Occupancy",
    fields: { occupancy_pct: "%", occupied_units: "units", rentable_units: "units" },
    note: v => v.rentable_units === 0 ? "No rentable units" : count(v.occupied_units) + " of " + count(v.rentable_units) + " rentable units occupied",
    example: "What share of rentable units is occupied in Harbor?",
  },
  {
    tool: "get_delinquency", name: "Delinquency",
    fields: { unpaid_cents: "USD cents", unpaid_charges: "charges", due_cents: "USD cents", due_charges: "charges" },
    note: v => count(v.unpaid_charges) + " of " + count(v.due_charges) + " due charges unpaid",
    example: "What is the unpaid balance in Harbor?",
  },
  {
    tool: "get_renewals", name: "Lease renewals",
    fields: { renewal_pct: "%", renewed_leases: "leases", eligible_leases: "leases" },
    note: v => v.eligible_leases === 0 ? "No eligible leases" : count(v.renewed_leases) + " of " + count(v.eligible_leases) + " eligible leases renewed",
    example: "How many eligible Harbor leases renewed in the 30-day window?",
  },
  {
    tool: "get_make_ready", name: "Make-ready",
    fields: { open_units: "units", avg_open_days: "days", completed_cycles: "cycles", avg_completed_days: "days" },
    note: v => v.avg_open_days == null ? "No open vacancy age available" : "Mean open age · " + format(v.avg_open_days, "days"),
    example: "How many Harbor units have open make-ready work?",
  },
];

const byId = id => document.getElementById(id);
const dateInput = byId("as-of");
const regionInput = byId("region");
const propertyInput = byId("property");
const questionForm = byId("question-form");
const number = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const count = value => value == null ? "—" : number.format(value);

let catalog = worksheetCatalog;
let connected = false;
let mode = "worksheet";
let dashboardRequest = 0;
let answerRequest = 0;
let recordingBundle;

function node(tag, content, className) {
  const element = document.createElement(tag);
  if (content != null) element.textContent = content;
  if (className) element.className = className;
  return element;
}

function label(value) {
  return String(value).replace(/_/g, " ").replace(/^./, char => char.toUpperCase());
}

function format(value, unit) {
  if (value == null) return "—";
  if (unit === "USD cents") return dollars.format(value / 100);
  if (unit === "%") return count(value) + "%";
  return unit ? count(value) + " " + unit : count(value);
}

function options(select, entries) {
  const previous = select.value;
  select.replaceChildren(...entries.map(([value, name]) => {
    const option = node("option", name);
    option.value = value;
    return option;
  }));
  if (entries.some(([value]) => value === previous)) select.value = previous;
}

function populateProperties() {
  const available = catalog.properties.filter(property => !regionInput.value || property.region === regionInput.value);
  options(propertyInput, [["", "All communities"], ...available.map(property => [property.id, property.name || property.id])]);
}

function useCatalog(next, region = "") {
  catalog = next;
  const regions = [...new Set(catalog.properties.map(property => property.region))].sort();
  options(regionInput, [["", "All regions"], ...regions.map(id => [id, label(id)])]);
  regionInput.value = regions.includes(region) ? region : "";
  populateProperties();
}

function currentFilters() {
  return { as_of: dateInput.value, property_id: propertyInput.value || null, region: regionInput.value || null };
}

function worksheetResults(filters) {
  const scope = worksheetCatalog.properties.filter(property =>
    (!filters.property_id || property.id === filters.property_id) &&
    (!filters.region || property.region === filters.region));
  const key = scope.length === 1 ? scope[0].id : filters.region;
  const rows = filters.as_of === referenceDate ? worksheetRows[key] : null;
  return metrics.map((metric, index) => ({
    metric: metric.tool,
    dataset: worksheetCatalog.dataset,
    filters: { ...filters, ...(metric.tool === "get_renewals" ? { window_days: 30 } : {}) },
    status: rows ? "observed" : "unknown",
    reason: rows ? null : scope.length ? "missing_snapshot" : "unknown_scope",
    values: rows ? Object.fromEntries(Object.keys(metric.fields).map((key, field) => [key, rows[index][field]])) : {},
    units: metric.fields,
  }));
}

function scopeText(filters) {
  return [filters.property_id, filters.region].filter(Boolean).join(" · ") || "All communities";
}

function listPairs(pairs) {
  const list = node("dl");
  for (const [key, value] of pairs) list.append(node("dt", key), node("dd", value));
  return list;
}

function details(title, content) {
  const wrapper = node("details");
  wrapper.append(node("summary", title), content);
  return wrapper;
}

function evidenceDetails(result, title = "Metric evidence") {
  const filters = result.filters || {};
  const values = result.values || {};
  const entries = [
    ["Metric tool", result.metric],
    ["Dataset", result.dataset],
    ["Reporting date", filters.as_of],
    ["Scope", scopeText(filters)],
    ["Renewal window", filters.window_days ? filters.window_days + " days" : null],
    ["Status", result.status ? label(result.status) : null],
    ["Reason", result.reason ? label(result.reason) : null],
    ["Evidence ID", result.evidence_id],
    ...Object.entries(values).map(([field, value]) => {
      const unit = result.units?.[field];
      const display = unit === "USD cents" && value != null ? count(value) + " USD cents" : format(value, unit);
      return [label(field), display];
    }),
  ];
  return details(title, listPairs(entries.filter(([, value]) => value != null)));
}

function renderDashboard(results, filters, notice = "") {
  byId("dashboard-status").textContent = [scopeText(filters), filters.as_of, notice].filter(Boolean).join(" · ");
  byId("cards").replaceChildren(...metrics.map(metric => {
    const result = results.find(item => item.metric === metric.tool);
    const [field] = Object.keys(metric.fields);
    const value = result?.status === "observed" ? result.values?.[field] : null;
    const card = node("article", null, "card");
    const unavailable = result?.status !== "observed";
    const reason = result?.reason === "missing_snapshot" ? "Missing snapshot" :
      result?.reason === "unknown_scope" ? "Unknown scope" : "Unavailable";
    const metricValue = unavailable ? reason : value == null ? "Undefined" :
      format(value, field === "open_units" ? null : result.units?.[field] ?? metric.fields[field]);
    const note = unavailable ? "No value for this selection" : metric.note(result.values);
    card.append(node("h3", metric.name), node("p", metricValue, "metric-value" + (value == null ? " unavailable" : "")),
      node("p", note, "metric-note"));
    if (result) card.append(evidenceDetails(result));
    return card;
  }));
}

async function request(path, options = {}, timeout = 5000) {
  const response = await fetch(path, { ...options, signal: AbortSignal.timeout(timeout) });
  return { ok: response.ok, body: await response.json() };
}

async function refreshDashboard() {
  const id = ++dashboardRequest;
  const filters = currentFilters();
  if (!connected) {
    renderDashboard(worksheetResults(filters), filters);
    return;
  }

  renderDashboard([], filters, "Loading dashboard");
  const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
  try {
    const { ok, body } = await request("/api/dashboard?" + query);
    if (!ok || !Array.isArray(body.metrics)) throw new Error("Dashboard unavailable");
    if (id === dashboardRequest) renderDashboard(body.metrics, filters);
  } catch {
    if (id === dashboardRequest) renderDashboard([], filters, "Dashboard unavailable. Apply filters to retry.");
  }
}

function showAnswer(title, status, content = []) {
  byId("answer-title").textContent = title;
  byId("answer-status").textContent = status;
  byId("answer").replaceChildren(...content);
}

function renderAnswer(title, answer, provenance) {
  const statuses = {
    answered: "Answered",
    insufficient_data: "Insufficient data",
    model_unavailable: "Live model unavailable",
    trace_unavailable: "Trace unavailable",
  };
  const content = [];
  if (provenance) content.push(node("p", provenance, "provenance"));
  if (answer.clarification) content.push(node("p", answer.clarification));
  if (answer.reason) content.push(node("p", label(answer.reason), "metric-note"));
  if (answer.claims?.length) {
    const claims = node("ul", null, "claims");
    for (const claim of answer.claims) {
      const item = node("li");
      item.append(node("span", label(claim.field)), node("strong", format(claim.value, claim.unit)));
      if (claim.evidence_id) item.title = claim.evidence_id;
      claims.append(item);
    }
    content.push(claims);
  }
  for (const result of answer.evidence || []) {
    const metric = metrics.find(item => item.tool === result.metric);
    content.push(evidenceDetails(result, (metric?.name || "Metric") + " evidence"));
  }
  if (answer.run_id || answer.usage?.length) {
    const usage = node("div");
    if (answer.run_id) usage.append(listPairs([["Run ID", answer.run_id]]));
    for (const [index, step] of (answer.usage || []).entries()) {
      usage.append(node("h3", "Model call " + (index + 1)),
        listPairs(Object.entries(step).filter(([, value]) => value != null).map(([key, value]) => [label(key), value])));
    }
    content.push(details("Run activity", usage));
  }
  showAnswer(title, statuses[answer.status] || "Answer unavailable", content);
}

function exampleButton(question, open) {
  const button = node("button", question, "example");
  button.type = "button";
  button.setAttribute("aria-pressed", "false");
  button.addEventListener("click", () => {
    for (const example of byId("examples").children) example.setAttribute("aria-pressed", String(example === button));
    open();
  });
  return button;
}

function showWorksheetExamples() {
  const source = "Illustrative worksheet · Harbor · June 30, 2026";
  const results = worksheetResults({ as_of: referenceDate, region: "harbor", property_id: null });
  byId("examples").replaceChildren(...metrics.map((metric, index) => exampleButton(metric.example, () => {
    const result = results[index];
    renderAnswer(metric.example, {
      status: "answered",
      claims: Object.entries(result.values).map(([field, value]) => ({ field, value, unit: result.units[field] })),
      evidence: [result],
    }, source);
  })));
}

function showRecordedExamples(bundle) {
  const source = ["Recorded evaluation", bundle.fixture, bundle.started_at, "Commit " + bundle.candidate_sha].join(" · ");
  showAnswer("Inspect a recording", "Choose a recorded example.", [node("p", source, "provenance")]);
  byId("examples").replaceChildren(...bundle.examples.map(example =>
    exampleButton(example.question, () => renderAnswer(example.question, example.answer, source))));
}

async function selectMode(next) {
  const id = ++answerRequest;
  mode = next;
  const examples = byId("examples");
  examples.replaceChildren();
  questionForm.hidden = next !== "live";
  byId("ask-button").disabled = false;

  const descriptions = {
    worksheet: "Explore answers from the bundled Harbor worksheet.",
    recorded: "Replay past evaluation answers from the miniature fixture.",
    live: "Send a new question to the server. Include the reporting date and community or region.",
  };
  byId("mode-description").textContent = descriptions[next];

  if (next === "worksheet") {
    showAnswer("Inspect a worksheet answer", "Choose an example to see its values and evidence.");
    showWorksheetExamples();
  } else if (next === "live") {
    showAnswer("Ask a live question", "Results will appear here after you run a question.");
  } else {
    showAnswer("Recordings", "Loading recordings…");
    try {
      if (!recordingBundle) {
        if (location.protocol === "file:") throw new Error("Server unavailable");
        const { ok, body } = await request("/api/recordings");
        if (!ok || !body.fixture || !body.started_at || !body.candidate_sha || !body.examples?.length) {
          throw new Error("Recordings unavailable");
        }
        recordingBundle = body;
      }
      if (id === answerRequest) showRecordedExamples(recordingBundle);
    } catch {
      if (id === answerRequest) showAnswer("Recordings unavailable", "Choose Worksheet to explore the bundled examples.");
    }
  }
}

questionForm.addEventListener("submit", async event => {
  event.preventDefault();
  const question = byId("question").value.trim();
  if (mode !== "live") return;
  if (!question) {
    showAnswer("Enter a question", "Add a metric, reporting date, and scope.");
    byId("question").focus();
    return;
  }

  const id = ++answerRequest;
  byId("ask-button").disabled = true;
  showAnswer(question, "Waiting for the live answer…");
  try {
    if (location.protocol === "file:") throw new Error("Server unavailable");
    const { body } = await request("/question", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    }, 30000);
    if (id !== answerRequest) return;
    if (body.status) renderAnswer(question, body, "Live response");
    else showAnswer(question, "The server could not process this question. Check the wording and try again.");
  } catch {
    if (id === answerRequest) showAnswer(question, "Live service unavailable. Try again or choose Worksheet or Recordings.");
  } finally {
    if (id === answerRequest) byId("ask-button").disabled = false;
  }
});

regionInput.addEventListener("change", populateProperties);
byId("filters").addEventListener("submit", event => {
  event.preventDefault();
  refreshDashboard();
});
for (const radio of document.querySelectorAll("input[name=mode]")) {
  radio.addEventListener("change", () => selectMode(radio.value));
}

async function initialize() {
  useCatalog(worksheetCatalog, "harbor");
  refreshDashboard();
  selectMode("worksheet");
  if (location.protocol === "file:") return;

  try {
    const { ok, body } = await request("/api/catalog");
    if (!ok || !Array.isArray(body.properties)) return;
    const region = regionInput.value;
    useCatalog(body, region);
    connected = true;
    byId("dashboard-source").textContent = "SQL dashboard";
    refreshDashboard();
  } catch {
    // The bundled worksheet remains usable when the server is unavailable.
  }
}

initialize();
