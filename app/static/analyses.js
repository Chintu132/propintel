// Deterministic analyses: each runs governed API calls and returns an answer in the same
// shape the Ask tab renders for live answers, so the tab is useful without any AI.
import { api, fmt, fmtChange, monthLabel } from "./util.js";
import { state, metric, property, monthsBack, groupFlags } from "./data.js";

const label = (id) => metric(id).label;
const evidence = (data) => ({ evidence_id: data.evidence_id, function: data.function, rows: data.rows, definitions: data.metric_definitions || [] });
const cell = (text) => String(text).replace(/\|/g, "/");
const table = (head, rows) => [`| ${head.join(" | ")} |`, `| ${head.map(() => "---").join(" | ")} |`, ...rows.map((r) => `| ${r.map(cell).join(" | ")} |`)].join("\n");

export async function runAnalysis(spec) {
  switch (spec.kind) {
    case "watchlist": return watchlist(spec);
    case "rank": return rank(spec);
    case "changed": return changed(spec);
    case "compare": return compare(spec);
    case "profile": return profile(spec);
    case "path": return fromPath(spec);
    default: throw new Error("Unknown analysis");
  }
}

async function watchlist({ month }) {
  const data = await api("watchlist", { month });
  const groups = groupFlags(data.rows);
  const high = data.rows.filter((r) => r.severity === "high").length;
  if (!groups.length) return { mode: "analysis", answer_markdown: `No communities are flagged in ${monthLabel(month)}.`, evidence: [evidence(data)], chart: null, follow_ups: [] };
  const lines = groups.map((g) => `- **${g.name}** (${g.region}, ${g.top} priority): ${g.flags.map((f) => f.message).join(" ")}`);
  return {
    mode: "analysis",
    answer_markdown: `**${data.rows.length} flags across ${groups.length} communities in ${monthLabel(month)}**, ${high} of them high priority.\n\n${lines.join("\n")}`,
    evidence: [evidence(data)], chart: null,
    follow_ups: groups.slice(0, 2).map((g) => ({ text: `What changed at ${g.name}?`, spec: changedSpec("property", g.id, month) })),
  };
}

export function changedSpec(level, id, to, from) {
  return { kind: "changed", level, ids: id, to, from: from || monthsBack(to, 3) };
}

async function rank({ metric_id, order, month, limit = 10 }) {
  const data = await api("rank", { metric_id, level: "property", month, order, limit });
  const def = metric(metric_id);
  const title = `${order === "worst" ? "Weakest" : "Strongest"} ${data.rows.length} communities by ${def.label.toLowerCase()}, ${monthLabel(month)}`;
  const body = table(["Rank", "Community", "Region", def.label, "Change vs last month"],
    data.rows.map((r) => [r.rank, r.group_name, r.region, fmt(r.value, def.unit), r.previous_value === null ? "n/a" : fmtChange(r.change, def.unit)]));
  const portfolio = data.portfolio ? `\n\nPortfolio ${def.label.toLowerCase()} is ${fmt(data.portfolio.value, def.unit)}.` : "";
  return {
    mode: "analysis", answer_markdown: `**${title}**\n\n${body}${portfolio}`,
    evidence: [evidence(data)],
    chart: { evidence_id: data.evidence_id, type: "bar", x: "group_name", y: "value", label: def.label, title, unit: def.unit },
    follow_ups: data.rows[0] ? [{ text: `What changed at ${data.rows[0].group_name}?`, spec: changedSpec("property", data.rows[0].group_id, month) }] : [],
  };
}

const KEY = ["occupancy_pct", "leased_pct", "delinquency_pct", "collections_pct", "renewal_conversion_pct", "avg_turn_days", "vacant_not_ready_units", "avg_new_effective_rent"];

async function changed({ level, ids, from, to }) {
  const data = await api("what-changed", { level, ids, from_month: from, to_month: to });
  const name = level === "portfolio" ? "the portfolio" : level === "property" ? property(ids)?.name || ids : state.catalog.regions.find((r) => r.id === ids)?.name || ids;
  const rows = KEY.map((id) => data.rows.find((r) => r.metric === id)).filter(Boolean);
  const findings = data.findings.length ? data.findings.map((f) => `- ${f}`).join("\n") : "Nothing moved enough to call out.";
  const body = table(["Measure", monthLabel(from), monthLabel(to), "Change"], rows.map((r) => [r.label, fmt(r.from, r.unit), fmt(r.to, r.unit), fmtChange(r.change, r.unit)]));
  const extra = data.contributors?.length ? `\n\n${data.contributors.map((c) => `- ${c.property} accounts for ${fmtChange(c.contribution, metric(c.metric).unit)} of the ${fmtChange(c.total_change, metric(c.metric).unit)} change in ${label(c.metric).toLowerCase()}.`).join("\n")}` : "";
  return {
    mode: "analysis", answer_markdown: `**What changed for ${name}, ${monthLabel(from)} to ${monthLabel(to)}**\n\n${findings}\n\n${body}${extra}`,
    evidence: [evidence(data)], chart: null, follow_ups: [],
  };
}

