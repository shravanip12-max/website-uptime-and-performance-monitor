/* PulseWatch Mission Control Frontend */

const state = {
  monitors: [],
  incidents: [],
  channels: [],
  alertLogs: [],
  summary: null,
  statusFilter: "all",
  incidentFilter: "all",
  searchQuery: "",
  activeDetailId: null,
  ws: null,
};

// ---------- Helpers ----------

function esc(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtTime(iso) {
  if (!iso) return "--";
  const d = new Date(iso);
  return d.toLocaleString();
}

function fmtRel(iso) {
  if (!iso) return "Never";
  const diff = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

function fmtDuration(sec) {
  if (sec === null || sec === undefined) return "Ongoing";
  const s = Math.round(sec);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

function showToast(msg, type = "info") {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let errText = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      errText = data.detail || errText;
    } catch (_) {}
    throw new Error(errText);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return res.json();
  return res.text();
}

// ---------- Data Loading ----------

async function refreshAll() {
  const [summary, monitors, incidents] = await Promise.all([
    api("/api/summary"),
    api("/api/monitors"),
    api("/api/incidents?limit=100"),
  ]);
  state.summary = summary;
  state.monitors = monitors;
  state.incidents = incidents;
  renderSummary();
  renderMonitors();
  renderIncidents();
  if (state.activeDetailId) {
    loadMonitorDetail(state.activeDetailId);
  }
}

async function loadAlerts() {
  const [channels, logs] = await Promise.all([
    api("/api/alerts/channels"),
    api("/api/alerts/logs?limit=50"),
  ]);
  state.channels = channels;
  state.alertLogs = logs;
  renderAlerts();
}

async function loadSettings() {
  const s = await api("/api/settings");
  document.getElementById("setRetention").value = s.retention_days;
  document.getElementById("setSslWarn").value = s.ssl_warning_days;
}

// ---------- Renderers ----------

function renderSummary() {
  const s = state.summary;
  if (!s) return;
  document.getElementById("kpiTotal").textContent = s.total_monitors;
  document.getElementById("kpiBreakdown").textContent =
    `${s.up_count} up · ${s.degraded_count} degraded · ${s.down_count} down · ${s.paused_count} paused`;
  document.getElementById("kpiUptime").textContent =
    s.avg_uptime_24h !== null ? `${s.avg_uptime_24h.toFixed(2)}%` : "--";
  document.getElementById("kpiLatency").textContent =
    s.avg_response_ms !== null ? `${Math.round(s.avg_response_ms)} ms` : "--";
  document.getElementById("kpiIncidents").textContent = s.active_incidents;
  document.getElementById("kpiSslWarn").textContent = `${s.expiring_ssl_count} expiring SSL certs`;

  const badge = document.getElementById("incidentBadge");
  if (s.active_incidents > 0) {
    badge.style.display = "inline-block";
    badge.textContent = s.active_incidents;
  } else {
    badge.style.display = "none";
  }
}

function renderMonitors() {
  const container = document.getElementById("monitorsContainer");
  const q = state.searchQuery.trim().toLowerCase();

  const filtered = state.monitors.filter((m) => {
    const effectiveStatus = m.is_paused ? "paused" : m.current_status;
    if (state.statusFilter !== "all" && effectiveStatus !== state.statusFilter) return false;
    if (!q) return true;
    return (
      m.name.toLowerCase().includes(q) ||
      m.url.toLowerCase().includes(q) ||
      (m.tags || []).some((t) => t.toLowerCase().includes(q))
    );
  });

  if (state.monitors.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <h3>No websites monitored yet</h3>
        <p>Add your first URL or load sample monitors to see live uptime, latency breakdowns, and SSL tracking.</p>
        <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
          <button class="btn btn-primary" onclick="openMonitorModal()">+ Add Monitor</button>
          <button class="btn" onclick="seedDemoMonitors()">⚡ Load Sample Monitors</button>
        </div>
      </div>`;
    return;
  }

  if (filtered.length === 0) {
    container.innerHTML = `<div class="empty-state"><h3>No matching monitors</h3><p>Try adjusting your search query or status filter.</p></div>`;
    return;
  }

  container.innerHTML = filtered
    .map((m) => {
      const effectiveStatus = m.is_paused ? "paused" : m.current_status;
      const bars = buildHistoryBars(m.recent_bars || []);
      const sslBadge = renderSslBadge(m.ssl_days_remaining);
      const tagsHtml = (m.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("");

      return `
      <div class="monitor-row">
        <div class="monitor-identity">
          <span class="status-dot ${esc(effectiveStatus)}"></span>
          <div style="min-width:0;">
            <div class="monitor-name" onclick="openDetailModal(${m.id})">${esc(m.name)}</div>
            <div class="monitor-url" title="${esc(m.url)}">${esc(m.method)} · ${esc(m.url)}</div>
            <div class="tag-list">
              <span class="pill ${esc(effectiveStatus)}">${esc(effectiveStatus)}</span>
              ${sslBadge}
              ${tagsHtml}
            </div>
          </div>
        </div>

        <div>
          <div class="bars-strip">${bars}</div>
          <div class="metric-lbl" style="margin-top:4px;">
            Last checked ${fmtRel(m.last_checked_at)} · every ${m.interval_seconds}s
          </div>
        </div>

        <div class="metric-cell">
          <span class="metric-val">${m.last_response_time_ms !== null ? Math.round(m.last_response_time_ms) + " ms" : "--"}</span>
          <span class="metric-lbl">Avg: ${m.avg_response_24h !== null ? Math.round(m.avg_response_24h) + " ms" : "--"}</span>
        </div>

        <div class="metric-cell">
          <span class="metric-val">${m.uptime_24h !== null ? m.uptime_24h.toFixed(2) + "%" : "--"}</span>
          <span class="metric-lbl">24h uptime</span>
        </div>

        <div class="metric-cell">
          <span class="metric-val">${m.last_status_code || "--"}</span>
          <span class="metric-lbl">HTTP status</span>
        </div>

        <div class="row-actions">
          <button class="btn btn-sm" onclick="openDetailModal(${m.id})">Inspect</button>
          <button class="btn btn-sm" onclick="checkMonitorNow(${m.id})">Check</button>
          <button class="btn btn-sm" onclick="togglePause(${m.id})">${m.is_paused ? "Resume" : "Pause"}</button>
          <button class="btn btn-sm" onclick="editMonitor(${m.id})">Edit</button>
          <button class="btn btn-sm btn-danger" onclick="deleteMonitor(${m.id}, '${esc(m.name)}')">Del</button>
        </div>
      </div>`;
    })
    .join("");
}

function buildHistoryBars(bars) {
  const totalSlots = 30;
  const padded = new Array(Math.max(0, totalSlots - bars.length)).fill(null).concat(bars.slice(-totalSlots));
  return padded
    .map((b) => {
      if (!b) return `<div class="bar-slot" title="No data"></div>`;
      const tip = `${b.status.toUpperCase()} · ${Math.round(b.response_time_ms)}ms · HTTP ${b.status_code || "--"} · ${fmtTime(b.checked_at)}`;
      return `<div class="bar-slot ${esc(b.status)}" title="${esc(tip)}"></div>`;
    })
    .join("");
}

function renderSslBadge(days) {
  if (days === null || days === undefined) return "";
  if (days <= 7) return `<span class="pill down">SSL ${days}d</span>`;
  if (days <= 14) return `<span class="pill degraded">SSL ${days}d</span>`;
  return `<span class="tag">SSL ${days}d</span>`;
}

function renderIncidents() {
  const tbody = document.getElementById("incidentsBody");
  const rows = state.incidents.filter((i) => state.incidentFilter === "all" || i.status === state.incidentFilter);
  if (rows.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:26px;">No incidents recorded.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map(
      (i) => `
      <tr>
        <td><span class="pill ${esc(i.status)}">${esc(i.status)}</span></td>
        <td>
          <strong>${esc(i.monitor_name || "#" + i.monitor_id)}</strong><br/>
          <span class="monitor-url">${esc(i.monitor_url || "")}</span>
        </td>
        <td>${esc(i.cause || "--")}</td>
        <td>${fmtTime(i.started_at)}</td>
        <td>${i.resolved_at ? fmtTime(i.resolved_at) : "--"}</td>
        <td class="mono">${fmtDuration(i.duration_seconds)}</td>
        <td>
          ${
            i.acknowledged
              ? `<span class="tag">Acknowledged</span>`
              : `<button class="btn btn-sm" onclick="acknowledgeIncident(${i.id})">Acknowledge</button>`
          }
        </td>
      </tr>`
    )
    .join("");
}

function renderAlerts() {
  const list = document.getElementById("channelsList");
  if (state.channels.length === 0) {
    list.innerHTML = `<div style="color:var(--text-muted);">No alert channels configured.</div>`;
  } else {
    list.innerHTML = state.channels
      .map(
        (c) => `
      <div style="border:1px solid var(--border);border-radius:var(--radius-sm);padding:12px;background:var(--bg-elev);display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
        <div>
          <strong>${esc(c.name)}</strong>
          <span class="tag">${esc(c.channel_type)}</span>
          <span class="pill ${c.enabled ? "up" : "paused"}">${c.enabled ? "enabled" : "disabled"}</span>
          <div class="monitor-url" style="margin-top:4px;">${esc(c.target)}</div>
        </div>
        <div style="display:flex;gap:6px;">
          <button class="btn btn-sm" onclick="testChannel(${c.id})">Send Test</button>
          <button class="btn btn-sm" onclick="toggleChannel(${c.id}, ${!c.enabled})">${c.enabled ? "Disable" : "Enable"}</button>
          <button class="btn btn-sm btn-danger" onclick="deleteChannel(${c.id})">Delete</button>
        </div>
      </div>`
      )
      .join("");
  }

  const logsBody = document.getElementById("alertLogsBody");
  if (state.alertLogs.length === 0) {
    logsBody.innerHTML = `<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:20px;">No alerts sent yet.</td></tr>`;
  } else {
    logsBody.innerHTML = state.alertLogs
      .map(
        (l) => `
      <tr>
        <td>${fmtRel(l.sent_at)}</td>
        <td><span class="tag">${esc(l.event_type)}</span></td>
        <td>${esc(l.channel_name || "--")}</td>
        <td style="max-width:260px;">${esc(l.message)}</td>
        <td><span class="pill ${l.success ? "up" : "down"}">${l.success ? "sent" : "failed"}</span></td>
      </tr>`
      )
      .join("");
  }
}

// ---------- Monitor Detail Modal & SVG Latency Chart ----------

async function openDetailModal(id) {
  state.activeDetailId = id;
  document.getElementById("detailModalBackdrop").classList.add("open");
  await loadMonitorDetail(id);
}

async function loadMonitorDetail(id) {
  const [monitor, analytics, checks] = await Promise.all([
    api(`/api/monitors/${id}`),
    api(`/api/monitors/${id}/analytics`),
    api(`/api/monitors/${id}/checks?limit=60`),
  ]);

  document.getElementById("detailTitle").textContent = monitor.name;
  document.getElementById("detailSubtitle").textContent = `${monitor.method} ${monitor.url}`;
  document.getElementById("detailCsvBtn").href = `/api/monitors/${id}/export.csv`;
  document.getElementById("detailCheckBtn").onclick = () => checkMonitorNow(id);

  const l = analytics.latency || {};
  const u = analytics.uptime || {};
  const p = analytics.phase_averages_ms || {};
  const ssl = analytics.ssl;

  const phaseTotal = (p.dns || 0) + (p.connect || 0) + (p.tls || 0) + (p.ttfb || 0) + (p.transfer || 0);
  const pct = (v) => (phaseTotal > 0 && v ? ((v / phaseTotal) * 100).toFixed(1) : 0);

  const svgChart = buildLatencyChartSvg(checks.slice().reverse());

  document.getElementById("detailBody").innerHTML = `
    <div class="stats-grid">
      <div class="stat-box"><div class="lbl">Uptime 24h</div><div class="val">${u["24h"] !== null ? u["24h"] + "%" : "--"}</div></div>
      <div class="stat-box"><div class="lbl">Uptime 7d</div><div class="val">${u["7d"] !== null ? u["7d"] + "%" : "--"}</div></div>
      <div class="stat-box"><div class="lbl">Uptime 30d</div><div class="val">${u["30d"] !== null ? u["30d"] + "%" : "--"}</div></div>
      <div class="stat-box"><div class="lbl">P50 Latency</div><div class="val">${l.p50_ms !== null ? l.p50_ms + " ms" : "--"}</div></div>
      <div class="stat-box"><div class="lbl">P95 Latency</div><div class="val">${l.p95_ms !== null ? l.p95_ms + " ms" : "--"}</div></div>
      <div class="stat-box"><div class="lbl">P99 Latency</div><div class="val">${l.p99_ms !== null ? l.p99_ms + " ms" : "--"}</div></div>
    </div>

    <div class="chart-box">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <strong>Response Time Trend (last ${checks.length} checks)</strong>
        <span class="metric-lbl">Min ${l.min_ms ?? "--"} ms · Avg ${l.avg_ms ?? "--"} ms · Max ${l.max_ms ?? "--"} ms</span>
      </div>
      ${svgChart}
    </div>

    <div class="chart-box">
      <strong>Average Request Phase Breakdown</strong>
      <div class="phase-bar">
        <div class="phase-seg seg-dns" style="width:${pct(p.dns)}%" title="DNS ${p.dns ?? 0} ms"></div>
        <div class="phase-seg seg-tcp" style="width:${pct(p.connect)}%" title="TCP ${p.connect ?? 0} ms"></div>
        <div class="phase-seg seg-tls" style="width:${pct(p.tls)}%" title="TLS ${p.tls ?? 0} ms"></div>
        <div class="phase-seg seg-ttfb" style="width:${pct(p.ttfb)}%" title="TTFB ${p.ttfb ?? 0} ms"></div>
        <div class="phase-seg seg-transfer" style="width:${pct(p.transfer)}%" title="Transfer ${p.transfer ?? 0} ms"></div>
      </div>
      <div class="phase-legend">
        <span class="legend-item"><span class="legend-dot seg-dns"></span>DNS: ${p.dns ?? "--"} ms</span>
        <span class="legend-item"><span class="legend-dot seg-tcp"></span>TCP: ${p.connect ?? "--"} ms</span>
        <span class="legend-item"><span class="legend-dot seg-tls"></span>TLS: ${p.tls ?? "--"} ms</span>
        <span class="legend-item"><span class="legend-dot seg-ttfb"></span>TTFB: ${p.ttfb ?? "--"} ms</span>
        <span class="legend-item"><span class="legend-dot seg-transfer"></span>Transfer: ${p.transfer ?? "--"} ms</span>
      </div>
    </div>

    ${
      ssl
        ? `<div class="chart-box">
            <strong>SSL Certificate Inspector</strong>
            <div class="stats-grid" style="margin-top:10px;margin-bottom:0;">
              <div class="stat-box"><div class="lbl">Days Remaining</div><div class="val">${ssl.ssl_days_remaining} d</div></div>
              <div class="stat-box"><div class="lbl">Subject</div><div class="val" style="font-size:12px;">${esc(ssl.ssl_subject || "--")}</div></div>
              <div class="stat-box"><div class="lbl">Issuer</div><div class="val" style="font-size:12px;">${esc(ssl.ssl_issuer || "--")}</div></div>
              <div class="stat-box"><div class="lbl">Expires At</div><div class="val" style="font-size:12px;">${fmtTime(ssl.ssl_expires_at)}</div></div>
            </div>
          </div>`
        : ""
    }

    <div class="card">
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Time</th>
              <th>Status</th>
              <th>Code</th>
              <th>Total</th>
              <th>DNS / TCP / TLS / TTFB</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody>
            ${checks
              .slice(0, 20)
              .map(
                (c) => `
              <tr>
                <td>${fmtTime(c.checked_at)}</td>
                <td><span class="pill ${esc(c.status)}">${esc(c.status)}</span></td>
                <td class="mono">${c.status_code ?? "--"}</td>
                <td class="mono">${Math.round(c.response_time_ms)} ms</td>
                <td class="mono" style="font-size:12px;color:var(--text-muted);">
                  ${c.dns_time_ms ?? "-"} / ${c.connect_time_ms ?? "-"} / ${c.tls_time_ms ?? "-"} / ${c.ttfb_time_ms ?? "-"}
                </td>
                <td style="color:var(--text-muted);">${esc(c.error_message || "OK")}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function buildLatencyChartSvg(points) {
  if (!points || points.length === 0) {
    return `<div style="color:var(--text-muted);padding:24px;text-align:center;">No check data yet.</div>`;
  }
  const w = 860;
  const h = 170;
  const padL = 44;
  const padR = 14;
  const padT = 14;
  const padB = 24;
  const maxVal = Math.max(50, ...points.map((p) => p.response_time_ms)) * 1.15;

  const coords = points.map((p, i) => {
    const x = points.length === 1 ? (w + padL) / 2 : padL + (i / (points.length - 1)) * (w - padL - padR);
    const y = h - padB - (p.response_time_ms / maxVal) * (h - padT - padB);
    return { x, y, p };
  });

  const linePath = coords.map((c, idx) => `${idx === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
  const areaPath = `${linePath} L${coords[coords.length - 1].x.toFixed(1)},${h - padB} L${coords[0].x.toFixed(1)},${h - padB} Z`;

  const dots = coords
    .map((c) => {
      const color = c.p.status === "down" ? "#ef4444" : c.p.status === "degraded" ? "#f59e0b" : "#10b981";
      const tip = `${Math.round(c.p.response_time_ms)}ms (${c.p.status.toUpperCase()}) at ${fmtTime(c.p.checked_at)}`;
      return `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="3.5" fill="${color}"><title>${esc(tip)}</title></circle>`;
    })
    .join("");

  return `
  <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;">
    <defs>
      <linearGradient id="rtGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#3b82f6" stop-opacity="0.35"/>
        <stop offset="100%" stop-color="#3b82f6" stop-opacity="0.0"/>
      </linearGradient>
    </defs>
    <line x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}" stroke="#26324a" stroke-dasharray="3 3"/>
    <line x1="${padL}" y1="${(h - padB + padT) / 2}" x2="${w - padR}" y2="${(h - padB + padT) / 2}" stroke="#26324a" stroke-dasharray="3 3"/>
    <line x1="${padL}" y1="${h - padB}" x2="${w - padR}" y2="${h - padB}" stroke="#334155"/>
    <text x="4" y="${padT + 4}" fill="#667894" font-size="10">${Math.round(maxVal)}ms</text>
    <text x="4" y="${(h - padB + padT) / 2 + 4}" fill="#667894" font-size="10">${Math.round(maxVal / 2)}ms</text>
    <text x="4" y="${h - padB + 4}" fill="#667894" font-size="10">0ms</text>
    <path d="${areaPath}" fill="url(#rtGrad)"/>
    <path d="${linePath}" fill="none" stroke="#3b82f6" stroke-width="2"/>
    ${dots}
  </svg>`;
}

// ---------- Actions ----------

function openMonitorModal(monitor = null) {
  document.getElementById("monitorModalTitle").textContent = monitor ? "Edit Monitor" : "Add Monitor";
  document.getElementById("mId").value = monitor ? monitor.id : "";
  document.getElementById("mName").value = monitor ? monitor.name : "";
  document.getElementById("mUrl").value = monitor ? monitor.url : "";
  document.getElementById("mMethod").value = monitor ? monitor.method : "GET";
  document.getElementById("mInterval").value = monitor ? monitor.interval_seconds : 60;
  document.getElementById("mTimeout").value = monitor ? monitor.timeout_seconds : 10;
  document.getElementById("mDegradedMs").value = monitor ? monitor.degraded_threshold_ms : 1500;
  document.getElementById("mExpectedStatus").value = monitor ? monitor.expected_status : 200;
  document.getElementById("mKeyword").value = monitor && monitor.keyword ? monitor.keyword : "";
  document.getElementById("mTags").value = monitor ? (monitor.tags || []).join(", ") : "";
  document.getElementById("mHeaders").value = monitor && Object.keys(monitor.headers || {}).length ? JSON.stringify(monitor.headers) : "";
  document.getElementById("mBody").value = monitor && monitor.body ? monitor.body : "";
  document.getElementById("mVerifySsl").checked = monitor ? monitor.verify_ssl : true;
  document.getElementById("mFollowRedirects").checked = monitor ? monitor.follow_redirects : true;
  document.getElementById("monitorModalBackdrop").classList.add("open");
}

function editMonitor(id) {
  const m = state.monitors.find((x) => x.id === id);
  if (m) openMonitorModal(m);
}

async function checkMonitorNow(id) {
  try {
    showToast("Running probe check...");
    await api(`/api/monitors/${id}/check`, { method: "POST" });
    await refreshAll();
    showToast("Probe completed", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function togglePause(id) {
  try {
    await api(`/api/monitors/${id}/pause`, { method: "POST" });
    await refreshAll();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteMonitor(id, name) {
  if (!confirm(`Delete monitor "${name}" and all its check history?`)) return;
  try {
    await api(`/api/monitors/${id}`, { method: "DELETE" });
    showToast(`Deleted "${name}"`, "success");
    await refreshAll();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function seedDemoMonitors() {
  try {
    const res = await api("/api/demo/seed", { method: "POST" });
    showToast(`Loaded ${res.created} sample monitors`, "success");
    await refreshAll();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function acknowledgeIncident(id) {
  try {
    await api(`/api/incidents/${id}/acknowledge`, { method: "POST" });
    showToast("Incident acknowledged", "success");
    await refreshAll();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function testChannel(id) {
  try {
    const res = await api(`/api/alerts/channels/${id}/test`, { method: "POST" });
    if (res.success) showToast("Test alert delivered!", "success");
    else showToast(`Alert failed: ${res.error}`, "error");
    await loadAlerts();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function toggleChannel(id, enabled) {
  try {
    await api(`/api/alerts/channels/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    });
    await loadAlerts();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteChannel(id) {
  try {
    await api(`/api/alerts/channels/${id}`, { method: "DELETE" });
    showToast("Alert channel deleted", "success");
    await loadAlerts();
  } catch (err) {
    showToast(err.message, "error");
  }
}

// ---------- WebSocket Live Updates ----------

function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  const badge = document.getElementById("wsBadge");
  const badgeText = document.getElementById("wsBadgeText");

  ws.onopen = () => {
    badge.classList.remove("offline");
    badgeText.textContent = "LIVE";
  };

  ws.onclose = () => {
    badge.classList.add("offline");
    badgeText.textContent = "RECONNECTING";
    setTimeout(connectWebSocket, 2500);
  };

  ws.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.type === "check_completed") {
        const { monitor, summary, incident } = msg.data;
        if (summary) {
          state.summary = summary;
          renderSummary();
        }
        if (monitor) {
          const idx = state.monitors.findIndex((m) => m.id === monitor.id);
          if (idx >= 0) state.monitors[idx] = monitor;
          else state.monitors.push(monitor);
          renderMonitors();
          if (state.activeDetailId === monitor.id) {
            loadMonitorDetail(monitor.id);
          }
        }
        if (incident) {
          api("/api/incidents?limit=100").then((inc) => {
            state.incidents = inc;
            renderIncidents();
          });
        }
      } else if (msg.type === "monitors_changed" || msg.type === "incident_updated") {
        refreshAll();
      }
    } catch (_) {}
  };
  state.ws = ws;
}

