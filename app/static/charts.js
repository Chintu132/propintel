// Chart.js wrappers with a calm, consistent look. Falls back to a note if the library did not load.
import { h, fmt, monthLabel } from "./util.js";

export const COLORS = { primary: "#0f5c55", reference: "#7b8794", blue: "#2b5fa8", amber: "#b7791f", rose: "#a8436a", violet: "#6b4fa0" };
export const SERIES = [COLORS.primary, COLORS.blue, COLORS.amber, COLORS.rose, COLORS.violet, "#4d7c0f"];

export function disposeCharts(root) {
  if (!window.Chart) return;
  root.querySelectorAll("canvas").forEach((canvas) => window.Chart.getChart(canvas)?.destroy());
}

function shortValue(value, unit) {
  if (unit === "usd") return `$${Math.round(value).toLocaleString("en-US")}`;
  if (unit === "pct") return `${value.toFixed(1)}%`;
  return String(Math.round(value * 10) / 10);
}

/**
 * Draws a line or bar chart into a container.
 * spec: {type, labels, datasets:[{label, data, color, dashed}], unit, title, height}
 */
export function drawChart(container, spec) {
  container.replaceChildren();
  container.classList.add("chart-box");
  container.style.height = `${spec.height || 260}px`;
  if (!window.Chart) {
    container.append(h("p", { class: "state empty", text: "The chart library could not be loaded. The numbers are available in the tables." }));
    return null;
  }
  const canvas = h("canvas", { role: "img", "aria-label": spec.title || "Chart" });
  container.append(canvas);
  const multiple = spec.datasets.length > 1;
  const bar = spec.type === "bar";
  const horizontal = spec.indexAxis === "y";
  return new window.Chart(canvas, {
    type: bar ? "bar" : "line",
    data: {
      labels: spec.labels,
      datasets: spec.datasets.map((set, index) => {
        const color = set.color || SERIES[index % SERIES.length];
        return bar
          ? { label: set.label, data: set.data, backgroundColor: set.colors || color, borderRadius: 3, maxBarThickness: 36 }
          : { label: set.label, data: set.data, borderColor: color, backgroundColor: color, borderWidth: set.dashed ? 1.5 : 2.25,
              borderDash: set.dashed ? [5, 4] : [], pointRadius: spec.labels.length > 20 ? 0 : 2.5, pointHoverRadius: 4, tension: 0.25, spanGaps: true };
      }),
    },
    options: {
      indexAxis: spec.indexAxis || "x",
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: bar ? "nearest" : "index", intersect: false },
      plugins: {
        legend: { display: multiple, position: "bottom", labels: { boxWidth: 12, boxHeight: 3, usePointStyle: false, font: { size: 12 } } },
        tooltip: { callbacks: { label: (item) => `${item.dataset.label}: ${fmt(horizontal ? item.parsed.x : item.parsed.y, spec.unit)}` } },
      },
      scales: horizontal
        ? { x: { beginAtZero: true, grid: { color: "#e6e9e7" }, ticks: { callback: (v) => shortValue(v, spec.unit), font: { size: 11 }, color: "#52606d" } },
            y: { grid: { display: false }, ticks: { autoSkip: false, font: { size: 11 }, color: "#52606d" } } }
        : { x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 8, font: { size: 11 }, color: "#52606d" } },
            y: { beginAtZero: bar || spec.zero === true, grid: { color: "#e6e9e7" }, ticks: { callback: (v) => shortValue(v, spec.unit), font: { size: 11 }, color: "#52606d" } } },
    },
  });
}

export const monthLabels = (months) => months.map((m) => monthLabel(m, true));

// A tiny inline sparkline as SVG.
export function sparkline(values, color = COLORS.primary) {
  const points = values.filter((v) => v !== null && v !== undefined);
  if (points.length < 2) return null;
  const width = 96, height = 28, pad = 3;
  const min = Math.min(...points), max = Math.max(...points);
  const span = max - min || 1;
  const coords = points.map((v, i) => [pad + (i * (width - pad * 2)) / (points.length - 1), height - pad - ((v - min) / span) * (height - pad * 2)]);
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("class", "spark");
  svg.setAttribute("aria-hidden", "true");
  const line = document.createElementNS(ns, "polyline");
  line.setAttribute("points", coords.map((c) => c.join(",")).join(" "));
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", color);
  line.setAttribute("stroke-width", "1.75");
  line.setAttribute("stroke-linejoin", "round");
  const dot = document.createElementNS(ns, "circle");
  const last = coords[coords.length - 1];
  dot.setAttribute("cx", last[0]);
  dot.setAttribute("cy", last[1]);
  dot.setAttribute("r", "2.5");
  dot.setAttribute("fill", color);
  svg.append(line, dot);
  return svg;
}
