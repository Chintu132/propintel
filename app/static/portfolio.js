// Portfolio tab: KPI tiles, trend chart, needs-attention list, regions, property table.
import { h, api, fmt, changeNode, monthLabel, loading, errorBox, empty, select, field, whole, tone } from "./util.js";
import { state, metric, previousMonth, portfolioByMonth, groupFlags } from "./data.js";
import { card, kpiTile, sortableTable, flagCard, severityPill } from "./components.js";
import { drawChart, monthLabels, COLORS, SERIES } from "./charts.js";

export const TILE_IDS = ["occupancy_pct", "leased_pct", "delinquency_pct", "collections_pct", "renewal_conversion_pct", "avg_turn_days", "avg_new_effective_rent"];
const PROPERTY_METRICS = ["occupancy_pct", "delinquency_pct", "collections_pct", "renewal_conversion_3m_pct", "avg_turn_days", "avg_new_effective_rent"];
const REGION_METRICS = ["occupancy_pct", "leased_pct", "delinquency_pct", "collections_pct", "renewal_conversion_pct", "avg_turn_days"];

// Run an async section loader and show a loading or error state in its container.
export function section(container, loader, draw) {
  const run = async () => {
    container.replaceChildren(loading());
    try {
      const data = await loader();
      container.replaceChildren();
      draw(container, data);
    } catch (error) {
      container.replaceChildren(errorBox(error, run));
    }
  };
  return run();
}

export function render(root) {
  const catalog = state.catalog;
  const month = state.month;
  const first = catalog.months[0];

  const tiles = h("div", { class: "kpi-grid" });
  const trend = h("div", {});
  const attention = h("div", {});
  const regions = h("div", {});
  const table = h("div", {});

  const totalUnits = catalog.regions.reduce((sum, r) => sum + r.units, 0);
  root.append(
    h("div", { class: "page-head" },
      h("div", {}, h("h1", { text: "Portfolio overview" }),
        h("p", { class: "muted", text: `Northwind Residential: ${catalog.rows.length} communities, ${whole(totalUnits)} units, ${catalog.regions.length} regions. Showing ${monthLabel(month)}.` })),
      monthPicker()),
    tiles,
    h("div", { class: "grid two" }, card("Trends", trend, { id: "trend-card", sub: "Month-end values, January 2025 to the selected month" }),
      card("Needs attention", attention, { id: "attention-card" })),
    card("Regions", regions, { id: "regions-card", sub: `Month-end ${monthLabel(month)}. Green marks the best region on each measure and red the weakest.` }),
    card("Communities", table, { id: "property-card", sub: "Select a column heading to sort. Select a row to open the community." }),
    definitions());

  // KPI tiles
  section(tiles, () => portfolioByMonth(TILE_IDS, first, month), (box, byMonth) => {
    const prior = previousMonth(month);
    const months = catalog.months.slice(0, catalog.months.indexOf(month) + 1);
    for (const id of TILE_IDS) {
      const now = byMonth[month]?.[id];
      const before = prior ? byMonth[prior]?.[id] : null;
      const change = now !== undefined && before !== undefined && before !== null ? now - before : null;
      box.append(kpiTile({ id, value: now, change, compareLabel: prior ? `vs ${monthLabel(prior).split(" ")[0]}` : "", spark: months.map((m) => byMonth[m]?.[id]) }));
    }
  });

  trendCard(trend, month);

  // Needs attention
  section(attention, () => api("watchlist", { month }), (box, data) => drawAttention(box, data));

  // Regions
  section(regions, () => api("metrics", { metric_ids: REGION_METRICS, month, group_by: "region" }), (box, data) => drawRegions(box, data));

  // Property table (needs the watchlist for flag counts)
  section(table, () => Promise.all([
    api("metrics", { metric_ids: PROPERTY_METRICS, month, group_by: "property", components: true }),
    api("watchlist", { month }),
  ]), (box, [data, watch]) => drawProperties(box, data, watch));
}

export function monthPicker() {
  const months = [...state.catalog.months].reverse();
  const picker = select(months.map((m) => ({ value: m, label: monthLabel(m) })), state.month, (value) => {
    state.month = value;
    window.dispatchEvent(new CustomEvent("monthchange"));
  });
  return h("div", { class: "controls" }, field("Month", picker));
}

