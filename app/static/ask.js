// Ask tab: a chat with starter questions, evidence, charts and follow-ups. Free-form questions go to
// the AI analyst when it is available; the analysis buttons always work and cost nothing.
import { h, api, post, monthLabel, select, field, loading, clear, uid } from "./util.js";
import { state, metric } from "./data.js";
import { renderMarkdown } from "./md.js";
import { drawChart, monthLabels, SERIES } from "./charts.js";
import { runAnalysis, matchAnalysis, describe, changedSpec, specFromPath } from "./analyses.js";

const MODES = {
  live: { label: "Live AI answer", cls: "live" },
  analysis: { label: "Analysis, no AI cost", cls: "analysis" },
  recorded: { label: "Recorded answer", cls: "analysis" },
  unavailable: { label: "AI analyst offline", cls: "warn" },
  budget_exhausted: { label: "Daily AI allowance used", cls: "warn" },
  session_limit: { label: "Question limit reached", cls: "warn" },
};

const NOTES = {
  unavailable: "The live AI analyst is not switched on right now. The analyses on this page use the same governed numbers and cost nothing.",
  budget_exhausted: "The live AI allowance for today has been used. The analyses on this page still work and use the same numbers.",
  session_limit: "You have reached the number of AI questions allowed in this session. The analyses on this page still work.",
};

const SOURCE_NAMES = {
  metrics: "Metrics", rank: "Ranking", trend: "Trend", compare: "Comparison", what_changed: "What changed",
  watchlist: "Needs attention", property_profile: "Community profile", upcoming_expirations: "Lease expirations", catalog: "Catalog",
};

const STARTERS = () => {
  const month = state.month;
  return [
    { text: "Which properties need attention this month and why?", spec: { kind: "watchlist", month } },
    { text: "Why did Cedar Commons occupancy drop since March?", spec: changedSpec("property", "cedar-commons", month, "2026-03") },
    { text: "Compare renewal conversion across regions over the last 6 months", spec: { kind: "compare", metric_id: "renewal_conversion_pct", to: month } },
    { text: "Rank properties by delinquency", spec: { kind: "rank", metric_id: "delinquency_pct", order: "worst", month, limit: 10 } },
    { text: "What's driving Summit View's occupancy gain?", spec: changedSpec("property", "summit-view", month, "2026-03") },
  ];
};

let view = null;

export function render(root) {
  if (!view) view = build();
  root.append(view);
}

