// Report tab: a monthly operations report built from the API, printable and downloadable as markdown.
import { h, api, fmt, fmtChange, changeNode, monthLabel, loading, errorBox, empty, download } from "./util.js";
import { state, metric, previousMonth, monthsBack, portfolioByMonth, groupFlags } from "./data.js";
import { plainTable, severityPill, propertyLink } from "./components.js";
import { monthPicker } from "./portfolio.js";
import { topActionsTable } from "./actions.js";

const KPI_IDS = ["occupancy_pct", "leased_pct", "vacant_not_ready_units", "delinquency_pct", "collections_pct", "renewal_conversion_pct",
  "avg_renewal_increase_pct", "avg_turn_days", "avg_new_effective_rent", "concession_rate_pct", "move_ins", "move_outs"];
const TABLE_IDS = ["occupancy_pct", "delinquency_pct", "renewal_conversion_3m_pct", "avg_turn_days"];

export function render(root) {
  const month = state.month;
  const body = h("div", { class: "report-body" }, loading("Building the report"));
  const actions = h("div", { class: "controls report-actions" });
  root.append(
    h("div", { class: "page-head no-print" },
      h("div", {}, h("h1", { text: "Monthly operations report" }), h("p", { class: "muted", text: "Built from the same governed numbers as the dashboard. Print the page to save a PDF." })),
      h("div", { class: "controls" }, monthPicker().firstChild, actions)),
    body);
  build(month).then((model) => {
    body.replaceChildren(draw(model));
    actions.replaceChildren(
      h("button", { type: "button", class: "btn", onclick: () => window.print(), text: "Print or save as PDF" }),
      h("button", { type: "button", class: "btn primary", id: "download-md", onclick: () => download(`propintel-report-${month}.md`, toMarkdown(model)), text: "Download markdown" }));
  }).catch((error) => body.replaceChildren(errorBox(error, () => { window.dispatchEvent(new CustomEvent("monthchange")); })));
}

async function build(month) {
  const prior = previousMonth(month);
  const first = prior || month;
  const [kpiData, watch, props, plan] = await Promise.all([
    portfolioByMonth(KPI_IDS, first, month),
    api("watchlist", { month }),
    api("metrics", { metric_ids: TABLE_IDS, month, group_by: "property" }),
    api("actions", { month }),
  ]);
  const kpis = KPI_IDS.map((id) => {
    const def = metric(id);
    const value = kpiData[month]?.[id];
    const before = prior ? kpiData[prior]?.[id] : null;
    return { id, label: def.label, unit: def.unit, better: def.higher_is_better, value, prior: before, change: before === null || before === undefined ? null : value - before };
  });
  const groups = groupFlags(watch.rows);
  const high = watch.rows.filter((r) => r.severity === "high").length;

  const sorted = [...props.rows].sort((a, b) => b.occupancy_pct - a.occupancy_pct);
  const regionRows = sorted;
  const flagged = new Set(groups.filter((g) => g.top === "high").map((g) => g.id));
  const top = regionRows.filter((row) => !flagged.has(row.group_id)).slice(0, 5);
  const bottom = regionRows.slice(-5).reverse();

  const from = monthsBack(month, 3);
  const changes = [];
  if (from !== month) {
    const picked = groups.slice(0, 5);
    const results = await Promise.all(picked.map((g) => api("what-changed", { level: "property", ids: g.id, from_month: from, to_month: month }).catch(() => null)));
    picked.forEach((g, i) => { if (results[i] && results[i].findings.length) changes.push({ id: g.id, name: g.name, region: g.region, findings: results[i].findings }); });
  }

  const get = (id) => kpis.find((k) => k.id === id);
  const sentence = (id, word) => {
    const k = get(id);
    const move = k.change === null ? "" : ` (${fmtChange(k.change, k.unit)} vs ${monthLabel(prior)})`;
    return `${word} was ${fmt(k.value, k.unit)}${move}.`;
  };
  const summary = [
    sentence("occupancy_pct", "Physical occupancy"),
    sentence("delinquency_pct", "Delinquency"),
    sentence("renewal_conversion_pct", "Renewal conversion"),
    sentence("avg_turn_days", "Average turn time"),
    groups.length ? `${watch.rows.length} flags across ${groups.length} communities need attention, ${high} of them high priority.` : "No communities are flagged this month.",
  ];
  return { month, prior, from, kpis, summary, groups, flagCount: watch.rows.length, high, top, bottom, changes, tableIds: TABLE_IDS, actions: plan.rows, actionNote: plan.note };
}

// ---- HTML --------------------------------------------------------------------

