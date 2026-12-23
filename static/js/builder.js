// MailForge builder.js — campaign block builder, flow canvas, charts
const toast = window.MailForge.toast;
const escapeHtml = window.MailForge.escapeHtml;
const API = window.MailForge.API;

// ---------- Campaign Builder ----------
const CampaignBuilder = {
  blocks: [],
  init(canvasSel, paletteSel) {
    this.canvas = document.querySelector(canvasSel);
    this.palette = document.querySelector(paletteSel);
    if (!this.canvas) return;
    // palette drag
    document.querySelectorAll(".palette-item").forEach(item => {
      item.setAttribute("draggable", "true");
      item.addEventListener("dragstart", e => {
        e.dataTransfer.setData("text/plain", item.dataset.type);
        item.classList.add("dragging");
      });
      item.addEventListener("dragend", () => item.classList.remove("dragging"));
      item.addEventListener("click", () => this.addBlock(item.dataset.type));
    });
    this.canvas.addEventListener("dragover", e => { e.preventDefault(); this.canvas.classList.add("drag-over"); });
    this.canvas.addEventListener("dragleave", () => this.canvas.classList.remove("drag-over"));
    this.canvas.addEventListener("drop", e => {
      e.preventDefault();
      this.canvas.classList.remove("drag-over");
      const type = e.dataTransfer.getData("text/plain");
      if (type) this.addBlock(type);
    });
    this.render();
  },
  addBlock(type) {
    const block = { type, text: "", src: "", url: "" };
    if (type === "header") block.text = "Header";
    if (type === "text") block.text = "Body text";
    if (type === "button") { block.text = "Click me"; block.url = "https://example.com"; }
    if (type === "footer") block.text = "Footer";
    this.blocks.push(block);
    this.render();
  },
  removeBlock(i) { this.blocks.splice(i, 1); this.render(); },
  moveBlock(from, to) {
    if (to < 0 || to >= this.blocks.length) return;
    const [b] = this.blocks.splice(from, 1);
    this.blocks.splice(to, 0, b);
    this.render();
  },
  render() {
    if (!this.canvas) return;
    if (this.blocks.length === 0) {
      this.canvas.innerHTML = `<div class="empty">Drop blocks here <span class="mono">or click palette</span></div>`;
      return;
    }
    this.canvas.innerHTML = this.blocks.map((b, i) => `
      <div class="block" draggable="true" data-idx="${i}">
        <div class="block-type">${b.type}</div>
        <div class="block-actions">
          <button data-action="up" data-idx="${i}">↑</button>
          <button data-action="down" data-idx="${i}">↓</button>
          <button data-action="del" data-idx="${i}">✕</button>
        </div>
        ${this.fields(b, i)}
      </div>
    `).join("");
    // bind actions
    this.canvas.querySelectorAll("[data-action]").forEach(btn => {
      btn.addEventListener("click", e => {
        const idx = +btn.dataset.idx;
        const act = btn.dataset.action;
        if (act === "del") this.removeBlock(idx);
        if (act === "up") this.moveBlock(idx, idx - 1);
        if (act === "down") this.moveBlock(idx, idx + 1);
      });
    });
    // bind inputs
    this.canvas.querySelectorAll("input,textarea").forEach(inp => {
      inp.addEventListener("input", e => {
        const idx = +inp.dataset.idx;
        const field = inp.dataset.field;
        this.blocks[idx][field] = inp.value;
      });
    });
    // drag reorder
    this.canvas.querySelectorAll(".block").forEach(bl => {
      bl.addEventListener("dragstart", e => {
        e.dataTransfer.setData("text/reorder", bl.dataset.idx);
        bl.classList.add("dragging");
      });
      bl.addEventListener("dragend", () => bl.classList.remove("dragging"));
      bl.addEventListener("dragover", e => e.preventDefault());
      bl.addEventListener("drop", e => {
        e.preventDefault();
        const from = +e.dataTransfer.getData("text/reorder");
        const to = +bl.dataset.idx;
        if (!isNaN(from) && from !== to) this.moveBlock(from, to);
      });
    });
  },
  fields(b, i) {
    if (b.type === "image") {
      return `<input data-idx="${i}" data-field="src" value="${escapeHtml(b.src)}" placeholder="image url"/>`;
    }
    if (b.type === "button") {
      return `<input data-idx="${i}" data-field="text" value="${escapeHtml(b.text)}" placeholder="label"/>
              <input data-idx="${i}" data-field="url" value="${escapeHtml(b.url)}" placeholder="url"/>`;
    }
    if (b.type === "divider") return "";
    return `<textarea data-idx="${i}" data-field="text" rows="2">${escapeHtml(b.text)}</textarea>`;
  },
  getBlocks() { return this.blocks; },
  setBlocks(bs) { this.blocks = bs || []; this.render(); }
};