function build() {
  const thread = h("div", { class: "thread", role: "log", "aria-live": "polite", "aria-label": "Conversation" });
  const intro = h("div", { class: "ask-intro" },
    h("p", {}, "Ask about occupancy, delinquency, renewals, turn times or pricing. Every number comes from the same governed analytics as the dashboard, and each answer lists its evidence."),
    h("p", { class: "muted small", text: "Live AI answers are limited to a few questions per visitor so the demo stays free to run. The analysis buttons below always work." }));
  const starters = h("div", { class: "chips", role: "group", "aria-label": "Suggested questions" });
  let busy = false;
  const controls = [];

  const setBusy = (value) => {
    busy = value;
    controls.forEach((c) => { c.disabled = value; });
    thread.querySelectorAll("button").forEach((c) => { c.disabled = value; });
    box.setAttribute("aria-busy", value);
  };

  const scrollDown = () => { thread.lastElementChild?.scrollIntoView({ block: "nearest", behavior: "smooth" }); };

  // ---- messages ------------------------------------------------------------
  const addUser = (text) => { thread.append(h("div", { class: "msg user" }, h("p", { text }))); scrollDown(); };
  const addPending = (text) => { const node = h("div", { class: "msg bot" }, loading(text)); thread.append(node); scrollDown(); return node; };

  const followUps = (items) => {
    if (!items || !items.length) return null;
    return h("div", { class: "chips follow", role: "group", "aria-label": "Follow-up questions" },
      items.map((item) => {
        const text = typeof item === "string" ? item : item.text;
        return h("button", { type: "button", class: "chip", onclick: () => (typeof item === "string" ? ask(text) : analyse(item.spec, text)), text });
      }));
  };

  const finish = (node, response, { question } = {}) => {
    const mode = MODES[response.mode] ? response.mode : "unavailable";
    const info = MODES[mode];
    node.replaceChildren(...[
      h("div", { class: "msg-head" }, h("span", { class: `badge mode ${info.cls}`, text: info.label }), usageNote(response.usage)),
      mode in NOTES ? h("p", { class: "note" }, response.message || NOTES[mode]) : null,
      response.answer_markdown && !(mode in NOTES) ? htmlNode(renderMarkdown(response.answer_markdown)) : null].filter(Boolean));
    if (response.chart) {
      const holder = h("div", { class: "chart-holder" });
      node.append(holder);
      const spec = chartSpec(response.chart, response.evidence || []);
      if (spec) drawChart(holder, spec); else holder.remove();
    }
    if (response.evidence && response.evidence.length) node.append(evidenceBlock(response.evidence));
    if (response.proposals && response.proposals.length) node.append(proposalsBlock(response.proposals));
    if (mode in NOTES) node.append(fallbackBlock(question, response.suggestions));
    const chips = followUps(response.follow_ups);
    if (chips) node.append(chips);
    scrollDown();
  };

  // A friendly offer of the deterministic analyses.
  const fallbackBlock = (question, suggestions) => {
    if (suggestions && suggestions.length) {
      return h("div", { class: "offer" }, h("p", { class: "small" }, "Run an analysis instead:"),
        h("div", { class: "chips" }, suggestions.map((item) => h("button", { type: "button", class: "btn", onclick: () => analyse(specFromPath(item.path), item.label), text: item.label }))));
    }
    const match = question ? matchAnalysis(question) : null;
    const quick = [
      { kind: "watchlist", month: state.month },
      { kind: "rank", metric_id: "delinquency_pct", order: "worst", month: state.month, limit: 10 },
      { kind: "compare", metric_id: "occupancy_pct", to: state.month },
    ];
    return h("div", { class: "offer" },
      h("p", { class: "small" }, match ? "The closest analysis to your question:" : "Try one of these instead:"),
      h("div", { class: "chips" }, (match ? [match] : quick).map((spec) =>
        h("button", { type: "button", class: "btn", onclick: () => analyse(spec, describe(spec)), text: `Run: ${describe(spec)}` }))));
  };

  // ---- actions ---------------------------------------------------------------
  async function ask(question) {
    question = question.trim();
    if (!question || busy) return;
    addUser(question);
    setBusy(true);
    const node = addPending("Thinking");
    let response;
    try {
      response = await post("ask", { question });
    } catch (error) {
      response = { mode: "unavailable", answer_markdown: "", evidence: [], follow_ups: [] };
    }
    finish(node, response, { question });
    setBusy(false);
  }

  async function analyse(spec, label) {
    if (busy) return;
    addUser(label || describe(spec));
    setBusy(true);
    const node = addPending("Running the analysis");
    try {
      finish(node, await runAnalysis(spec));
    } catch (error) {
      node.replaceChildren(h("div", { class: "state error", role: "alert" }, error.message || "The analysis could not be run."),
        h("button", { type: "button", class: "btn small", onclick: () => { node.remove(); analyse(spec, label); }, text: "Try again" }));
    }
    setBusy(false);
  }

  // ---- composer -------------------------------------------------------------
  const input = h("textarea", { id: "ask-input", rows: "2", maxlength: "500", placeholder: "For example: Which communities have the worst delinquency this month?" });
  const send = h("button", { type: "submit", class: "btn primary", text: "Ask" });
  controls.push(send);
  const composer = h("form", { class: "composer", onsubmit: (event) => { event.preventDefault(); const q = input.value; input.value = ""; ask(q); } },
    h("label", { for: "ask-input", class: "sr-only", text: "Your question" }), input, send);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); composer.requestSubmit(); }
  });

  for (const item of STARTERS()) {
    const button = h("button", { type: "button", class: "chip", onclick: () => ask(item.text), text: item.text });
    controls.push(button);
    starters.append(button);
  }

  const status = h("span", { class: "badge mode analysis", id: "ask-status", role: "status", text: "Checking AI status" });
  const recorded = h("section", { class: "card", hidden: true });
  const box = h("div", { class: "ask-layout" },
    h("div", { class: "page-head" }, h("div", {}, h("h1", { text: "Ask PropIntel" }), h("p", { class: "muted", text: "Plain-English questions about the Northwind Residential portfolio." })), status),
    intro,
    h("section", { class: "card" }, h("h2", { class: "sr-only", text: "Conversation" }), thread,
      h("div", { class: "starters" }, h("p", { class: "small muted", text: "Suggested questions" }), starters), composer),
    recorded, analysisPanel(analyse, controls));

  loadStatus(status);
  loadRecorded(recorded, (item) => {
    if (busy) return;
    addUser(item.question);
    const node = addPending("Loading");
    finish(node, { ...item, mode: "recorded" });
  }, controls);
  return box;
}

