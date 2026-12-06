// Admin API client plus the small UI helpers shared by the admin console and the presenter screen:
// error messages, toasts, <dialog> confirmations and formatting.
import { h, icon } from "./charts.js";

const MESSAGES = {
  network: "No connection to the server. Check the network and try again.",
  not_found: "That item no longer exists. Reload the page to see the latest version.",
  invalid: "Some values are not valid. Check the form and try again.",
  invalid_title: "Give the presentation a title of up to 200 characters.",
  invalid_text: "Write the question in English or Kinyarwanda, up to 300 characters each.",
  invalid_help: "The help text can be up to 300 characters.",
  invalid_options: "Choice slides need 2 to 12 options, each with a label of up to 120 characters.",
  invalid_settings: "One of the slide settings is out of range.",
  invalid_type: "Unknown slide type.",
  invalid_languages: "Choose at least one language.",
  invalid_accent: "The accent colour must look like #1a4be0.",
  invalid_status: "The status must be open or closed.",
  type_locked: "A slide keeps the type it was created with.",
  rate_limited: "Too many requests. Wait a moment and try again.",
  cross_site: "The request was blocked. Reload the page and try again.",
  unauthorized: "Your session has ended. Log in again.",
};

export class ApiError extends Error {
  constructor(code, status) {
    let message = MESSAGES[code];
    if (!message) {
      if (status >= 500) message = "The server had a problem. Try again in a moment.";
      else if (status === 409) message = "That change is not possible for this slide.";
      else if (/\s/.test(code)) message = code;
      else message = `The request failed (${code}).`;
    }
    super(message);
    this.code = code;
    this.status = status;
  }
}

let leaving = false;
function toLogin() {
  if (leaving) return;
  leaving = true;
  const back = location.pathname + location.search + location.hash;
  location.href = `/admin/login?next=${encodeURIComponent(back)}`;
}

// Returns { data, text }; `text` lets a poller skip work when nothing changed.
export async function apiRaw(path, { method = "GET", body, signal } = {}) {
  let res;
  try {
    res = await fetch(`/admin/api${path}`, {
      method, signal, credentials: "same-origin", cache: "no-store",
      headers: body === undefined ? { Accept: "application/json" } : { Accept: "application/json", "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (err) {
    if (err && err.name === "AbortError") throw err;
    throw new ApiError("network", 0);
  }
  if (res.status === 401) { toLogin(); throw new ApiError("unauthorized", 401); }
  const text = res.status === 204 ? "" : await res.text().catch(() => "");
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!res.ok) {
    const detail = data && data.detail;
    throw new ApiError(typeof detail === "string" && detail ? detail : Array.isArray(detail) ? "invalid" : `HTTP ${res.status}`, res.status);
  }
  return { data, text };
}

export async function api(path, options) {
  return (await apiRaw(path, options)).data;
}

// ----- Toasts -----
let host = null;
export function setToastHost(el) { host = el; }

function toastRegion() {
  if (host) return host;
  let region = document.getElementById("toasts");
  if (!region) {
    region = h("div", { id: "toasts", class: "toasts", "aria-live": "polite" });
    document.body.append(region);
  }
  return region;
}

// Shows a short message; `action` ({ label, run }) adds a button such as Undo. Returns close().
export function toast(message, { error = false, action = null, ms = 0 } = {}) {
  const region = toastRegion();
  const item = h("div", { class: `toast-item${error ? " is-error" : ""}`, role: error ? "alert" : null },
    h("span", { class: "toast-text" }, message));
  let timer = 0;
  const close = () => { clearTimeout(timer); item.remove(); };
  if (action) {
    item.append(h("button", { type: "button", class: "toast-act", onclick: () => { close(); action.run(); } }, action.label));
  }
  item.append(h("button", { type: "button", class: "toast-x", "aria-label": "Dismiss", onclick: close }, icon("close")));
  region.append(item);
  while (region.children.length > 3) region.firstElementChild.remove();
  timer = setTimeout(close, ms || (error || action ? 6000 : 2500));
  return close;
}

// Runs an API call; shows its error as a toast. Resolves to the result (true for an empty reply)
// or to undefined when it failed.
export async function attempt(fn, okMessage) {
  try {
    const out = await fn();
    if (okMessage) toast(okMessage);
    return out == null ? true : out;
  } catch (err) {
    if (!(err instanceof ApiError) || err.code !== "unauthorized") toast(err.message || String(err), { error: true });
    return undefined;
  }
}

// ----- Dialogs -----
let dialogs = 0;
export function openDialog({ title, body = [], actions = [], wide = false, onClose = null, cls = "" }) {
  dialogs += 1;
  const id = `dlg-${dialogs}`;
  const box = h("div", { class: `modal-box dlg${wide ? " dlg-wide max-w-2xl" : ""} ${cls}` },
    h("h2", { class: "dlg-title", id }, title), body,
    actions.length ? h("div", { class: "dlg-actions" }, actions) : null);
  const dlg = h("dialog", { class: "modal", "aria-labelledby": id }, box);
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close("cancel"); });
  dlg.addEventListener("close", () => {
    if (onClose) onClose(dlg.returnValue);
    dlg.remove();
  });
  document.body.append(dlg);
  dlg.showModal();
  return dlg;
}

// Resolves true when the person presses the OK button, false on Cancel, Esc or a backdrop click.
export function confirmDialog({ title, body = "", ok = "OK", danger = false }) {
  return new Promise((resolve) => {
    let dlg = null;
    const cancel = h("button", { type: "button", class: "btn btn-ghost", autofocus: true, onclick: () => dlg.close("cancel") }, "Cancel");
    const okBtn = h("button", { type: "button", class: `btn ${danger ? "btn-error" : "btn-primary"}`, "data-testid": "confirm-ok",
      onclick: () => dlg.close("ok") }, ok);
    dlg = openDialog({ title, body: body ? [h("p", { class: "dlg-text" }, body)] : [], actions: [cancel, okBtn],
      onClose: (value) => resolve(value === "ok") });
  });
}

// ----- Formatting -----
export const formatCode = (code) => String(code || "").replace(/^(\d{3})(\d{3})$/, "$1 $2");

export function hostOf(url) {
  try { return new URL(url, location.href).host; } catch { return String(url || ""); }
}

// The API sends ISO timestamps; one without a zone is read as UTC.
export function parseTime(iso) {
  if (!iso) return null;
  const text = String(iso);
  const d = new Date(/[zZ]$|[+-]\d\d:?\d\d$/.test(text) ? text : `${text.replace(" ", "T")}Z`);
  return Number.isNaN(d.getTime()) ? null : d;
}

const RTF = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
export function relTime(iso) {
  const d = parseTime(iso);
  if (!d) return "";
  const s = (d.getTime() - Date.now()) / 1000;
  const abs = Math.abs(s);
  if (abs < 45) return "just now";
  if (abs < 3600) return RTF.format(Math.round(s / 60), "minute");
  if (abs < 86400) return RTF.format(Math.round(s / 3600), "hour");
  if (abs < 7 * 86400) return RTF.format(Math.round(s / 86400), "day");
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export const fullTime = (iso) => {
  const d = parseTime(iso);
  return d ? d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "";
};

export async function copyText(text, label = "Link copied") {
  try {
    await navigator.clipboard.writeText(text);
    toast(label);
  } catch {
    toast("Copying is blocked in this browser. Select the text and copy it instead.", { error: true });
  }
}