// ---------- Flow Canvas ----------
const FlowBuilder = {
  nodes: [],
  edges: [],
  init(canvasSel) {
    this.canvas = document.querySelector(canvasSel);
    if (!this.canvas) return;
    this.svg = this.canvas.querySelector("svg.flow-svg");
    this.render();
  },
  addNode(type, x, y) {
    const id = type[0] + (this.nodes.length + 1);
    this.nodes.push({ id, type, label: type, x: x || 40, y: y || 40 });
    this.render();
  },
  render() {
    if (!this.canvas) return;
    // remove old nodes
    this.canvas.querySelectorAll(".flow-node").forEach(n => n.remove());
    this.nodes.forEach(n => {
      const div = document.createElement("div");
      div.className = "flow-node";
      div.style.left = n.x + "px";
      div.style.top = n.y + "px";
      div.dataset.id = n.id;
      div.innerHTML = `<div class="node-type">${n.type}</div><div>${escapeHtml(n.label)}</div>`;
      this.canvas.appendChild(div);
      this.makeDraggable(div, n);
    });
    this.renderEdges();
  },
  makeDraggable(el, node) {
    let dragging = false, ox = 0, oy = 0;
    el.addEventListener("mousedown", e => {
      dragging = true; ox = e.offsetX; oy = e.offsetY; el.classList.add("selected");
    });
    window.addEventListener("mousemove", e => {
      if (!dragging) return;
      const rect = this.canvas.getBoundingClientRect();
      node.x = e.clientX - rect.left - ox;
      node.y = e.clientY - rect.top - oy;
      el.style.left = node.x + "px";
      el.style.top = node.y + "px";
      this.renderEdges();
    });
    window.addEventListener("mouseup", () => { dragging = false; el.classList.remove("selected"); });
  },
  renderEdges() {
    if (!this.svg) return;
    this.svg.innerHTML = "";
    this.edges.forEach(e => {
      const a = this.nodes.find(n => n.id === e.from);
      const b = this.nodes.find(n => n.id === e.to);
      if (!a || !b) return;
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      const x1 = a.x + 60, y1 = a.y + 20;
      const x2 = b.x, y2 = b.y + 20;
      const mx = (x1 + x2) / 2;
      path.setAttribute("d", `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`);
      this.svg.appendChild(path);
    });
  },
  getNodes() { return this.nodes; },
  getEdges() { return this.edges; },
  setNodes(n) { this.nodes = n || []; this.render(); },
  setEdges(e) { this.edges = e || []; this.render(); }
};

// ---------- Charts ----------
function renderChart(containerSel, data) {
  const el = document.querySelector(containerSel);
  if (!el) return;
  const max = Math.max(1, ...data.map(d => d.value));
  el.innerHTML = `
    <div class="chart">
      ${data.map(d => `<div class="chart-bar" style="height:${(d.value / max * 100)}%" title="${escapeHtml(d.label)}: ${d.value}"></div>`).join("")}
    </div>
    <div class="chart-labels">${data.map(d => `<span>${escapeHtml(d.label)}</span>`).join("")}</div>
  `;
}

