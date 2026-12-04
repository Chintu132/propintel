// Catalog state and the data loaders that several pages share.
import { api } from "./util.js";

export const state = { catalog: null, metrics: {}, month: null };

export async function loadCatalog() {
  if (state.catalog) return state.catalog;
  const catalog = await api("catalog");
  state.catalog = catalog;
  state.metrics = Object.fromEntries(catalog.metric_definitions.map((metric) => [metric.id, metric]));
  state.month = state.month || catalog.latest_month;
  return catalog;
}

export const metric = (id) => state.metrics[id] || { id, label: id, unit: "count", higher_is_better: null, definition: "" };
export const properties = () => state.catalog.rows;
export const property = (id) => properties().find((row) => row.id === id);

export function previousMonth(month) {
  const index = state.catalog.months.indexOf(month);
  return index > 0 ? state.catalog.months[index - 1] : null;
}

export function monthsBack(month, count) {
  const months = state.catalog.months;
  const index = Math.max(0, months.indexOf(month) - count);
  return months[index];
}

export const SEVERITY_RANK = { high: 2, medium: 1, low: 0 };

// Group watchlist flags by property, worst first.
export function groupFlags(rows) {
  const byProperty = new Map();
  for (const row of rows) {
    if (!byProperty.has(row.property_id)) {
      byProperty.set(row.property_id, { id: row.property_id, name: row.property_name, region: row.region, flags: [], top: "medium" });
    }
    const entry = byProperty.get(row.property_id);
    entry.flags.push(row);
    if (SEVERITY_RANK[row.severity] > SEVERITY_RANK[entry.top]) entry.top = row.severity;
  }
  return [...byProperty.values()].sort((a, b) =>
    SEVERITY_RANK[b.top] - SEVERITY_RANK[a.top]
    || b.flags.filter((f) => f.severity === "high").length - a.flags.filter((f) => f.severity === "high").length
    || b.flags.length - a.flags.length || a.name.localeCompare(b.name));
}

// Trend values keyed by month for the portfolio, as {month: {metric: value}}.
export async function portfolioByMonth(metricIds, start, end) {
  const out = {};
  const chunks = [];
  for (let i = 0; i < metricIds.length; i += 6) chunks.push(metricIds.slice(i, i + 6));
  const results = await Promise.all(chunks.map((ids) => api("trend", { metric_ids: ids, start, end })));
  for (const result of results) {
    for (const row of result.rows) out[row.month] = { ...(out[row.month] || {}), ...row };
  }
  return out;
}

export const SEVERITY_LABEL = { high: "High", medium: "Medium", low: "Low" };
