// AI Health tab: how fast, how costly and how reliable the AI analyst has been. No question text is shown.
import { h, fresh, whole } from "./util.js";
import { card, plainTable } from "./components.js";
import { section } from "./portfolio.js";

const seconds = (ms) => (ms < 1000 ? `${whole(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);
const money = (value) => (value === null ? "Not set" : `$${value.toFixed(value < 0.1 && value > 0 ? 4 : 2)}`);
const tile = (label, value, sub) => h("article", { class: "kpi" }, h("h3", { class: "kpi-label", text: label }),
  h("p", { class: "kpi-value", text: whole(value) }), h("p", { class: "kpi-sub muted", text: sub }));

export function render(root) {
  const box = h("div", {});
  root.append(h("div", { class: "page-head" }, h("div", {}, h("h1", { text: "AI Health" }),
    h("p", { class: "muted", text: "Speed, cost and reliability of the AI analyst. Only counts and timings are kept here, never what a visitor asked." }))), box);
  section(box, () => fresh("ai-health"), (target, data) => {
    target.append(
      h("div", { class: "kpi-grid" },
        tile("Questions", data.questions, `last ${data.days} days`),
        tile("Failed number checks", data.grounding_failures, "answers sent back to the model or dropped"),
        tile("Tables only", data.tables_only, "text dropped, exact data shown"),
        tile("Tool errors", data.tool_errors, "bad arguments or no data")),
      card("Latency", plainTable({ caption: "Latency by call", rows: data.calls, empty: "No live AI calls in this period.", columns: [
        { label: "Call", render: (r) => `${r.kind === "model" ? "Model" : "Tool"}: ${r.name}` }, { label: "Calls", key: "calls", align: "right" },
        { label: "p50", align: "right", render: (r) => seconds(r.p50_ms) }, { label: "p95", align: "right", render: (r) => seconds(r.p95_ms) },
        { label: "Errors", key: "errors", align: "right" }] }), { id: "latency-card", sub: "Half of calls were faster than p50, and 95% were faster than p95." }),
      card("Cost against the caps", plainTable({ caption: "Cost", rows: data.spend, columns: [{ label: "Period", key: "period" },
        { label: "Spent", align: "right", render: (r) => money(r.spent_usd) }, { label: "Cap", align: "right", render: (r) => money(r.cap_usd) }] }),
      { id: "cost-card", sub: "Every model call is reserved against both caps before it is made." }),
      card("Latest evaluation", plainTable({ caption: "Evaluation", rows: data.evaluation.checks, columns: [
        { label: "Check", key: "check" }, { label: "Result", key: "result" }, { label: "Command", render: (r) => h("code", { text: r.command }) }] }),
      { id: "eval-card", sub: "Read from the reports saved in the repository." }));
  });
}