// ---------- Page wiring ----------
document.addEventListener("DOMContentLoaded", () => {
  // Campaign builder page
  if (document.getElementById("campaign-canvas")) {
    CampaignBuilder.init("#campaign-canvas", ".palette");
    loadSubscribers();
    document.getElementById("add-block-btn")?.addEventListener("click", () => {
      const sel = document.getElementById("block-type-select");
      if (sel) CampaignBuilder.addBlock(sel.value);
    });
    document.getElementById("save-campaign-btn")?.addEventListener("click", async () => {
      const name = document.getElementById("campaign-name")?.value || "Untitled";
      const subject = document.getElementById("campaign-subject")?.value || "No subject";
      const listId = document.getElementById("campaign-list")?.value;
      try {
        const c = await API.post("/api/campaigns", { name, subject, blocks: CampaignBuilder.getBlocks(), list_id: listId ? +listId : null });
        const idEl = document.getElementById("campaign-id");
        if (idEl) idEl.value = c.id;
        toast("Saved", `Campaign #${c.id} saved`, "success");
      } catch (e) { toast("Error", e.message, "error"); }
    });
    document.getElementById("send-campaign-btn")?.addEventListener("click", async () => {
      const id = document.getElementById("campaign-id")?.value;
      if (!id) { toast("Error", "Save first", "error"); return; }
      try {
        const r = await API.post(`/api/campaigns/${id}/send`);
        toast("Queued", `${r.queued} recipients`, "success");
      } catch (e) { toast("Error", e.message, "error"); }
    });
  }

  // Flow page
  if (document.getElementById("flow-canvas")) {
    FlowBuilder.init("#flow-canvas");
    document.querySelectorAll("[data-add-node]").forEach(btn => {
      btn.addEventListener("click", () => FlowBuilder.addNode(btn.dataset.addNode, 60, 60));
    });
    document.getElementById("save-flow-btn")?.addEventListener("click", async () => {
      const name = document.getElementById("flow-name")?.value || "Untitled flow";
      try {
        const f = await API.post("/api/flows", { name, nodes: FlowBuilder.getNodes(), edges: FlowBuilder.getEdges() });
        toast("Saved", `Flow #${f.id}`, "success");
      } catch (e) { toast("Error", e.message, "error"); }
    });
  }

  // Subscribers page
  if (document.getElementById("subscribers-table")) {
    loadSubscribers();
    document.getElementById("add-subscriber-btn")?.addEventListener("click", async () => {
      const email = document.getElementById("new-email")?.value;
      const name = document.getElementById("new-name")?.value;
      try {
        await API.post("/api/subscribers", { email, name });
        toast("Added", email, "success");
        loadSubscribers();
      } catch (e) { toast("Error", e.message, "error"); }
    });
    document.getElementById("import-csv-btn")?.addEventListener("click", async () => {
      const text = document.getElementById("csv-text")?.value;
      try {
        const r = await fetch("/api/subscribers/import", { method: "POST", headers: { "Content-Type": "text/plain" }, body: text });
        const data = await r.json();
        if (!r.ok) throw new Error(data.error || r.statusText);
        toast("Imported", `${data.inserted} inserted, ${data.skipped} skipped`, "success");
        loadSubscribers();
      } catch (e) { toast("Error", e.message, "error"); }
    });
  }

  // Analytics page
  if (document.getElementById("analytics-overview")) {
    loadAnalytics();
  }

  // Dashboard
  if (document.getElementById("dashboard-overview")) {
    loadDashboard();
  }
});

async function loadSubscribers() {
  try {
    const subs = await API.get("/api/subscribers");
    const lists = await API.get("/api/lists");
    const tbody = document.querySelector("#subscribers-table tbody");
    if (tbody) {
      tbody.innerHTML = subs.map(s => `
        <tr>
          <td class="mono">${s.id}</td>
          <td>${escapeHtml(s.email)}</td>
          <td>${escapeHtml(s.name)}</td>
          <td><span class="status ${s.status}"><span class="dot"></span>${s.status}</span></td>
          <td><button class="btn ghost" data-del="${s.id}">delete</button></td>
        </tr>
      `).join("");
      tbody.querySelectorAll("[data-del]").forEach(b => {
        b.addEventListener("click", async () => {
          try { await API.del(`/api/subscribers/${b.dataset.del}`); toast("Deleted", "", "info"); loadSubscribers(); }
          catch (e) { toast("Error", e.message, "error"); }
        });
      });
    }
    const listSel = document.getElementById("new-list-name");
    // lists dropdown for campaign
    const cList = document.getElementById("campaign-list");
    if (cList) {
      cList.innerHTML = `<option value="">— none —</option>` + lists.map(l => `<option value="${l.id}">${escapeHtml(l.name)}</option>`).join("");
    }
    window.MailForge.State.subscribers = subs;
    window.MailForge.State.lists = lists;
  } catch (e) { toast("Error", e.message, "error"); }
}