// ---------- Event Bindings ----------

document.querySelectorAll(".nav-tab[data-view]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-tab[data-view]").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".view-section").forEach((s) => s.classList.remove("active"));
    btn.classList.add("active");
    const view = btn.dataset.view;
    document.getElementById(`view-${view}`).classList.add("active");
    if (view === "alerts") loadAlerts();
    if (view === "settings") loadSettings();
  });
});

document.querySelectorAll("#statusFilters .filter-pill").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#statusFilters .filter-pill").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.statusFilter = btn.dataset.filter;
    renderMonitors();
  });
});

document.querySelectorAll("#incidentFilters .filter-pill").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#incidentFilters .filter-pill").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.incidentFilter = btn.dataset.incFilter;
    renderIncidents();
  });
});

document.getElementById("searchInput").addEventListener("input", (e) => {
  state.searchQuery = e.target.value;
  renderMonitors();
});

document.getElementById("btnOpenCreate").addEventListener("click", () => openMonitorModal());
document.getElementById("closeMonitorModal").addEventListener("click", () =>
  document.getElementById("monitorModalBackdrop").classList.remove("open")
);
document.getElementById("cancelMonitorModal").addEventListener("click", () =>
  document.getElementById("monitorModalBackdrop").classList.remove("open")
);
document.getElementById("closeDetailModal").addEventListener("click", () => {
  state.activeDetailId = null;
  document.getElementById("detailModalBackdrop").classList.remove("open");
});