async function compare({ metric_id, to, months = 6 }) {
  const end = to || state.month;
  const start = monthsBack(end, months - 1);
  const def = metric(metric_id);
  const data = await api("metrics", { metric_ids: metric_id, group_by: "region", by_month: true, start, end });
  const monthsList = [...new Set(data.rows.map((r) => r.month))].sort();
  const names = [...new Set(data.rows.map((r) => r.group_name))];
  const lookup = (name, m) => data.rows.find((r) => r.group_name === name && r.month === m)?.[metric_id];
  const body = table(["Region", ...monthsList.map((m) => monthLabel(m, true))], names.map((n) => [n, ...monthsList.map((m) => fmt(lookup(n, m), def.unit))]));
  const last = monthsList[monthsList.length - 1], first = monthsList[0];
  const moves = names.map((n) => `${n} ${fmtChange(lookup(n, last) - lookup(n, first), def.unit)}`).join(", ");
  const title = `${def.label} by region, ${monthLabel(first)} to ${monthLabel(last)}`;
  return {
    mode: "analysis", answer_markdown: `**${title}**\n\n${body}\n\nChange over the period: ${moves}.`,
    evidence: [evidence(data)],
    chart: { evidence_id: data.evidence_id, type: "line", x: "month", y: metric_id, series: "group_name", title, unit: def.unit },
    follow_ups: [],
  };
}

const keyword = (m) => m.label.toLowerCase().replace(/^(average|physical) /, "");

// Best-effort mapping from a typed question to a deterministic analysis.
export function matchAnalysis(question) {
  const text = question.toLowerCase();
  const month = state.month;
  const named = state.catalog.rows.find((p) => text.includes(p.name.toLowerCase()));
  if (/attention|flag|watch|worry|problem|concern/.test(text)) return { kind: "watchlist", month };
  if (named && /(why|drop|fell|decline|gain|rose|driv|chang|since|trend)/.test(text)) return changedSpec("property", named.id, month);
  if (/region/.test(text) && /(compare|comparison|across|vs|versus)/.test(text)) {
    const id = state.catalog.metric_definitions.find((m) => text.includes(keyword(m)))?.id || "occupancy_pct";
    return { kind: "compare", metric_id: id, to: month };
  }
  if (/(rank|worst|best|top|lowest|highest|bottom)/.test(text)) {
    const found = state.catalog.metric_definitions.find((m) => text.includes(keyword(m)) || (m.id.startsWith("delinquency") && /delinquen|late|arrears/.test(text)));
    const id = found?.id || "occupancy_pct";
    const higher = metric(id).higher_is_better;
    let order = "worst";
    if (/\b(best|strongest)\b/.test(text)) order = "best";
    else if (/\b(worst|weakest)\b/.test(text)) order = "worst";
    else if (/(highest|top|most)/.test(text)) order = higher === false ? "worst" : "best";
    else if (/(lowest|bottom|least|fewest)/.test(text)) order = higher === false ? "best" : "worst";
    return { kind: "rank", metric_id: id, order, month, limit: 10 };
  }
  return null;
}

export function describe(spec) {
  switch (spec.kind) {
    case "watchlist": return `Needs attention, ${monthLabel(spec.month)}`;
    case "rank": return `${spec.order === "worst" ? "Weakest" : "Strongest"} communities by ${label(spec.metric_id).toLowerCase()}`;
    case "changed": return `What changed, ${monthLabel(spec.from)} to ${monthLabel(spec.to)}`;
    case "compare": return `${label(spec.metric_id)} by region`;
    case "profile": return `${property(spec.id)?.name || spec.id} profile`;
    case "path": return describePath(new URL(spec.path, "http://local").pathname);
    default: return "Analysis";
  }
}

async function profile({ id, month }) {
  const data = await api(`property/${id}`, { month });
  const name = data.property.name;
  const body = table(["Measure", "This month", "Last month", "Change", "Portfolio"], data.rows.map((r) => [
    r.label, fmt(r.value, r.unit), fmt(r.previous_value, r.unit), r.previous_value === null ? "" : fmtChange(r.change, r.unit),
    r.unit === "count" ? "" : fmt(r.portfolio_value, r.unit)]));
  const info = data.property;
  return {
    mode: "analysis",
    answer_markdown: `**${name}** (${info.region}, Class ${info.class}, ${info.units} units, built ${info.year_built}), ${monthLabel(data.args.month)}\n\n${body}`,
    evidence: [{ evidence_id: data.evidence_id, function: data.function, rows: data.rows, definitions: data.metric_definitions || [] }],
    chart: null,
    follow_ups: [{ text: `What changed at ${name}?`, spec: changedSpec("property", id, data.args.month) }],
  };
}

// Turn an API path suggested by the server into one of the analyses above.
export function specFromPath(path) {
  const url = new URL(path, "http://local");
  const q = (key) => url.searchParams.get(key);
  const month = q("month") || q("to_month") || state.month;
  const name = url.pathname.replace(/^\/api\//, "");
  if (name === "watchlist") return { kind: "watchlist", month };
  if (name === "rank" && q("metric_id")) {
    return { kind: "rank", metric_id: q("metric_id"), order: q("order") || "worst", month, limit: Number(q("limit")) || 10, level: q("level") || "property" };
  }
  if (name === "what-changed" && q("from_month") && q("to_month")) {
    return { kind: "changed", level: q("level") || "portfolio", ids: q("ids") || "", from: q("from_month"), to: q("to_month") };
  }
  if (name.startsWith("property/")) return { kind: "profile", id: decodeURIComponent(name.slice(9)), month };
  return { kind: "path", path };
}

async function fromPath({ path }) {
  const url = new URL(path, "http://local");
  const params = Object.fromEntries(url.searchParams.entries());
  const data = await api(url.pathname.replace(/^\/api\//, ""), params);
  return {
    mode: "analysis", answer_markdown: `Results for ${describePath(url.pathname)}.`,
    evidence: [{ evidence_id: data.evidence_id, function: data.function, rows: data.rows || [], definitions: data.metric_definitions || [] }],
    chart: null, follow_ups: [],
  };
}

const describePath = (p) => p.replace(/^\/api\//, "").replace(/[-_/]/g, " ");
