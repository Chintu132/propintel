// Triage tab: how resident tickets were sorted, the two queues a person works through, and a box to try one.
import { h, api, post, field, whole, monthLabel, dateLabel, loading, errorBox, empty } from "./util.js";
import { state } from "./data.js";
import { card, plainTable, propertyLink } from "./components.js";
import { monthPicker } from "./portfolio.js";

const NAMES = { co_alarm: "Carbon monoxide", lockout_vulnerable: "Lockout, someone at risk", hvac_noise_or_smell: "Noise or smell" };
const QUEUES = { urgent: "Urgent, a person now", review: "Review, a person decides", sorted: "Sorted automatically" };

export function render(root) {
  const month = state.month;
  const names = api("triage/taxonomy").then((t) => Object.fromEntries(t.categories.flatMap((c) =>
    [[c.id, c.label], ...c.topics.map((topic) => [topic.id, readable(topic.id)])])));
  const box = () => h("div", {}, loading());
  const [totals, categories, places, urgent, review] = [box(), box(), box(), box(), box()];
  root.append(
    h("div", { class: "page-head" },
      h("div", {}, h("h1", { text: "Resident ticket triage" }),
        h("p", { class: "muted", text: `Tickets opened in ${monthLabel(month)}. Fixed safety rules run first, then a small trained model. Anything it is unsure about goes to a person.` })),
      monthPicker()),
    totals,
    tryCard(names),
    card("Urgent queue", urgent, { id: "urgent-card", sub: "Possible emergencies. A model can add a ticket here but can never take one out." }),
    card("Review queue", review, { id: "review-card", sub: "The message was vague, or the model was not sure enough. The demo inbox uses the wording the model was trained on, so this queue is shorter than a real one would be." }),
    h("div", { class: "grid two" },
      card("By category", categories, { id: "category-card" }),
      card("By community", places, { id: "community-card" })));

  fill([totals, categories, places], api("triage/summary", { month }), (data) => {
    const count = (label, value, sub) => h("article", { class: "kpi" }, h("h3", { class: "kpi-label", text: label }),
      h("p", { class: "kpi-value", text: whole(value) }), sub ? h("p", { class: "kpi-sub muted", text: sub }) : null);
    const share = (n) => (data.total.tickets ? `${Math.round((100 * n) / data.total.tickets)}% of tickets` : null);
    const top = Math.max(1, ...data.rows.map((r) => r.tickets));
    const columns = (first) => [first, { key: "tickets", label: "Tickets", align: "right" }, { key: "urgent", label: "Urgent", align: "right" },
      { key: "review", label: "Review", align: "right" }];
    return [
      h("div", { class: "kpi-grid" }, count("Tickets", data.total.tickets), count("Urgent", data.total.urgent, share(data.total.urgent)),
        count("For review", data.total.review, share(data.total.review)),
        count("Sorted automatically", data.total.tickets - data.total.urgent - data.total.review)),
      plainTable({ caption: "Tickets by category", rows: data.rows, columns: columns({ label: "Category", render: (r) =>
        h("div", {}, r.label, h("div", { class: "bar", "aria-hidden": "true", style: `width:${(100 * r.tickets) / top}%` })) }) }),
      plainTable({ caption: "Tickets by community", rows: data.by_property, columns: columns({ label: "Community", render: (r) => propertyLink(r.property_id, r.property) }) }),
    ];
  });
  for (const [queue, target] of [["urgent", urgent], ["review", review]]) {
    fill([target], Promise.all([api("triage/queue", { queue, month }), names]), ([data, label]) => [queueList(data, label)]);
  }
}

const why = (d) => (d.decided_by === "model" ? `Trained model: ${d.reason}` : d.reason);
const readable = (id) => { if (NAMES[id]) return NAMES[id]; const text = id.replaceAll("_", " "); return text[0].toUpperCase() + text.slice(1); };

function fill(targets, promise, draw) {
  promise.then((data) => draw(data).forEach((node, i) => targets[i].replaceChildren(node)))
    .catch((error) => targets.forEach((target) => target.replaceChildren(errorBox(error))));
}

function queueList(data, label) {
  if (!data.rows.length) return empty("Nothing in this queue for the month.");
  return h("div", {},
    h("ul", { class: "flag-list", tabindex: "0", "aria-label": `${data.args.queue} tickets` }, data.rows.map((t) =>
      h("li", { class: `flag-card ${data.args.queue === "urgent" ? "high" : "medium"}` },
        h("div", { class: "flag-head" }, propertyLink(t.property_id, t.property), h("span", { class: "muted small", text: `${dateLabel(t.opened_on)} · ${t.ticket_id}` }),
          h("span", { class: "pill low", text: `${label[t.category]}: ${label[t.topic]}` })),
        h("p", { class: "ticket-text", text: t.text }),
        h("p", { class: "muted small", text: why(t) })))),
    data.total > data.rows.length ? h("p", { class: "muted small", text: `Showing the newest ${data.rows.length} of ${data.total}.` }) : null);
}

function tryCard(names) {
  const input = h("textarea", { rows: "3", maxlength: "2000", placeholder: "For example: water is coming through my bathroom ceiling" });
  const result = h("div", { role: "status", "aria-live": "polite" });
  const button = h("button", { type: "submit", class: "btn primary", text: "Sort this ticket" });
  const form = h("form", { class: "try-form", onsubmit: async (event) => {
    event.preventDefault();
    if (!input.value.trim()) { result.replaceChildren(h("p", { class: "hint", text: "Type a message first." })); input.focus(); return; }
    button.disabled = true;
    try {
      const [d, label] = await Promise.all([post("triage/try", { text: input.value }), names]);
      result.replaceChildren(h("div", { class: `flag-card ${d.urgent ? "high" : "medium"}` },
        h("div", { class: "flag-head" }, h("strong", { text: `${label[d.category]}: ${label[d.topic]}` }),
          h("span", { class: `pill ${d.urgent ? "high" : d.queue === "review" ? "medium" : "low"}`, text: QUEUES[d.queue] })),
        h("p", { class: "muted small", text: why(d) })));
    } catch (error) { result.replaceChildren(errorBox(error)); }
    button.disabled = false;
  } }, field("Ticket text", input), button);
  return card("Try a ticket", h("div", {}, form, result), { id: "try-card", sub: "Uses the rules and the trained model only. Nothing is stored and no paid AI is called." });
}