function trendCard(container, month) {
  const metricIds = state.catalog.metric_definitions.map((m) => m.id);
  const chartBox = h("div", { class: "chart-holder" });
  let metricId = "occupancy_pct";
  let mode = "portfolio";
  const first = state.catalog.months[0];

  const draw = async () => {
    chartBox.replaceChildren(loading());
    try {
      const def = metric(metricId);
      if (mode === "portfolio") {
        const data = await api("trend", { metric_ids: metricId, start: first, end: month });
        drawChart(chartBox, { type: "line", labels: monthLabels(data.rows.map((r) => r.month)), unit: def.unit,
          datasets: [{ label: `Portfolio ${def.label.toLowerCase()}`, data: data.rows.map((r) => r[metricId]), color: COLORS.primary }],
          title: `${def.label}, portfolio, ${monthLabel(first)} to ${monthLabel(month)}` });
      } else {
        const data = await api("metrics", { metric_ids: metricId, group_by: "region", by_month: true, start: first, end: month });
        const names = [...new Set(data.rows.map((r) => r.group_name))];
        const months = [...new Set(data.rows.map((r) => r.month))].sort();
        drawChart(chartBox, { type: "line", labels: monthLabels(months), unit: def.unit,
          datasets: names.map((name, i) => ({ label: name, color: SERIES[i], data: months.map((m) => data.rows.find((r) => r.group_name === name && r.month === m)?.[metricId] ?? null) })),
          title: `${def.label} by region` });
      }
      note.textContent = def.definition;
    } catch (error) {
      chartBox.replaceChildren(errorBox(error, draw));
    }
  };

  const picker = select(metricIds.map((id) => ({ value: id, label: metric(id).label })), metricId, (value) => { metricId = value; draw(); });
  const toggle = h("div", { class: "segmented", role: "group", "aria-label": "Chart scope" },
    ...[["portfolio", "Portfolio"], ["region", "By region"]].map(([value, label]) =>
      h("button", { type: "button", class: value === mode ? "on" : "", "aria-pressed": value === mode ? "true" : "false", onclick: (event) => {
        mode = value;
        toggle.querySelectorAll("button").forEach((b) => { const on = b === event.currentTarget; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
        draw();
      }, text: label })));
  const note = h("p", { class: "muted small chart-note" });
  container.append(h("div", { class: "toolbar" }, field("Measure", picker), toggle), chartBox, note);
  draw();
}

function drawAttention(box, data) {
  const groups = groupFlags(data.rows);
  if (!groups.length) { box.append(empty("No communities are flagged this month.")); return; }
  const highCount = data.rows.filter((r) => r.severity === "high").length;
  let onlyHigh = false;
  const list = h("ul", { class: "flag-list" });
  const summary = h("p", { class: "muted small" });
  const draw = () => {
    const shown = groups.filter((g) => !onlyHigh || g.top === "high");
    list.replaceChildren(...shown.map((g) => flagCard(onlyHigh ? { ...g, flags: g.flags.filter((f) => f.severity === "high") } : g)));
    summary.textContent = `${data.rows.length} flags across ${groups.length} communities, ${highCount} high priority.`;
  };
  const toggle = h("button", { type: "button", class: "chip", "aria-pressed": "false", onclick: () => {
    onlyHigh = !onlyHigh;
    toggle.setAttribute("aria-pressed", onlyHigh);
    toggle.classList.toggle("on", onlyHigh);
    draw();
  }, text: "High priority only" });
  box.append(h("div", { class: "toolbar" }, summary, toggle), list);
  draw();
}

function drawRegions(box, data) {
  const defs = REGION_METRICS.map(metric);
  const rows = data.rows;
  const best = {}, worst = {};
  for (const def of defs) {
    if (def.higher_is_better === null) continue;
    const values = rows.map((r) => r[def.id]).filter((v) => v !== null && v !== undefined);
    const top = def.higher_is_better ? Math.max(...values) : Math.min(...values);
    const bottom = def.higher_is_better ? Math.min(...values) : Math.max(...values);
    best[def.id] = top; worst[def.id] = bottom;
  }
  box.append(h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": "Region comparison" },
    h("table", {},
      h("thead", {}, h("tr", {}, h("th", { scope: "col", text: "Region" }), ...defs.map((d) => h("th", { scope: "col", class: "num", title: d.definition, text: d.label })))),
      h("tbody", {}, rows.map((row) => h("tr", {}, h("th", { scope: "row", text: row.group_name }),
        ...defs.map((d) => {
          const v = row[d.id];
          const cls = v === best[d.id] && best[d.id] !== worst[d.id] ? "good-text" : (v === worst[d.id] && best[d.id] !== worst[d.id] ? "bad-text" : "");
          return h("td", { class: `num ${cls}`, text: fmt(v, d.unit) });
        })))))));
}

const SAMPLE_METRICS = ["renewal_conversion_3m_pct", "avg_turn_days"];

// A value with its sample size next to it for the measures that rest on few events.
function sampleCell(row, id, def) {
  const text = fmt(row[id], def.unit);
  if (!SAMPLE_METRICS.includes(id)) return text;
  const part = row.components?.[id];
  const n = part?.denominator ?? row[`${id}_n`];
  if (n === undefined || n === null) return text;
  return h("span", {}, text, " ", h("span", { class: `sample${part?.low_sample ? " low" : ""}`, title: part?.low_sample ? "Low sample: few events behind this figure" : "Events behind this figure", text: `n=${whole(n)}` }));
}

function drawProperties(box, data, watch) {
  const flags = new Map();
  for (const f of watch.rows) {
    const entry = flags.get(f.property_id) || { count: 0, high: 0 };
    entry.count++;
    if (f.severity === "high") entry.high++;
    flags.set(f.property_id, entry);
  }
  const info = Object.fromEntries(state.catalog.rows.map((p) => [p.id, p]));
  const rows = data.rows.map((r) => ({ ...r, ...info[r.group_id], flagCount: flags.get(r.group_id)?.count || 0, high: flags.get(r.group_id)?.high || 0 }));
  const metricCol = (id) => {
    const def = metric(id);
    return { key: id, label: def.label.replace("Average ", "Avg "), align: "right", title: def.definition, firstDir: def.higher_is_better === false ? "asc" : "desc",
      render: (r) => sampleCell(r, id, def) };
  };
  const columns = [
    { key: "rank", label: "#", sortable: false, render: (_r, i) => String(i + 1) },
    { key: "name", label: "Community", rowHeader: true, firstDir: "asc", value: (r) => r.name, render: (r) => h("a", { href: `#/property/${r.id}`, class: "plink", text: r.name }) },
    { key: "region", label: "Region", firstDir: "asc", value: (r) => r.region, render: (r) => h("span", { class: "nowrap", text: r.region }) },
    { key: "units", label: "Units", align: "right", render: (r) => whole(r.units) },
    ...PROPERTY_METRICS.map(metricCol),
    { key: "flagCount", label: "Flags", align: "right", title: "Number of watchlist flags this month",
      value: (r) => r.high * 100 + r.flagCount,
      render: (r) => r.flagCount ? h("span", { class: `flag-count ${r.high ? "high" : "medium"}`, title: `${r.flagCount} flag${r.flagCount === 1 ? "" : "s"}${r.high ? `, ${r.high} high priority` : ""}`, text: String(r.flagCount) }) : h("span", { class: "muted", text: "–" }) },
  ];
  const wide = h("div", { class: "property-table" }, sortableTable({ columns, rows, sortKey: "occupancy_pct", sortDir: "desc", caption: "Communities ranked by the selected column",
    onRow: (row) => { location.hash = `#/property/${row.id}`; } }));
  box.append(wide, propertyCards(rows));
}

function definitions() {
  return h("details", { class: "card defs" }, h("summary", { text: "How each measure is defined" }),
    h("dl", {}, state.catalog.metric_definitions.flatMap((m) => [h("dt", { text: m.label }), h("dd", { text: m.definition })])),
    h("p", { class: "muted small", text: "Portfolio and region figures are always total numerators over total denominators, never an average of percentages." }));
}

// Phone layout: one card per community, with its own sort control.
function propertyCards(rows) {
  const options = [
    { value: "occupancy_pct:desc", label: "Occupancy, high to low" },
    { value: "occupancy_pct:asc", label: "Occupancy, low to high" },
    { value: "delinquency_pct:desc", label: "Delinquency, high to low" },
    { value: "renewal_conversion_pct:asc", label: "Renewal conversion, low to high" },
    { value: "avg_turn_days:desc", label: "Turn time, slowest first" },
    { value: "flags:desc", label: "Most flags first" },
    { value: "name:asc", label: "Name" },
  ];
  const list = h("ol", { class: "prop-cards" });
  const draw = (sort) => {
    const [key, dir] = sort.split(":");
    const read = (r) => (key === "flags" ? r.high * 100 + r.flagCount : key === "name" ? r.name : r[key]);
    const sorted = [...rows].sort((a, b) => {
      const x = read(a), y = read(b);
      const order = typeof x === "string" ? x.localeCompare(y) : (x ?? -Infinity) - (y ?? -Infinity);
      return dir === "asc" ? order : -order;
    });
    list.replaceChildren(...sorted.map((r) => h("li", { class: "prop-card" },
      h("div", { class: "flag-head" },
        h("a", { href: `#/property/${r.id}`, class: "plink", text: r.name }),
        r.flagCount ? h("span", { class: `flag-count ${r.high ? "high" : "medium"}`, title: `${r.flagCount} flags`, text: `${r.flagCount} flag${r.flagCount === 1 ? "" : "s"}` }) : null),
      h("p", { class: "muted small", text: `${r.region} \u00B7 Class ${r.class} \u00B7 ${whole(r.units)} units` }),
      h("dl", {}, PROPERTY_METRICS.flatMap((id) => [h("dt", { text: metric(id).label.replace("Average ", "Avg ") }), h("dd", {}, sampleCell(r, id, metric(id)))])))));
  };
  const picker = select(options, options[0].value, draw);
  draw(options[0].value);
  return h("div", { class: "property-cards" }, field("Sort by", picker), list);
}
