// Peer group, recommended actions and local partners for one community, and the action list for the report.
import { h, api, fmt } from "./util.js";
import { plainTable, propertyLink } from "./components.js";
import { section } from "./portfolio.js";
import { proposeButton } from "./proposals.js";

const usd = (value) => fmt(value, "usd");

export function actionsCard(id, month) {
  const box = h("div", {});
  section(box, () => Promise.all([api("actions", { property_id: id, month }), api(`partners/${id}`, { month }), api("watchlist", { month })]), (target, [plan, shops, watch]) => {
    const drafts = h("div", { "aria-live": "polite" });
    const flagged = watch.rows.some((r) => r.property_id === id);
    target.append(plan.no_action_needed
      ? (flagged ? h("p", { class: "state empty", text: "No gap to the peer group is large enough for an action, but the flags above still need a look." })
        : h("p", { class: "ok-banner", text: "No action needed. Nothing here is far enough from the peer group." }))
      : h("ol", { class: "action-list" }, plan.rows.map((a) => h("li", {},
        h("div", { class: "flag-head" }, h("strong", { text: a.title }), h("span", { class: "pill medium", text: `${usd(a.gap_usd)} gap to peer median` })),
        h("p", { text: a.step }), h("p", { class: "muted small", text: a.arithmetic }),
        proposeButton(a.action, id, month, drafts)))),
    drafts,
    h("p", { class: "muted small", text: plan.note }));
    if (plan.rows.length && shops.rows.length) {
      target.append(h("h3", { text: "Local partners that fit" }),
        h("ul", { class: "reasons" }, shops.rows.map((s) => h("li", { text: `${s.business}: ${s.why}` }))), h("p", { class: "muted small", text: shops.note }));
    }
  });
  return box;
}

export function peersCard(id, month) {
  const box = h("div", {});
  section(box, () => api(`peers/${id}`, { month }), (target, data) => {
    const own = data.community;
    target.append(plainTable({ caption: "Five closest peers", rows: [{ ...own, own: true }, ...data.rows], columns: [
      { label: "Community", render: (r) => (r.own ? h("strong", { text: `${r.property} (this one)` }) : propertyLink(r.property_id, r.property)) },
      { label: "Class", key: "class" }, { label: "Built", key: "year_built", align: "right" }, { label: "Units", key: "units", align: "right" },
      { label: "Market rent", align: "right", render: (r) => usd(r.market_rent) },
      { label: "Why it matches", render: (r) => (r.own ? "" : `Closest on ${r.similar.join(", ")}. Differs most on ${r.differs}.`) }] }),
    h("p", { class: "muted small", text: data.note }));
  });
  return box;
}

export function topActionsTable(rows) {
  return plainTable({ caption: "Top action per community", rows, empty: "No community needs action this month.", columns: [
    { label: "Community", render: (r) => propertyLink(r.property_id, r.property) }, { label: "Top action", key: "title" },
    { label: "Gap to peer median", align: "right", render: (r) => usd(r.gap_usd) }, { label: "How it is worked out", key: "arithmetic" }] });
}