const htmlNode = (html) => { const div = h("div", { class: "md" }); div.innerHTML = html; return div; };

function usageNote(usage) {
  if (!usage || typeof usage !== "object") return null;
  const parts = [];
  for (const [key, value] of Object.entries(usage)) {
    const number = typeof value === "number" ? value : parseFloat(value);
    if (Number.isNaN(number)) continue;
    if (key === "model_calls" && number > 0) parts.push(`${number} model call${number === 1 ? "" : "s"}`);
    else if (key === "cost_usd" && number > 0) parts.push(`$${number.toFixed(4)}`);
  }
  return parts.length ? h("span", { class: "muted small", text: parts.join(" · ") }) : null;
}

// ---- charts from evidence ---------------------------------------------------

function chartSpec(chart, evidence) {
  const source = evidence.find((e) => e.evidence_id === chart.evidence_id);
  if (!source || !Array.isArray(source.rows) || !source.rows.length) return null;
  const ys = Array.isArray(chart.y) ? chart.y : [chart.y];
  const rows = source.rows;
  const unit = chart.unit || metric(ys[0]).unit || "count";
  const seriesKey = chart.series || (["group_name", "scope"].find((k) => k in rows[0] && new Set(rows.map((r) => r[k])).size > 1 && ys.length === 1 && chart.type !== "bar"));
  const type = chart.type === "bar" ? "bar" : "line";
  if (seriesKey) {
    const labels = [...new Set(rows.map((r) => r[chart.x]))];
    const names = [...new Set(rows.map((r) => r[seriesKey]))];
    return { type, unit, title: chart.title, labels: chart.x === "month" ? monthLabels(labels) : labels,
      datasets: names.map((name, i) => ({ label: name, color: SERIES[i % SERIES.length], data: labels.map((l) => rows.find((r) => r[seriesKey] === name && r[chart.x] === l)?.[ys[0]] ?? null) })) };
  }
  const labels = rows.map((r) => r[chart.x]);
  return { type, unit, title: chart.title, labels: chart.x === "month" ? monthLabels(labels) : labels, height: type === "bar" ? Math.max(220, rows.length * 26 + 60) : 260,
    datasets: ys.map((y, i) => ({ label: chart.label || (metric(y).label !== y ? metric(y).label : y.replace(/_/g, " ")), color: SERIES[i % SERIES.length], data: rows.map((r) => r[y]) })),
    ...(type === "bar" ? { indexAxis: "y" } : {}) };
}

// ---- evidence ----------------------------------------------------------------

function evidenceBlock(items) {
  const body = h("div", { class: "evidence-body" }, items.map(evidenceItem));
  return h("details", { class: "evidence" }, h("summary", { text: `Evidence (${items.length} ${items.length === 1 ? "source" : "sources"})` }), body);
}