function draw(model) {
  const { month, prior } = model;
  const rankTable = (rows, caption) => plainTable({ caption, rows, columns: [
    { label: "Community", render: (r) => propertyLink(r.group_id, r.group_name) },
    ...TABLE_IDS.map((id) => ({ label: metric(id).label, align: "right", render: (r) => fmt(r[id], metric(id).unit) })),
  ] });
  return h("article", { class: "report" },
    h("header", { class: "report-head" },
      h("h2", { text: `Monthly operations report, ${monthLabel(month)}` }),
      h("p", { class: "muted", text: "Northwind Residential · Synthetic data for a fictional portfolio" })),
    h("section", {}, h("h3", { text: "Portfolio summary" }), h("ul", {}, model.summary.map((line) => h("li", { text: line })))),
    h("section", {}, h("h3", { text: "Key measures" }),
      plainTable({ caption: "Key measures against the prior month", rows: model.kpis, columns: [
        { label: "Measure", render: (k) => h("span", { title: metric(k.id).definition, text: k.label }) },
        { label: monthLabel(month), align: "right", render: (k) => fmt(k.value, k.unit) },
        { label: prior ? monthLabel(prior) : "Prior month", align: "right", render: (k) => fmt(k.prior, k.unit) },
        { label: "Change", align: "right", render: (k) => changeNode(k.change, k.unit, k.better) },
      ] })),
    h("section", {}, h("h3", { text: "Needs attention" }),
      model.groups.length ? h("ul", { class: "flag-list report-flags" }, model.groups.map((g) => h("li", { class: `flag-card ${g.top}` },
        h("div", { class: "flag-head" }, propertyLink(g.id, g.name), h("span", { class: "muted", text: g.region }), severityPill(g.top)),
        h("ul", { class: "reasons" }, g.flags.map((f) => h("li", { text: f.message })))))) : empty("No communities are flagged this month.")),
    h("section", { id: "report-actions" }, h("h3", { text: "Recommended actions" }), h("p", { class: "muted small", text: model.actionNote }), topActionsTable(model.actions)),
    h("section", {}, h("h3", { text: "Strongest five communities by occupancy" }), h("p", { class: "muted small", text: "Excluding communities that need attention." }), rankTable(model.top, "Strongest five communities")),
    h("section", {}, h("h3", { text: "Weakest five communities by occupancy" }), rankTable(model.bottom, "Weakest five communities")),
    h("section", {}, h("h3", { text: "Notable changes at flagged communities" }),
      h("p", { class: "muted small", text: `Movement from ${monthLabel(model.from)} to ${monthLabel(month)} for the five highest-priority communities.` }),
      model.changes.length ? model.changes.map((c) => h("div", { class: "change-block" }, h("h4", {}, propertyLink(c.id, c.name), " ", h("span", { class: "muted", text: c.region })),
        h("ul", { class: "findings" }, c.findings.map((f) => h("li", { text: f }))))) : empty("No notable changes to report.")),
    h("footer", { class: "report-foot muted small", text: "Roll-ups are total numerators over total denominators. Definitions are on the Portfolio tab. All data is synthetic." }));
}

// ---- markdown ------------------------------------------------------------------

const row = (cells) => `| ${cells.map((c) => String(c).replace(/\|/g, "/")).join(" | ")} |`;
const mdTable = (head, rows) => [row(head), row(head.map(() => "---")), ...rows.map(row)].join("\n");

export function toMarkdown(m) {
  const lines = [];
  lines.push(`# Monthly operations report, ${monthLabel(m.month)}`, "", "Northwind Residential. Synthetic data for a fictional portfolio.", "");
  lines.push("## Portfolio summary", "", ...m.summary.map((s) => `- ${s}`), "");
  lines.push("## Key measures", "", mdTable(["Measure", monthLabel(m.month), m.prior ? monthLabel(m.prior) : "Prior month", "Change"],
    m.kpis.map((k) => [k.label, fmt(k.value, k.unit), fmt(k.prior, k.unit), k.change === null ? "" : fmtChange(k.change, k.unit)])), "");
  lines.push("## Needs attention", "");
  if (!m.groups.length) lines.push("No communities are flagged this month.", "");
  for (const g of m.groups) {
    lines.push(`### ${g.name} (${g.region}, ${g.top} priority)`, "", ...g.flags.map((f) => `- ${f.message}`), "");
  }
  lines.push("## Recommended actions", "", m.actionNote, "");
  lines.push(m.actions.length ? mdTable(["Community", "Top action", "Gap to peer median", "How it is worked out"],
    m.actions.map((a) => [a.property, a.title, fmt(a.gap_usd, "usd"), a.arithmetic])) : "No community needs action this month.", "");
  const ranked = (rows) => mdTable(["Community", ...TABLE_IDS.map((id) => metric(id).label)], rows.map((r) => [r.group_name, ...TABLE_IDS.map((id) => fmt(r[id], metric(id).unit))]));
  lines.push("## Strongest five communities by occupancy", "", "Excluding communities that need attention.", "", ranked(m.top), "");
  lines.push("## Weakest five communities by occupancy", "", ranked(m.bottom), "");
  lines.push("## Notable changes at flagged communities", "", `Movement from ${monthLabel(m.from)} to ${monthLabel(m.month)}.`, "");
  if (!m.changes.length) lines.push("No notable changes to report.", "");
  for (const c of m.changes) lines.push(`### ${c.name} (${c.region})`, "", ...c.findings.map((f) => `- ${f}`), "");
  lines.push("---", "", "Roll-ups are total numerators over total denominators. All data is synthetic.", "");
  return lines.join("\n");
}