document.getElementById("btnCheckAll").addEventListener("click", async () => {
  try {
    showToast("Checking all active monitors...");
    const res = await api("/api/monitors/check-all", { method: "POST" });
    await refreshAll();
    showToast(`Checked ${res.checked} monitors`, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("monitorForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = document.getElementById("mId").value;
  let headersObj = {};
  const rawHeaders = document.getElementById("mHeaders").value.trim();
  if (rawHeaders) {
    try {
      headersObj = JSON.parse(rawHeaders);
    } catch (_) {
      showToast("Custom headers must be valid JSON", "error");
      return;
    }
  }
  const payload = {
    name: document.getElementById("mName").value.trim(),
    url: document.getElementById("mUrl").value.trim(),
    method: document.getElementById("mMethod").value,
    interval_seconds: parseInt(document.getElementById("mInterval").value, 10),
    timeout_seconds: parseInt(document.getElementById("mTimeout").value, 10),
    degraded_threshold_ms: parseInt(document.getElementById("mDegradedMs").value, 10),
    expected_status: parseInt(document.getElementById("mExpectedStatus").value, 10),
    keyword: document.getElementById("mKeyword").value.trim() || null,
    tags: document
      .getElementById("mTags")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean),
    headers: headersObj,
    body: document.getElementById("mBody").value || null,
    verify_ssl: document.getElementById("mVerifySsl").checked,
    follow_redirects: document.getElementById("mFollowRedirects").checked,
  };

  try {
    if (id) {
      await api(`/api/monitors/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
      showToast("Monitor updated", "success");
    } else {
      await api("/api/monitors", { method: "POST", body: JSON.stringify(payload) });
      showToast("Monitor created and first check started", "success");
    }
    document.getElementById("monitorModalBackdrop").classList.remove("open");
    await refreshAll();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("channelForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = {
    name: document.getElementById("chName").value.trim(),
    channel_type: document.getElementById("chType").value,
    target: document.getElementById("chTarget").value.trim(),
    notify_on_down: document.getElementById("chDown").checked,
    notify_on_recovery: document.getElementById("chRecovery").checked,
    notify_on_degraded: document.getElementById("chDegraded").checked,
  };
  try {
    await api("/api/alerts/channels", { method: "POST", body: JSON.stringify(payload) });
    e.target.reset();
    document.getElementById("chDown").checked = true;
    document.getElementById("chRecovery").checked = true;
    showToast("Alert channel added", "success");
    await loadAlerts();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("chType").addEventListener("change", (e) => {
  const targetInput = document.getElementById("chTarget");
  if (e.target.value === "desktop") {
    targetInput.value = "local-windows-toast";
  } else if (targetInput.value === "local-windows-toast") {
    targetInput.value = "";
  }
});

document.getElementById("btnRefreshLogs").addEventListener("click", loadAlerts);

document.getElementById("settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        retention_days: parseInt(document.getElementById("setRetention").value, 10),
        ssl_warning_days: parseInt(document.getElementById("setSslWarn").value, 10),
      }),
    });
    showToast("Settings saved", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("btnPruneNow").addEventListener("click", async () => {
  try {
    const res = await api("/api/maintenance/prune", { method: "POST" });
    showToast(`Pruned ${res.deleted} old check records`, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("btnSeedDemo").addEventListener("click", seedDemoMonitors);

document.getElementById("importFileInput").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  try {
    const text = await file.text();
    const json = JSON.parse(text);
    const res = await api("/api/import/monitors", { method: "POST", body: JSON.stringify(json) });
    showToast(`Imported ${res.imported} monitors`, "success");
    await refreshAll();
  } catch (err) {
    showToast(`Import failed: ${err.message}`, "error");
  } finally {
    e.target.value = "";
  }
});

// Boot
refreshAll();
connectWebSocket();
setInterval(() => {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) refreshAll();
}, 15000);