async function loadAnalytics() {
  try {
    const o = await API.get("/api/analytics/overview");
    const el = document.getElementById("analytics-overview");
    if (el) {
      el.innerHTML = `
        <div class="grid grid-4">
          <div class="card metric"><div class="label">Subscribers</div><div class="value" data-v="${o.subscribers}">0</div></div>
          <div class="card metric"><div class="label">Active</div><div class="value" data-v="${o.active_subscribers}">0</div></div>
          <div class="card metric"><div class="label">Campaigns</div><div class="value" data-v="${o.campaigns}">0</div></div>
          <div class="card metric"><div class="label">Opens</div><div class="value" data-v="${o.opens}">0</div></div>
        </div>
      `;
      el.querySelectorAll("[data-v]").forEach(n => window.MailForge.countUp(n, +n.dataset.v));
    }
    // per-campaign select
    const campaigns = await API.get("/api/campaigns");
    const sel = document.getElementById("analytics-campaign-select");
    if (sel) {
      sel.innerHTML = campaigns.map(c => `<option value="${c.id}">${escapeHtml(c.name)}</option>`).join("");
      sel.addEventListener("change", () => loadCampaignAnalytics(sel.value));
      if (campaigns.length) loadCampaignAnalytics(campaigns[0].id);
    }
  } catch (e) { toast("Error", e.message, "error"); }
}

async function loadCampaignAnalytics(id) {
  try {
    const a = await API.get(`/api/analytics/campaigns/${id}`);
    const el = document.getElementById("campaign-analytics");
    if (el) {
      el.innerHTML = `
        <div class="grid grid-3">
          <div class="card metric"><div class="label">Sent</div><div class="value">${a.sent}</div></div>
          <div class="card metric"><div class="label">Opens</div><div class="value">${a.opens}</div><div class="sub">${a.open_rate.toFixed(1)}%</div></div>
          <div class="card metric"><div class="label">Clicks</div><div class="value">${a.clicks}</div><div class="sub">${a.click_rate.toFixed(1)}%</div></div>
        </div>
      `;
      renderChart("#campaign-chart", [
        { label: "sent", value: a.sent },
        { label: "open", value: a.opens },
        { label: "click", value: a.clicks },
      ]);
    }
  } catch (e) { toast("Error", e.message, "error"); }
}

async function loadDashboard() {
  try {
    const o = await API.get("/api/analytics/overview");
    const el = document.getElementById("dashboard-overview");
    if (el) {
      el.innerHTML = `
        <div class="grid grid-4">
          <div class="card metric"><div class="label">Subscribers</div><div class="value" data-v="${o.subscribers}">0</div></div>
          <div class="card metric"><div class="label">Campaigns</div><div class="value" data-v="${o.campaigns}">0</div></div>
          <div class="card metric"><div class="label">Sent</div><div class="value" data-v="${o.sent_campaigns}">0</div></div>
          <div class="card metric"><div class="label">Clicks</div><div class="value" data-v="${o.clicks}">0</div></div>
        </div>
      `;
      el.querySelectorAll("[data-v]").forEach(n => window.MailForge.countUp(n, +n.dataset.v));
    }
    const campaigns = await API.get("/api/campaigns");
    const list = document.getElementById("recent-campaigns");
    if (list) {
      list.innerHTML = campaigns.slice(0, 5).map(c => `
        <tr><td>${escapeHtml(c.name)}</td><td><span class="status ${c.status}"><span class="dot"></span>${c.status}</span></td><td class="mono">${c.created_at}</td></tr>
      `).join("");
    }
  } catch (e) { toast("Error", e.message, "error"); }
}

window.CampaignBuilder = CampaignBuilder;
window.FlowBuilder = FlowBuilder;
window.renderChart = renderChart;
