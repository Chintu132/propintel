// Reusable page pieces: KPI tiles, tables, flag cards.
import { h, fmt, changeNode, whole } from "./util.js";
import { metric, SEVERITY_LABEL } from "./data.js";
import { sparkline } from "./charts.js";

export function kpiTile({ id, value, change, compareLabel, spark, sub }) {
  const def = metric(id);
  return h("article", { class: "kpi", title: def.definition || null },
    h("h3", { class: "kpi-label", text: def.label }),
    h("p", { class: "kpi-value", text: fmt(value, def.unit) }),
    value === null || value === undefined ? null : h("p", { class: "kpi-change" }, change === undefined || change === null
      ? h("span", { class: "muted", text: "No prior month" })
      : [changeNode(change, def.unit, def.higher_is_better), compareLabel ? h("span", { class: "muted", text: ` ${compareLabel}` }) : null]),
    sub ? h("p", { class: "kpi-sub muted", text: sub }) : null,
    spark ? sparkline(spark) : null);
}

export function severityPill(level) {
  return h("span", { class: `pill ${level}`, text: SEVERITY_LABEL[level] || level });
}

/**
 * A sortable table. columns: [{key, label, align, value(row), render(row), sortable, title}]
 * Clicking a header sorts; rows can be clickable.
 */
export function sortableTable({ columns, rows, sortKey, sortDir = "desc", onRow, caption, rowLabel }) {
  const state = { key: sortKey, dir: sortDir };
  const wrap = h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": caption || "Table" });
  const draw = () => {
    const column = columns.find((c) => c.key === state.key);
    const sorted = [...rows];
    if (column) {
      const read = column.value || ((row) => row[column.key]);
      sorted.sort((a, b) => {
        const x = read(a), y = read(b);
        if (x === y) return 0;
        if (x === null || x === undefined) return 1;
        if (y === null || y === undefined) return -1;
        const order = typeof x === "string" ? x.localeCompare(y) : x - y;
        return state.dir === "asc" ? order : -order;
      });
    }
    const head = h("tr", {}, columns.map((c) => {
      const active = c.key === state.key;
      const th = h("th", { scope: "col", class: c.align === "right" ? "num" : "", "aria-sort": active ? (state.dir === "asc" ? "ascending" : "descending") : (c.sortable === false ? null : "none") });
      if (c.sortable === false) th.append(c.label);
      else {
        th.append(h("button", {
          type: "button", class: "sort", title: c.title || null,
          onclick: () => { state.dir = active && state.dir === "desc" ? "asc" : (active ? "desc" : (c.firstDir || "desc")); state.key = c.key; draw(); },
        }, c.label, h("span", { class: "sort-mark", "aria-hidden": "true", text: active ? (state.dir === "asc" ? " ▲" : " ▼") : "" })));
      }
      return th;
    }));
    const body = sorted.map((row, index) => {
      const tr = h("tr", { class: onRow ? "clickable" : "" }, columns.map((c, i) => {
        const content = c.render ? c.render(row, index) : (row[c.key] ?? "");
        const cell = c.rowHeader ? h("th", { scope: "row", class: c.align === "right" ? "num" : "" }) : h("td", { class: c.align === "right" ? "num" : "" });
        cell.append(content);
        return cell;
      }));
      if (onRow) {
        tr.addEventListener("click", () => onRow(row));
      }
      return tr;
    });
    const table = h("table", {}, caption ? h("caption", { class: "sr-only", text: caption }) : null, h("thead", {}, head), h("tbody", {}, body));
    wrap.replaceChildren(table);
  };
  draw();
  return wrap;
}

export function plainTable({ columns, rows, caption, empty }) {
  if (!rows.length) return h("p", { class: "state empty", text: empty || "Nothing to show." });
  return h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": caption || "Table" },
    h("table", {}, caption ? h("caption", { class: "sr-only", text: caption }) : null,
      h("thead", {}, h("tr", {}, columns.map((c) => h("th", { scope: "col", class: c.align === "right" ? "num" : "", text: c.label })))),
      h("tbody", {}, rows.map((row, index) => h("tr", {}, columns.map((c) => h("td", { class: c.align === "right" ? "num" : "" }, c.render ? c.render(row, index) : (row[c.key] ?? ""))))))));
}

export function propertyLink(id, name) {
  return h("a", { href: `#/property/${id}`, class: "plink", text: name });
}

// A card listing a property's flags in plain English.
export function flagCard(group, { link = true } = {}) {
  return h("li", { class: `flag-card ${group.top}` },
    h("div", { class: "flag-head" },
      link ? propertyLink(group.id, group.name) : h("strong", { text: group.name }),
      h("span", { class: "muted", text: group.region }), severityPill(group.top)),
    h("ul", { class: "reasons" }, group.flags.map((flag) => h("li", {}, flag.message, flag.next_step ? h("span", { class: "next-step muted" }, ` Next step: ${flag.next_step}`) : null))));
}

export function card(title, body, { actions, id, sub } = {}) {
  return h("section", { class: "card", id: id || null, "aria-labelledby": id ? `${id}-title` : null },
    h("div", { class: "card-head" },
      h("div", {}, h("h2", { id: id ? `${id}-title` : null, text: title }), sub ? h("p", { class: "muted small", text: sub }) : null),
      actions ? h("div", { class: "card-actions" }, actions) : null),
    body);
}

export { whole };
