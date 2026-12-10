/* Public Status Page Script */

function esc(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtDuration(sec) {
  if (sec === null || sec === undefined) return "Ongoing";
  const s = Math.round(sec);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

async function loadStatus() {
  const [summary, monitors, incidents] = await Promise.all([
    fetch("/api/summary").then((r) => r.json()),
    fetch("/api/monitors").then((r) => r.json()),
    fetch("/api/incidents?limit=15").then((r) => r.json()),
  ]);

  document.getElementById("statusLastUpdated").textContent = `Updated ${new Date().toLocaleTimeString()}`;

  const banner = document.getElementById("statusBanner");
  const title = document.getElementById("bannerTitle");
  const sub = document.getElementById("bannerSub");
  banner.classList.remove("operational", "degraded", "outage");

  if (summary.down_count > 0) {
    banner.classList.add("outage");
    title.textContent = `${summary.down_count} Service(s) Experiencing Outage`;
    sub.textContent = "Incident response is active.";
  } else if (summary.degraded_count > 0) {
    banner.classList.add("degraded");
    title.textContent = "Degraded Performance Detected";
    sub.textContent = `${summary.degraded_count} service(s) responding slower than threshold.`;
  } else {
    banner.classList.add("operational");
    title.textContent = "All Systems Operational";
    sub.textContent = `${summary.up_count} active service(s) online.`;
  }

  document.getElementById("bannerUptime").textContent =
    summary.avg_uptime_24h !== null ? `${summary.avg_uptime_24h.toFixed(2)}%` : "--";

  const active = monitors.filter((m) => !m.is_paused);
  const servicesEl = document.getElementById("statusServices");
  if (active.length === 0) {
    servicesEl.innerHTML = `<div class="empty-state"><h3>No active services</h3><p>Add monitors from the dashboard to publish them here.</p></div>`;
  } else {
    servicesEl.innerHTML = active
      .map((m) => {
        const bars = new Array(Math.max(0, 30 - (m.recent_bars || []).length))
          .fill(null)
          .concat((m.recent_bars || []).slice(-30))
          .map((b) =>
            b
              ? `<div class="bar-slot ${esc(b.status)}" title="${esc(b.status.toUpperCase())} · ${Math.round(b.response_time_ms)}ms"></div>`
              : `<div class="bar-slot"></div>`
          )
          .join("");

        return `
        <div class="monitor-row" style="grid-template-columns:minmax(200px,2fr) minmax(180px,2fr) 100px 100px;">
          <div class="monitor-identity">
            <span class="status-dot ${esc(m.current_status)}"></span>
            <div>
              <div style="font-weight:600;">${esc(m.name)}</div>
              <div class="monitor-url">${esc(m.url)}</div>
            </div>
          </div>
          <div class="bars-strip">${bars}</div>
          <div class="metric-cell">
            <span class="metric-val">${m.uptime_24h !== null ? m.uptime_24h.toFixed(2) + "%" : "--"}</span>
            <span class="metric-lbl">24h uptime</span>
          </div>
          <div class="metric-cell">
            <span class="metric-val">${m.last_response_time_ms !== null ? Math.round(m.last_response_time_ms) + " ms" : "--"}</span>
            <span class="metric-lbl">${esc(m.current_status.toUpperCase())}</span>
          </div>
        </div>`;
      })
      .join("");
  }

  const incBody = document.getElementById("statusIncidents");
  if (incidents.length === 0) {
    incBody.innerHTML = `<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:20px;">No recent incidents.</td></tr>`;
  } else {
    incBody.innerHTML = incidents
      .map(
        (i) => `
        <tr>
          <td><span class="pill ${esc(i.status)}">${esc(i.status)}</span></td>
          <td>${esc(i.monitor_name || "#" + i.monitor_id)}</td>
          <td>${esc(i.cause || "--")}</td>
          <td>${new Date(i.started_at).toLocaleString()}</td>
          <td class="mono">${fmtDuration(i.duration_seconds)}</td>
        </tr>`
      )
      .join("");
  }
}

loadStatus();
setInterval(loadStatus, 10000);
