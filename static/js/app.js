// MailForge app.js — API wrapper, state, routing, toast
const _API = {
  async req(method, url, body) {
    const opts = { method, headers: { "Content-Type": "application/json" } };
    if (body !== undefined) opts.body = JSON.stringify(body);
    const r = await fetch(url, opts);
    if (r.status === 204) return null;
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || r.statusText);
    return data;
  },
  get: (u) => _API.req("GET", u),
  post: (u, b) => _API.req("POST", u, b),
  patch: (u, b) => _API.req("PATCH", u, b),
  del: (u) => _API.req("DELETE", u),
};

const State = { subscribers: [], lists: [], campaigns: [], flows: {} };

function _toast(title, msg, type = "info") {
  const c = document.querySelector(".toast-container") || (() => {
    const d = document.createElement("div");
    d.className = "toast-container";
    document.body.appendChild(d);
    return d;
  })();
  const t = document.createElement("div");
  t.className = "toast " + type;
  const time = new Date().toLocaleTimeString();
  t.innerHTML = `<div class="toast-title">${_escapeHtml(title)}</div>` +
    (msg ? `<div class="toast-msg">${_escapeHtml(msg)}</div>` : "") +
    `<div class="toast-time">${time}</div>`;
  c.appendChild(t);
  setTimeout(() => { t.classList.add("leaving"); setTimeout(() => t.remove(), 160); }, 3000);
}

function _escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// Active nav highlighting by current path
function highlightNav() {
  const path = window.location.pathname.replace(/\/$/, "") || "/";
  document.querySelectorAll(".sidebar nav a").forEach(a => {
    const href = a.getAttribute("href");
    const active = (href === path) || (path === "" && href === "/");
    a.classList.toggle("active", active);
  });
}
window.addEventListener("DOMContentLoaded", highlightNav);

// Skeleton helper
function skeleton(el, lines = 3) {
  el.innerHTML = Array.from({ length: lines }, () => `<div class="skeleton" style="height:14px;margin:6px 0"></div>`).join("");
}

// Count-up animation
function countUp(el, target, duration = 400) {
  const start = performance.now();
  const from = 0;
  function step(now) {
    const p = Math.min((now - start) / duration, 1);
    el.textContent = Math.round(from + (target - from) * p);
    if (p < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

// CSV export helper (not used heavily)
function downloadCsv(name, rows) {
  const csv = rows.map(r => r.join(",")).join("\n");
  const blob = new Blob([csv], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
}

window.MailForge = { API: _API, State, toast: _toast, escapeHtml: _escapeHtml, skeleton, countUp };
