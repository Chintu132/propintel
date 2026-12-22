// Property tab: one community's KPIs, trends, what changed, unit mix, expirations and make-ready queue.
import { h, api, fmt, fmtChange, changeNode, monthLabel, dateLabel, loading, errorBox, empty, select, field, whole, tone, clear } from "./util.js";
import { state, metric, property, monthsBack, groupFlags } from "./data.js";
import { card, kpiTile, plainTable, flagCard } from "./components.js";
import { drawChart, monthLabels, COLORS } from "./charts.js";
import { section, monthPicker } from "./portfolio.js";
import { actionsCard, peersCard } from "./actions.js";

const TILES = ["occupancy_pct", "leased_pct", "delinquency_pct", "collections_pct", "renewal_conversion_3m_pct", "avg_turn_days", "vacant_not_ready_units", "avg_new_effective_rent"];
const SAMPLE_IDS = ["renewal_conversion_3m_pct", "avg_turn_days"];
const TREND_IDS = ["occupancy_pct", "delinquency_pct", "collections_pct", "renewal_conversion_3m_pct", "avg_turn_days", "avg_new_effective_rent"];

export function render(root, params) {
  const catalog = state.catalog;
  const id = params[0] || "cedar-commons";
  const info = property(id);
  if (!info) {
    root.append(h("div", { class: "page-head" }, h("h1", { text: "Community not found" })),
      empty("That community is not in this portfolio."), h("p", {}, h("a", { href: "#/portfolio", text: "Back to the portfolio" })));
    return;
  }
  const month = state.month;

  const picker = select(catalog.rows.map((p) => ({ value: p.id, label: `${p.name} (${p.region})` })), id, (value) => { location.hash = `#/property/${value}`; });
  const flagsBox = h("div", {});
  const tiles = h("div", { class: "kpi-grid" });
  const trends = h("div", {});
  const changed = h("div", {});
  const mix = h("div", {});
  const expirations = h("div", {});
  const queue = h("div", {});
  const allMeasures = h("div", {});

  root.append(
    h("div", { class: "page-head" },
      h("div", {},
        h("p", { class: "crumb" }, h("a", { href: "#/portfolio", text: "Portfolio" }), " / ", info.region),
        h("h1", { text: info.name }),
        h("p", { class: "muted", text: `${info.region} · Class ${info.class} · ${whole(info.units)} units · Built ${info.year_built} · ${info.city} · ${monthLabel(month)}` })),
      h("div", { class: "controls" }, field("Community", picker), monthPicker().firstChild)),
    flagsBox, tiles,
    card("What to do first", actionsCard(id, month), { id: "prop-actions", sub: "Gaps to the peer group, largest first." }),
    card("Peer group", peersCard(id, month), { id: "prop-peers", sub: "The five communities most like this one by class, age, size, rent level and unit mix." }),
    card("Trends", trends, { id: "prop-trends", sub: `${info.name} against the portfolio (dashed), January 2025 to ${monthLabel(month)}` }),
    card("What changed", changed, { id: "prop-changed", sub: "Pick two months to see the drivers behind the movement." }),
    h("div", { class: "grid two" },
      card("Unit mix", mix, { id: "prop-mix" }),
      card("Upcoming lease expirations", expirations, { id: "prop-exp", sub: "Leases ending in the next 30, 60 and 90 days, as known at month end." })),
    card("Make-ready backlog", queue, { id: "prop-queue", sub: "Vacated units still waiting to be made ready." }),
    card("All measures", allMeasures, { id: "prop-all" }));

  const load = () => api(`property/${id}`, { month });

  section(flagsBox, () => api("watchlist", { month }), (box, data) => {
    const mine = groupFlags(data.rows.filter((r) => r.property_id === id))[0];
    if (!mine) { box.append(h("p", { class: "ok-banner", text: `${info.name} has no watchlist flags this month.` })); return; }
    box.append(h("div", { class: "attention" }, h("h2", { text: "Needs attention" }), h("ul", { class: "flag-list" }, flagCard(mine, { link: false }))));
  });

  const samples = () => api("metrics", { metric_ids: SAMPLE_IDS, level: "property", ids: id, month, components: true }).catch(() => null);
  section(tiles, () => Promise.all([load(), samples()]), (box, [data, sample]) => {
    const parts = sample?.rows?.[0]?.components || {};
    for (const rowId of TILES) {
      const row = data.rows.find((r) => r.metric === rowId);
      if (!row) {
        console.warn(`PropIntel: the community profile has no "${rowId}" measure`);
        box.append(kpiTile({ id: rowId, value: null, change: null, sub: "n/a" }));
        continue;
      }
      const notes = [];
      if (row.unit !== "count" && row.portfolio_value !== null && row.portfolio_value !== undefined) notes.push(`Portfolio ${fmt(row.portfolio_value, row.unit)}`);
      const den = row.denominator ?? parts[rowId]?.denominator;
      if (SAMPLE_IDS.includes(rowId) && den !== undefined && den !== null) notes.unshift(`n=${whole(den)}${row.low_sample || parts[rowId]?.low_sample ? ", low sample" : ""}`);
      else if (row.low_sample) notes.push("low sample");
      if (rowId === "delinquency_pct") {
        const split = delinquencySplit(data);
        if (split) notes.push(split);
      }
      box.append(kpiTile({ id: rowId, value: row.value, change: row.previous_value === null ? null : row.change, compareLabel: "vs last month", sub: notes.join(" \u00B7 ") }));
    }
  });

  section(allMeasures, load, (box, data) => {
    box.append(plainTable({ caption: "All measures for this community", rows: data.rows, columns: [
      { label: "Measure", render: (r) => h("span", { title: metric(r.metric).definition, text: r.label }) },
      { label: "This month", align: "right", render: (r) => fmt(r.value, r.unit) },
      { label: "Last month", align: "right", render: (r) => fmt(r.previous_value, r.unit) },
      { label: "Change", align: "right", render: (r) => changeNode(r.previous_value === null ? null : r.change, r.unit, metric(r.metric).higher_is_better) },
      { label: "Portfolio", align: "right", render: (r) => (r.unit === "count" ? "\u2013" : fmt(r.portfolio_value, r.unit)) },
    ] }));
  });

  section(trends, () => Promise.all([
    api("trend", { metric_ids: TREND_IDS, level: "property", ids: id, start: catalog.months[0], end: month }),
    api("trend", { metric_ids: TREND_IDS, start: catalog.months[0], end: month }),
  ]), (box, [mine, all]) => {
    const grid = h("div", { class: "chart-grid" });
    for (const mid of TREND_IDS) {
      const def = metric(mid);
      const holder = h("div", {});
      grid.append(h("figure", { class: "mini-chart" }, h("figcaption", { text: def.label }), holder));
      drawChart(holder, { type: "line", height: 190, labels: monthLabels(mine.rows.map((r) => r.month)), unit: def.unit, title: `${def.label} for ${info.name}`,
        datasets: [{ label: info.name, data: mine.rows.map((r) => r[mid]), color: COLORS.primary },
          { label: "Portfolio", data: all.rows.map((r) => r[mid]), color: COLORS.reference, dashed: true }] });
    }
    box.append(grid);
  });

  whatChanged(changed, { level: "property", ids: id, name: info.name });

  section(mix, load, (box, data) => {
    box.append(plainTable({ caption: "Unit mix", rows: data.unit_mix, empty: "No unit mix available.", columns: [
      { label: "Type", render: (r) => r.unit_type },
      { label: "Units", align: "right", render: (r) => whole(r.units) },
      { label: "Occupied", align: "right", render: (r) => `${whole(r.occupied_units)} (${(r.occupied_units / r.units * 100).toFixed(1)}%)` },
      { label: "Avg sq ft", align: "right", render: (r) => whole(r.avg_sqft) },
      { label: "Market rent", align: "right", render: (r) => fmt(r.avg_market_rent, "usd") },
      { label: "In-place rent", align: "right", render: (r) => fmt(r.avg_in_place_rent, "usd") },
    ] }));
  });

  section(expirations, load, (box, data) => {
    const rows = ["30", "60", "90"].map((days) => ({ days, ...data.expirations[days] }));
    box.append(plainTable({ caption: "Lease expirations", rows, columns: [
      { label: "Window", render: (r) => `Next ${r.days} days` },
      { label: "Ending", align: "right", render: (r) => whole(r.expiring) },
      { label: "Renewed", align: "right", render: (r) => whole(r.renewed) },
      { label: "Gave notice", align: "right", render: (r) => whole(r.notice_given) },
      { label: "Undecided", align: "right", render: (r) => whole(r.undecided) },
      { label: "Avg rent", align: "right", render: (r) => fmt(r.avg_rent, "usd") },
    ] }));
    const r90 = rows[2];
    if (r90.expiring) {
      const part = (n) => `${(n / r90.expiring * 100).toFixed(1)}%`;
      box.append(h("div", { class: "stack", role: "img", "aria-label": `Next 90 days: ${r90.renewed} renewed, ${r90.notice_given} gave notice, ${r90.undecided} undecided` },
        h("span", { class: "seg renewed", style: `width:${part(r90.renewed)}` }), h("span", { class: "seg notice", style: `width:${part(r90.notice_given)}` }), h("span", { class: "seg undecided", style: `width:${part(r90.undecided)}` })),
        h("p", { class: "legend small muted" }, h("span", { class: "key renewed" }), "Renewed ", h("span", { class: "key notice" }), "Gave notice ", h("span", { class: "key undecided" }), "Undecided (next 90 days)"));
    }
  });

  section(queue, load, (box, data) => {
    const rows = data.make_ready_queue;
    if (!rows.length) { box.append(empty("No units are waiting to be made ready.")); return; }
    const over = rows.filter((r) => r.days_waiting > 30).length;
    box.append(h("p", { class: "small" }, `${rows.length} units waiting, ${over} for more than 30 days.`),
      plainTable({ caption: "Make-ready backlog", rows, columns: [
        { label: "Unit", render: (r) => r.unit_number },
        { label: "Type", render: (r) => r.unit_type },
        { label: "Vacated", render: (r) => dateLabel(r.vacated_on) },
        { label: "Days waiting", align: "right", render: (r) => h("span", { class: r.days_waiting > 30 ? "bad-text" : "", text: whole(r.days_waiting) }) },
      ] }));
  });
}