function humanize(key) {
  const words = key.replace(/_/g, " ").replace(/\bpct\b/, "%");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function evidenceItem(item) {
  const rows = Array.isArray(item.rows) ? item.rows : [];
  const shown = rows.slice(0, 40);
  const keys = shown.length ? Object.keys(shown[0]) : [];
  const hasName = keys.some((k) => /name$/.test(k));
  const columns = keys.filter((k) => !(hasName && /(^|_)id$/.test(k)));
  const defs = (item.definitions || []).map((d) => (typeof d === "string" ? { label: "", definition: d } : d));
  const cellText = (value) => (value === null || value === undefined ? "" : typeof value === "number" ? String(Math.round(value * 100) / 100) : String(value));
  return h("div", { class: "evidence-item" },
    h("h4", {}, SOURCE_NAMES[item.function] || item.function, " ", h("code", { text: item.evidence_id })),
    shown.length ? h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": `Evidence data, ${SOURCE_NAMES[item.function] || item.function}` },
      h("table", {}, h("thead", {}, h("tr", {}, columns.map((c) => h("th", { scope: "col", text: humanize(c) })))),
        h("tbody", {}, shown.map((row) => h("tr", {}, columns.map((c) => h("td", { text: cellText(row[c]) }))))))) : h("p", { class: "muted small", text: "No rows." }),
    rows.length > shown.length ? h("p", { class: "muted small", text: `Showing ${shown.length} of ${rows.length} rows.` }) : null,
    defs.length ? h("details", { class: "defs-inline" }, h("summary", { text: "Metric definitions" }),
      h("dl", {}, defs.flatMap((d) => [h("dt", { text: d.label || d.id || "" }), h("dd", { text: d.definition || "" })]))) : null);
}

// ---- deterministic analysis panel -------------------------------------------------

function analysisPanel(analyse, controls) {
  const catalog = state.catalog;
  const monthOptions = [...catalog.months].reverse().map((m) => ({ value: m, label: monthLabel(m) }));
  const metricOptions = catalog.metric_definitions.filter((m) => m.higher_is_better !== null && (m.unit !== "count" || ["vacant_not_ready_units", "notice_units", "move_outs"].includes(m.id)))
    .map((m) => ({ value: m.id, label: m.label }));
  const reg = (node) => { controls.push(node); return node; };
  const run = (text, onclick) => reg(h("button", { type: "button", class: "btn", onclick, text }));

  const attMonth = select(monthOptions, state.month, null);
  const rankMetric = select(metricOptions, "delinquency_pct", null);
  const rankOrder = select([{ value: "worst", label: "Weakest first" }, { value: "best", label: "Strongest first" }], "worst", null);
  const rankMonth = select(monthOptions, state.month, null);

  const scopeOptions = [{ value: "portfolio:", label: "Whole portfolio" },
    ...catalog.regions.map((r) => ({ value: `region:${r.id}`, label: `${r.name} (region)` })),
    ...catalog.rows.map((p) => ({ value: `property:${p.id}`, label: p.name }))];
  const scope = select(scopeOptions, "property:cedar-commons", null);
  const monthsAsc = catalog.months.map((m) => ({ value: m, label: monthLabel(m) }));
  const from = select(monthsAsc, monthsAsc[monthsAsc.length - 4].value, null);
  const to = select(monthsAsc, state.catalog.latest_month, null);
  const hint = h("p", { class: "hint small", role: "status" });
  const cmpMetric = select(metricOptions, "renewal_conversion_pct", null);

  return h("details", { class: "card analysis-panel", open: true },
    h("summary", {}, h("h2", { text: "Run an analysis" }), h("span", { class: "muted small", text: "No AI needed. Results appear in the conversation above." })),
    h("div", { class: "analysis-grid" },
      h("div", { class: "analysis" }, h("h3", { text: "Needs attention" }), field("Month", reg(attMonth)),
        run("Run", () => analyse({ kind: "watchlist", month: attMonth.value }))),
      h("div", { class: "analysis" }, h("h3", { text: "Rank communities" }), field("Measure", reg(rankMetric)), field("Order", reg(rankOrder)), field("Month", reg(rankMonth)),
        run("Run", () => analyse({ kind: "rank", metric_id: rankMetric.value, order: rankOrder.value, month: rankMonth.value, limit: 10 }))),
      h("div", { class: "analysis" }, h("h3", { text: "What changed" }), field("Where", reg(scope)), field("From", reg(from)), field("To", reg(to)),
        hint,
        run("Run", () => {
          hint.textContent = "";
          if (from.value >= to.value) { hint.textContent = "Choose a starting month before the ending month."; return; }
          const [level, id] = scope.value.split(":");
          analyse({ kind: "changed", level, ids: id, from: from.value, to: to.value });
        })),
      h("div", { class: "analysis" }, h("h3", { text: "Compare regions, last 6 months" }), field("Measure", reg(cmpMetric)),
        run("Run", () => analyse({ kind: "compare", metric_id: cmpMetric.value, to: state.catalog.latest_month })))));
}

