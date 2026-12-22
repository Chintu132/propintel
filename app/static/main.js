// Router and page shell.
import { h, clear, loading, errorBox } from "./util.js";
import { loadCatalog, state } from "./data.js";
import { disposeCharts } from "./charts.js";
import * as portfolio from "./portfolio.js";
import * as property from "./property.js";
import * as ask from "./ask.js";
import * as report from "./report.js";
import * as triage from "./triage.js";
import * as health from "./health.js";

const ROUTES = { portfolio, property, triage, ask, report, health };
const TITLES = { portfolio: "Portfolio", property: "Community", triage: "Triage", ask: "Ask", report: "Report", health: "AI Health" };
const main = document.getElementById("main");
let renderCount = 0;

async function show() {
  const [, name = "portfolio", ...params] = location.hash.split("/");
  const key = ROUTES[name] ? name : "portfolio";
  const ticket = ++renderCount;
  disposeCharts(main);
  main.replaceChildren(loading("Loading the portfolio"));
  document.querySelectorAll(".tabs a").forEach((link) => {
    const current = link.dataset.route === key;
    link.classList.toggle("active", current);
    if (current) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  });
  try {
    await loadCatalog();
  } catch (error) {
    main.replaceChildren(errorBox(error, show));
    return;
  }
  if (ticket !== renderCount) return;
  if (key === "property" && params[0]) document.querySelector('.tabs a[data-route="property"]').href = `#/property/${params[0]}`;
  const page = h("div", { class: `page page-${key}` });
  main.replaceChildren(page);
  ROUTES[key].render(page, params.map(decodeURIComponent));
  document.title = `PropIntel · ${TITLES[key]}`;
  window.scrollTo(0, 0);
}

window.addEventListener("hashchange", show);
window.addEventListener("monthchange", show);
show();