/** The what-changed panel, used for a community or the whole portfolio. */
export function whatChanged(container, { level, ids, name }) {
  const months = state.catalog.months;
  let to = state.month;
  let from = monthsBack(to, 3);
  const result = h("div", {});
  const opts = months.map((m) => ({ value: m, label: monthLabel(m) }));
  const fromSel = select(opts, from, (v) => { from = v; run(); });
  const toSel = select(opts, to, (v) => { to = v; run(); });
  const run = async () => {
    if (from >= to) { result.replaceChildren(empty("Choose a starting month that is earlier than the ending month.")); return; }
    result.replaceChildren(loading());
    try {
      const data = await api("what-changed", { level, ids, from_month: from, to_month: to });
      result.replaceChildren(drawChanged(data, from, to));
    } catch (error) { result.replaceChildren(errorBox(error, run)); }
  };
  container.append(h("div", { class: "toolbar" }, field("From", fromSel), field("To", toSel)), result);
  run();
}

export function drawChanged(data, from, to) {
  const out = h("div", {});
  out.append(data.findings.length
    ? h("ul", { class: "findings" }, data.findings.map((f) => h("li", { text: f })))
    : empty("Nothing moved enough between these months to call out."));
  const label = (a) => a.charAt(0).toUpperCase() + a.slice(1);
  out.append(plainTable({ caption: `Measures from ${monthLabel(from)} to ${monthLabel(to)}`, rows: data.rows, columns: [
    { label: "Area", render: (r) => label(r.area) },
    { label: "Measure", render: (r) => h("span", { title: metric(r.metric).definition, text: r.label }) },
    { label: monthLabel(from), align: "right", render: (r) => fmt(r.from, r.unit) },
    { label: monthLabel(to), align: "right", render: (r) => fmt(r.to, r.unit) },
    { label: "Change", align: "right", render: (r) => changeNode(r.change, r.unit, metric(r.metric).higher_is_better) },
  ] }));
  if (data.contributors && data.contributors.length) {
    out.append(h("h3", { text: "Biggest contributors" }), plainTable({ caption: "Contributors", rows: data.contributors, columns: [
      { label: "Measure", render: (r) => metric(r.metric).label },
      { label: "Community", render: (r) => r.property },
      { label: "Contribution", align: "right", render: (r) => fmtChange(r.contribution, metric(r.metric).unit) },
      { label: "Total change", align: "right", render: (r) => fmtChange(r.total_change, metric(r.metric).unit) },
    ] }));
  }
  return out;
}

// Split total delinquency into what current residents owe and what former residents left behind.
function delinquencySplit(data) {
  const current = data.rows.find((r) => r.metric === "current_resident_delinquency_pct");
  const former = data.rows.find((r) => r.metric === "former_resident_balance");
  if (!current || current.value === null || current.value === undefined) return "";
  let text = `Current residents ${fmt(current.value, "pct")}`;
  if (former && former.value) text += `, former residents ${fmt(former.value, "usd")}`;
  return text;
}