async function loadStatus(badge) {
  const set = (text, cls) => { badge.textContent = text; badge.className = `badge mode ${cls}`; };
  try {
    const data = await api("ask/status");
    if (data.live && data.budget === "available") set("Live AI available", "live");
    else if (data.live) set("Live AI allowance used for today", "warn");
    else set("Live AI off, analyses available", "warn");
  } catch {
    set("Live AI status unknown", "warn");
  }
}

async function loadRecorded(container, open, controls) {
  let items = [];
  try { items = await api("recorded"); } catch { return; }
  if (!Array.isArray(items) || !items.length) return;
  container.hidden = false;
  container.append(h("h2", { text: "Recorded examples" }),
    h("p", { class: "muted small", text: "Saved answers from the AI analyst, with their evidence. They cost nothing to view." }),
    h("div", { class: "chips" }, items.map((item) => {
      const button = h("button", { type: "button", class: "chip", onclick: () => open(item), text: item.question });
      controls.push(button);
      return button;
    })));
}

// ---- approval queue ------------------------------------------------------------
// The analyst can only propose follow-ups. A person approves or rejects them here; approving only records the decision.
const ACTION_NAMES = {
  call_property_manager: "Call the property manager",
  review_delinquent_accounts: "Review delinquent accounts",
  review_renewal_pricing: "Review renewal pricing",
  speed_up_make_readies: "Speed up make-readies",
  review_leasing_activity: "Review leasing activity",
};

function proposalsBlock(items) {
  return h("div", { class: "proposals", role: "group", "aria-label": "Proposed follow-ups" },
    h("p", { class: "small" }, "Proposed follow-ups (waiting for your approval, nothing has been done):"),
    items.map(proposalItem));
}

function proposalItem(item) {
  const status = h("span", { class: `badge mode ${item.status === "pending" ? "warn" : "analysis"}`, text: item.status });
  const buttons = h("span", { class: "decide" });
  const decide = async (decision) => {
    buttons.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try {
      const updated = await post(`proposals/${item.proposal_id}/decision`, { decision });
      status.textContent = updated.status;
      status.className = "badge mode analysis";
      buttons.remove();
    } catch (error) {
      buttons.replaceChildren(h("span", { class: "small", text: error.message || "Could not save the decision." }));
    }
  };
  if (item.status === "pending") {
    buttons.append(
      h("button", { type: "button", class: "btn", onclick: () => decide("approve"), text: "Approve" }),
      h("button", { type: "button", class: "btn", onclick: () => decide("reject"), text: "Reject" }));
  }
  return h("div", { class: "proposal" },
    h("div", {}, h("strong", { text: `${ACTION_NAMES[item.action] || item.action}: ${item.property_name}` }), " ", status),
    h("p", { class: "small", text: item.reason }),
    buttons);
}
