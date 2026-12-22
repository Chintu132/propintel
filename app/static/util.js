// Small helpers shared by every page: DOM building, number formatting, API calls.

export function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  append(node, children);
  return node;
}

export function append(node, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function clear(node) {
  node.replaceChildren();
  return node;
}

// ---- number formatting -------------------------------------------------

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function monthLabel(key, short = false) {
  const [year, month] = String(key).split("-");
  const name = MONTHS[Number(month) - 1] || key;
  return short ? `${name} ${year.slice(2)}` : `${name} ${year}`;
}

export function dateLabel(iso) {
  const [year, month, day] = String(iso).split("-");
  return `${MONTHS[Number(month) - 1]} ${Number(day)}, ${year}`;
}

export const whole = (value) => Math.round(value).toLocaleString("en-US");

// Round half up on the stored two-decimal values so 94.85 shows as 94.9.
const one = (v) => (Math.sign(v) * Math.round(Math.abs(v) * 10 + 1e-7) / 10).toFixed(1);

export function fmt(value, unit, { bare = false } = {}) {
  if (value === null || value === undefined || Number.isNaN(value)) return "n/a";
  switch (unit) {
    case "pct": return `${one(value)}%`;
    case "usd": return `$${whole(value)}`;
    case "days": return bare ? one(value) : `${one(value)} days`;
    default: return whole(value);
  }
}

export function isFlat(change, unit) {
  const limit = unit === "usd" || unit === "count" ? 0.5 : 0.05;
  return Math.abs(change) < limit;
}

export function fmtChange(change, unit) {
  if (change === null || change === undefined) return "";
  if (isFlat(change, unit)) return "No change";
  const sign = change > 0 ? "+" : "−";
  const size = Math.abs(change);
  if (unit === "pct") return `${sign}${one(size)} pts`;
  if (unit === "usd") return `${sign}$${whole(size)}`;
  if (unit === "days") return `${sign}${one(size)} days`;
  return `${sign}${whole(size)}`;
}

// "good", "bad" or "flat" for a change, given whether higher is better for that metric.
export function tone(change, unit, higherIsBetter) {
  if (change === null || change === undefined || isFlat(change, unit)) return "flat";
  if (higherIsBetter === null || higherIsBetter === undefined) return "flat";
  return (change > 0) === higherIsBetter ? "good" : "bad";
}

export function arrow(change, unit) {
  if (change === null || change === undefined || isFlat(change, unit)) return "–";
  return change > 0 ? "▲" : "▼";
}

export function changeNode(change, unit, higherIsBetter, suffix = "") {
  if (change === null || change === undefined) return h("span", { class: "change flat", text: "" });
  const kind = tone(change, unit, higherIsBetter);
  return h("span", { class: `change ${kind}` },
    h("span", { "aria-hidden": "true", text: arrow(change, unit) }), " ",
    fmtChange(change, unit), suffix ? ` ${suffix}` : "");
}

// ---- API ---------------------------------------------------------------

export class ApiError extends Error {}

const cache = new Map();

/** Monthly data. It never changes while the page is open, so each answer is kept. */
export async function api(path, params = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    query.set(key, Array.isArray(value) ? value.join(",") : value);
  }
  const text = query.toString();
  const url = `/api/${path}${text ? `?${text}` : ""}`;
  if (cache.has(url)) return cache.get(url);
  const promise = request(url);
  cache.set(url, promise);
  promise.catch(() => cache.delete(url));
  return promise;
}

async function request(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new ApiError("Could not reach the server. Check your connection and try again.");
  }
  let body = null;
  try { body = await response.json(); } catch { /* not json */ }
  if (!response.ok) {
    const detail = body && typeof body.detail === "string" ? body.detail : null;
    throw new ApiError(detail || (response.status === 503
      ? "The data service is not ready. Try again in a moment."
      : `The request failed (${response.status}).`));
  }
  return body;
}

/** Data that changes while the page is open, such as proposals and AI spending. Always asks the server. */
export function fresh(path) {
  return request(`/api/${path}`, { cache: "no-store" });
}

export async function post(path, payload) {
  return request(`/api/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// ---- shared UI pieces -------------------------------------------------

export function loading(text = "Loading") {
  return h("div", { class: "state loading", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), text, "…");
}

export function errorBox(error, retry) {
  return h("div", { class: "state error", role: "alert" },
    h("strong", { text: "Something went wrong. " }), error.message || String(error), " ",
    retry ? h("button", { class: "btn small", type: "button", onclick: retry, text: "Try again" }) : null);
}

export function empty(text) {
  return h("div", { class: "state empty", text });
}

let idCounter = 0;
export const uid = (prefix = "id") => `${prefix}-${++idCounter}`;

export function field(label, control) {
  const id = uid("f");
  control.id = id;
  return h("div", { class: "field" }, h("label", { for: id, text: label }), control);
}

export function select(options, value, onchange, extra = {}) {
  const node = h("select", extra, options.map((option) =>
    h("option", { value: option.value, selected: option.value === value }, option.label)));
  node.value = value;
  if (onchange) node.addEventListener("change", () => onchange(node.value));
  return node;
}

export function download(filename, text, type = "text/markdown") {
  const url = URL.createObjectURL(new Blob([text], { type: `${type};charset=utf-8` }));
  const link = h("a", { href: url, download: filename });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
