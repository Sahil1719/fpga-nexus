/* FPGA Nexus — Admin Portal Controller (server-enforced role=admin) */
(function () {
  "use strict";

  const ADMIN_VIEW_KEY = "fpga_nexus_admin_view";
  const SVG_NS = "http://www.w3.org/2000/svg";

  const VIEW_META = {
    dashboard: ["Admin Dashboard", "Platform-wide metrics, hardware readiness, trends, failures, and recent activity"],
    users: ["User Management", "Approve registrations, suspend or reactivate accounts, and manage admin roles"],
    reservations: ["Reservation Management", "Inspect all reservations, history, and cancel active bookings"],
    hardware: ["Hardware Management", "Physical board diagnostics, USB-JTAG probes, scans, gateways, and maintenance"],
    jobs: ["Programming Jobs", "Search and inspect all user programming jobs, logs, and errors"],
    projects: ["Projects & Files", "Registered projects, uploaded bitstream metadata, and storage consumption"],
    analytics: ["Analytics & Reports", "Usage trends, board utilization, average durations, and CSV exports"],
    audit: ["Audit & Security", "Read-only record of authentication, role, reservation, hardware, and policy events"],
    settings: ["Platform Settings", "Backend-enforced reservation limits, registration policy, maintenance, and retention"],
  };

  const state = {
    initialized: false,
    active: false,
    api: null,
    user: null,
    helpers: null,
    onLogout: null,
    view: "dashboard",
    dashboard: null,
    users: [],
    reservations: [],
    boards: [],
    gateways: [],
    profiles: [],
    slots: [],
    unassignedDevices: [],
    mdpConfigs: [],
    assignDevice: null,
    jobs: [],
    projectsData: null,
    audit: [],
    settings: null,
    selectedJob: null,
    pollTimer: null,
    countdownTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function svgEl(tag, attrs = {}) {
    const el = document.createElementNS(SVG_NS, tag);
    Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, String(v)));
    return el;
  }

  function renderBarChartSvg(container, days, series, opts = {}) {
    container.textContent = "";
    const width = 560;
    const height = 195;
    const padL = 34;
    const padR = 14;
    const padT = 16;
    const padB = 34;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    const allVals = [];
    series.forEach((s) => s.values.forEach((v) => allVals.push(Number(v) || 0)));
    const maxVal = Math.max(1, ...allVals);

    const svg = svgEl("svg", {
      viewBox: `0 0 ${width} ${height}`,
      class: "chart-svg",
      role: "img",
      "aria-label": opts.label || "Trend chart",
    });

    // Horizontal grid lines (0, mid, max)
    [0, Math.ceil(maxVal / 2), maxVal].forEach((tick) => {
      const y = padT + plotH - (tick / maxVal) * plotH;
      svg.appendChild(svgEl("line", { x1: padL, y1: y, x2: width - padR, y2: y, class: "chart-grid" }));
      const lbl = svgEl("text", { x: padL - 7, y: y + 4, class: "chart-axis-text", "text-anchor": "end" });
      lbl.textContent = String(tick);
      svg.appendChild(lbl);
    });

    const n = Math.max(1, days.length);
    const slotW = plotW / n;
    const sCount = series.length;
    const gap = sCount > 1 ? 2 : 0;
    const barW = Math.max(4, Math.min(20, (slotW * 0.72 - gap * (sCount - 1)) / sCount));

    days.forEach((day, i) => {
      const groupW = sCount * barW + (sCount - 1) * gap;
      const startX = padL + i * slotW + (slotW - groupW) / 2;
      series.forEach((s, si) => {
        const val = Number(s.values[i]) || 0;
        const h = val > 0 ? Math.max(3, (val / maxVal) * plotH) : 1;
        const x = startX + si * (barW + gap);
        const y = padT + plotH - h;
        const rect = svgEl("rect", {
          x: x.toFixed(1),
          y: y.toFixed(1),
          width: barW.toFixed(1),
          height: h.toFixed(1),
          rx: 2,
          fill: val > 0 ? s.color : "#E2E8F0",
        });
        const title = svgEl("title");
        title.textContent = `${day} · ${s.name}: ${val}`;
        rect.appendChild(title);
        svg.appendChild(rect);
      });
      if (i === 0 || i === Math.floor(n / 2) || i === n - 1 || (n <= 7)) {
        const lbl = svgEl("text", {
          x: (padL + i * slotW + slotW / 2).toFixed(1),
          y: height - 10,
          class: "chart-axis-text",
          "text-anchor": "middle",
        });
        lbl.textContent = day.slice(5);
        svg.appendChild(lbl);
      }
    });

    container.appendChild(svg);

    if (series.length > 1) {
      const legend = document.createElement("div");
      legend.className = "chart-legend";
      series.forEach((s) => {
        const item = document.createElement("span");
        item.className = "chart-legend-item";
        const sw = svgEl("svg", { width: 10, height: 10, viewBox: "0 0 10 10" });
        sw.appendChild(svgEl("rect", { x: 0, y: 0, width: 10, height: 10, rx: 2, fill: s.color }));
        item.append(sw, document.createTextNode(` ${s.name}`));
        legend.appendChild(item);
      });
      container.appendChild(legend);
    }
  }

  function renderRatioSvg(container, succeeded, failed, cancelled) {
    container.textContent = "";
    const total = succeeded + failed + cancelled;
    if (total === 0) {
      container.appendChild(state.helpers.makeEmptyState("No completed jobs yet", "Submit programming jobs to populate success/failure distribution."));
      return;
    }
    const width = 460;
    const barH = 30;
    const svg = svgEl("svg", { viewBox: `0 0 ${width} 76`, class: "chart-svg", role: "img", "aria-label": "Succeeded vs failed jobs" });
    let x = 0;
    const parts = [
      { label: "Succeeded", value: succeeded, color: "#15966B" },
      { label: "Failed", value: failed, color: "#DC5050" },
      { label: "Cancelled", value: cancelled, color: "#94A3B8" },
    ];
    parts.forEach((p) => {
      if (p.value <= 0) return;
      const w = Math.max(4, (p.value / total) * width);
      const rect = svgEl("rect", { x: x.toFixed(1), y: 12, width: w.toFixed(1), height: barH, fill: p.color });
      const title = svgEl("title");
      title.textContent = `${p.label}: ${p.value} (${((p.value / total) * 100).toFixed(1)}%)`;
      rect.appendChild(title);
      svg.appendChild(rect);
      x += w;
    });
    const pct = ((succeeded / total) * 100).toFixed(1);
    const caption = svgEl("text", { x: 0, y: 64, class: "chart-axis-text" });
    caption.textContent = `Success rate: ${pct}% (${succeeded} succeeded · ${failed} failed · ${cancelled} cancelled)`;
    svg.appendChild(caption);
    container.appendChild(svg);
  }

  function renderUtilizationBars(container, utilRows) {
    container.textContent = "";
    if (!utilRows || !utilRows.length) {
      container.appendChild(state.helpers.makeEmptyState("No board usage recorded", "Jobs executed against physical boards will be ranked here."));
      return;
    }
    const maxCnt = Math.max(1, ...utilRows.map((r) => Number(r.job_count) || 0));
    utilRows.forEach((r) => {
      const row = document.createElement("div");
      row.className = "util-row";
      const lbl = document.createElement("div");
      lbl.className = "util-label mono";
      lbl.textContent = r.board_id;
      const svg = svgEl("svg", { viewBox: "0 0 220 12", class: "util-svg", preserveAspectRatio: "none" });
      svg.appendChild(svgEl("rect", { x: 0, y: 0, width: 220, height: 12, rx: 4, fill: "#E2E8F0" }));
      const w = Math.max(6, (Number(r.job_count) / maxCnt) * 220);
      svg.appendChild(svgEl("rect", { x: 0, y: 0, width: w.toFixed(1), height: 12, rx: 4, fill: "#1769AA" }));
      const cnt = document.createElement("div");
      cnt.className = "util-count mono";
      cnt.textContent = `${r.job_count} job${r.job_count === 1 ? "" : "s"}`;
      row.append(lbl, svg, cnt);
      container.appendChild(row);
    });
  }

  function fmtMs(ms) {
    if (ms == null || !Number.isFinite(Number(ms))) return "-";
    const v = Number(ms);
    return v < 1000 ? `${Math.round(v)} ms` : `${(v / 1000).toFixed(2)} s`;
  }

  function fmtSec(sec) {
    if (sec == null || !Number.isFinite(Number(sec))) return "-";
    const s = Math.round(Number(sec));
    if (s < 60) return `${s} s`;
    if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
    return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  }

  function setActiveView(view) {
    const target = VIEW_META[view] ? view : "dashboard";
    state.view = target;
    sessionStorage.setItem(ADMIN_VIEW_KEY, target);
    document.querySelectorAll("[data-admin-view]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.adminView === target);
    });
    document.querySelectorAll("#admin-portal .view-section").forEach((sec) => {
      sec.classList.toggle("hidden", sec.id !== `a-view-${target}`);
    });
    const meta = VIEW_META[target];
    $("a-page-title").textContent = meta[0];
    $("a-page-subtitle").textContent = meta[1];
    loadCurrentView();
  }

  function setTopStatus() {
    const gws = state.gateways.length ? state.gateways : (state.dashboard ? state.dashboard.gateways || [] : []);
    const gwDot = $("a-gw-dot");
    const gwTxt = $("a-gw-text");
    if (!gws.length) {
      gwTxt.textContent = "None";
      gwDot.className = "status-dot";
    } else {
      const online = gws.filter((g) => g.healthy != null ? g.healthy : g.status === "online").length;
      gwTxt.textContent = online === gws.length ? `Online (${online}/${gws.length})` : `Offline (${online}/${gws.length})`;
      gwDot.className = `status-dot ${online === gws.length ? "ok" : online > 0 ? "warn" : "bad"}`;
    }
    let bSummary = state.dashboard && state.dashboard.boards ? state.dashboard.boards : null;
    if (!bSummary && state.boards.length) {
      bSummary = {
        available: state.boards.filter((x) => x.availability === "available").length,
        reserved: state.boards.filter((x) => x.availability === "reserved").length,
        programming: state.boards.filter((x) => x.availability === "busy").length,
        maintenance: state.boards.filter((x) => x.availability === "maintenance").length,
      };
    }
    const hwDot = $("a-hw-dot");
    const hwTxt = $("a-hw-text");
    if (bSummary && bSummary.available > 0) {
      hwTxt.textContent = `Available (${bSummary.available})`;
      hwDot.className = "status-dot ok";
    } else if (bSummary && (bSummary.reserved > 0 || bSummary.programming > 0)) {
      hwTxt.textContent = `In Use (${bSummary.reserved + bSummary.programming})`;
      hwDot.className = "status-dot warn";
    } else if (bSummary && bSummary.maintenance > 0) {
      hwTxt.textContent = `Maintenance (${bSummary.maintenance})`;
      hwDot.className = "status-dot warn";
    } else {
      hwTxt.textContent = "Offline";
      hwDot.className = "status-dot bad";
    }
  }

  async function loadDashboard() {
    const data = await state.api.adminDashboard();
    state.dashboard = data;
    state.gateways = data.gateways || [];
    setTopStatus();

    const u = data.users;
    const b = data.boards;
    const r = data.reservations;
    const j = data.jobs;
    const st = data.storage;

    $("a-kpi-u-total").textContent = String(u.total);
    $("a-kpi-u-sub").textContent = `${u.active} active · ${u.pending} pending`;
    $("a-kpi-u-active").textContent = String(u.active);
    $("a-kpi-u-susp").textContent = `${u.suspended} suspended`;
    $("a-kpi-u-pending").textContent = String(u.pending);
    $("a-kpi-u-pending").className = `kpi-value ${u.pending > 0 ? "warn-val" : ""}`.trim();

    const pendBadge = $("a-nav-pending-count");
    pendBadge.textContent = String(u.pending);
    pendBadge.className = `nav-count ${u.pending > 0 ? "warn" : "hidden"}`;

    $("a-kpi-b-total").textContent = String(b.total);
    $("a-kpi-b-sub").textContent = `${b.available} avail · ${b.reserved} res · ${b.maintenance} maint`;
    $("a-kpi-r-active").textContent = String(r.active);
    $("a-kpi-r-sub").textContent = `${r.total} total (${r.expired} exp · ${r.cancelled} cxl)`;

    $("a-kpi-j-total").textContent = String(j.total);
    $("a-kpi-j-active").textContent = `${j.active} active · ${j.cancelled} cancelled`;
    $("a-kpi-j-ok").textContent = String(j.succeeded);
    $("a-kpi-j-fail").textContent = String(j.failed);
    $("a-kpi-j-fail").className = `kpi-value ${j.failed > 0 ? "bad-val" : ""}`.trim();
    $("a-kpi-j-avg").textContent = fmtMs(data.avg_programming_duration_ms);
    $("a-kpi-storage").textContent = state.helpers.fmtBytes(st.total_bytes);
    $("a-kpi-storage-sub").textContent = `${st.active_files} active · ${st.terminal_files} retained`;

    renderBarChartSvg(
      $("a-chart-reg"),
      data.trends.days,
      [{ name: "Registrations", values: data.trends.registrations, color: "#1769AA" }],
      { label: "14-day registrations" }
    );
    renderBarChartSvg(
      $("a-chart-jobs"),
      data.trends.days,
      [
        { name: "Succeeded", values: data.trends.jobs_succeeded, color: "#15966B" },
        { name: "Failed", values: data.trends.jobs_failed, color: "#DC5050" },
      ],
      { label: "14-day programming jobs" }
    );
    renderUtilizationBars($("a-dash-util"), data.board_utilization);

    // Gateways summary
    const gwBox = $("a-dash-gws");
    gwBox.textContent = "";
    if (!state.gateways.length) {
      gwBox.appendChild(state.helpers.makeEmptyState("No gateway agents registered", "Start a lab gateway agent to monitor live hardware."));
    } else {
      state.gateways.forEach((gw) => {
        const row = document.createElement("div");
        row.className = "list-row";
        const main = document.createElement("div");
        main.className = "list-row-main";
        const t = document.createElement("div");
        t.className = "list-row-title mono";
        t.textContent = gw.gateway_id;
        const sub = document.createElement("div");
        sub.className = "list-row-sub";
        const age = gw.heartbeat_age_seconds == null ? "no hb" : `hb ${Math.round(gw.heartbeat_age_seconds)}s ago`;
        sub.textContent = `${age} · boards: ${(gw.board_ids || []).join(", ") || "none"}`;
        main.append(t, sub);
        row.append(main, state.helpers.makeBadge(gw.healthy || gw.status === "online" ? "online" : "offline"));
        gwBox.appendChild(row);
      });
    }

    // Recent failed jobs
    const failBox = $("a-dash-failed");
    failBox.textContent = "";
    if (!data.recent_failed_jobs || !data.recent_failed_jobs.length) {
      failBox.appendChild(state.helpers.makeEmptyState("No failed programming jobs", "All recorded jobs succeeded or are in progress."));
    } else {
      data.recent_failed_jobs.forEach((fj) => {
        const row = document.createElement("div");
        row.className = "list-row clickable";
        row.addEventListener("click", () => {
          setActiveView("jobs");
          $("a-job-failed-only").checked = true;
          loadJobs();
        });
        const main = document.createElement("div");
        main.className = "list-row-main";
        const t = document.createElement("div");
        t.className = "list-row-title";
        t.textContent = `${fj.filename} (${fj.board_id})`;
        const sub = document.createElement("div");
        sub.className = "list-row-sub mono";
        sub.textContent = `${String(fj.job_id).slice(0, 8)}… · ${fj.error_message || "failed"}`;
        main.append(t, sub);
        row.append(main, state.helpers.makeBadge("failed"));
        failBox.appendChild(row);
      });
    }

    // Recent activity
    const actBox = $("a-dash-activity");
    actBox.textContent = "";
    if (!data.recent_activity || !data.recent_activity.length) {
      actBox.appendChild(state.helpers.makeEmptyState("No audit activity yet", "System events will appear here."));
    } else {
      data.recent_activity.slice(0, 8).forEach((ev) => {
        const row = document.createElement("div");
        row.className = "list-row";
        const main = document.createElement("div");
        main.className = "list-row-main";
        const t = document.createElement("div");
        t.className = "list-row-title";
        t.textContent = ev.action;
        const sub = document.createElement("div");
        sub.className = "list-row-sub mono";
        sub.textContent = `${ev.actor_type}:${String(ev.actor_id).slice(0, 10)} · ${state.helpers.fmtShortTime(ev.timestamp)}`;
        main.append(t, sub);
        row.append(main, state.helpers.makeBadge(ev.outcome));
        actBox.appendChild(row);
      });
    }
  }

  async function loadUsers() {
    const res = await state.api.adminListUsers({
      search: $("a-user-search").value.trim(),
      status: $("a-user-status").value,
      role: $("a-user-role").value,
    });
    state.users = res.users || [];
    const tbody = $("a-users-tbody");
    tbody.textContent = "";
    if (!state.users.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 9;
      td.className = "empty-cell";
      td.textContent = "No users match the current filter.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    state.users.forEach((u) => {
      const tr = document.createElement("tr");
      const tdU = document.createElement("td");
      tdU.className = "mono";
      tdU.textContent = u.username;
      const tdNE = document.createElement("td");
      const ne1 = document.createElement("div");
      ne1.textContent = u.full_name || "-";
      const ne2 = document.createElement("div");
      ne2.className = "muted small";
      ne2.textContent = u.email || "-";
      tdNE.append(ne1, ne2);

      const tdRole = document.createElement("td");
      tdRole.appendChild(state.helpers.makeBadge(u.role, u.role === "admin" ? "badge-info" : "badge-muted"));
      const tdSt = document.createElement("td");
      const stCls = u.status === "active" ? "badge-pass" : u.status === "pending" ? "badge-warn" : "badge-danger";
      tdSt.appendChild(state.helpers.makeBadge(u.status, stCls));

      const tdP = document.createElement("td");
      tdP.className = "mono";
      tdP.textContent = String(u.project_count);
      const tdR = document.createElement("td");
      tdR.className = "mono";
      tdR.textContent = String(u.active_reservations);
      const tdJ = document.createElement("td");
      tdJ.className = "mono";
      tdJ.textContent = String(u.job_count);
      const tdC = document.createElement("td");
      tdC.className = "mono small";
      tdC.textContent = state.helpers.fmtTime(u.created_at);

      const tdAct = document.createElement("td");
      const wrap = document.createElement("div");
      wrap.className = "btn-row";
      const isSelf = u.user_id === state.user.user_id;

      const btnDet = document.createElement("button");
      btnDet.className = "btn btn-ghost btn-xs";
      btnDet.type = "button";
      btnDet.textContent = "Details";
      btnDet.addEventListener("click", () => openUserDetail(u.user_id));
      wrap.appendChild(btnDet);

      if (u.status === "pending") {
        const bApp = document.createElement("button");
        bApp.className = "btn btn-primary btn-xs";
        bApp.type = "button";
        bApp.textContent = "Approve";
        bApp.addEventListener("click", () => doUserAction(u, "approve"));
        const bRej = document.createElement("button");
        bRej.className = "btn btn-danger btn-xs";
        bRej.type = "button";
        bRej.textContent = "Reject";
        bRej.addEventListener("click", () => doUserAction(u, "reject"));
        wrap.append(bApp, bRej);
      } else if (u.status === "active") {
        const bSusp = document.createElement("button");
        bSusp.className = "btn btn-danger btn-xs";
        bSusp.type = "button";
        bSusp.textContent = "Suspend";
        bSusp.disabled = isSelf;
        if (isSelf) bSusp.title = "Cannot suspend your own account";
        bSusp.addEventListener("click", () => doUserAction(u, "suspend"));
        wrap.appendChild(bSusp);
      } else {
        const bRe = document.createElement("button");
        bRe.className = "btn btn-primary btn-xs";
        bRe.type = "button";
        bRe.textContent = "Reactivate";
        bRe.addEventListener("click", () => doUserAction(u, "reactivate"));
        wrap.appendChild(bRe);
      }

      const bRole = document.createElement("button");
      bRole.className = "btn btn-secondary btn-xs";
      bRole.type = "button";
      const nextRole = u.role === "admin" ? "user" : "admin";
      bRole.textContent = nextRole === "admin" ? "Make Admin" : "Revoke Admin";
      bRole.disabled = isSelf;
      if (isSelf) bRole.title = "Cannot modify your own role";
      bRole.addEventListener("click", () => doRoleChange(u, nextRole));
      wrap.appendChild(bRole);

      tdAct.appendChild(wrap);
      tr.append(tdU, tdNE, tdRole, tdSt, tdP, tdR, tdJ, tdC, tdAct);
      tbody.appendChild(tr);
    });
  }

  async function doUserAction(u, action) {
    const labelMap = { approve: "Approve Account", reject: "Reject Registration", suspend: "Suspend Account", reactivate: "Reactivate Account" };
    if (action === "suspend" || action === "reject") {
      const ok = await state.helpers.askConfirm(
        labelMap[action],
        `${labelMap[action]} for '${u.username}'? Active sessions will be revoked immediately.`,
        labelMap[action]
      );
      if (!ok) return;
    }
    try {
      await state.api.adminUserAction(u.user_id, action);
      state.helpers.toast(`${labelMap[action]}: ${u.username}`);
      loadUsers();
      loadDashboard();
    } catch (err) {
      state.helpers.toast(err.message, "error");
    }
  }

  async function doRoleChange(u, nextRole) {
    const ok = await state.helpers.askConfirm(
      nextRole === "admin" ? "Grant Admin Privileges" : "Revoke Admin Privileges",
      `Change role for '${u.username}' from '${u.role}' to '${nextRole}'? This action is audited.`,
      "Update Role"
    );
    if (!ok) return;
    try {
      await state.api.adminSetUserRole(u.user_id, nextRole);
      state.helpers.toast(`Updated role for '${u.username}' to ${nextRole}`);
      loadUsers();
    } catch (err) {
      state.helpers.toast(err.message, "error");
    }
  }

  async function openUserDetail(userId) {
    try {
      const det = await state.api.adminGetUser(userId);
      const u = det.user;
      $("adm-u-title").textContent = `${u.username} (${u.role})`;
      $("adm-u-sub").textContent = u.user_id;
      const meta = $("adm-u-meta");
      meta.textContent = "";
      [
        ["Full Name", u.full_name || "-"],
        ["Email", u.email || "-"],
        ["Status", u.status],
        ["Projects", String(det.project_count)],
        ["Registered", state.helpers.fmtTime(u.created_at)],
        ["Updated", state.helpers.fmtTime(u.updated_at || u.created_at)],
      ].forEach(([k, v]) => {
        const cell = document.createElement("div");
        cell.className = "spec-cell";
        const s = document.createElement("span");
        s.textContent = k;
        const st = document.createElement("strong");
        st.textContent = v;
        cell.append(s, st);
        meta.appendChild(cell);
      });

      const rt = $("adm-u-res-tbody");
      rt.textContent = "";
      if (!det.reservations.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 4;
        td.className = "empty-cell";
        td.textContent = "No reservations recorded.";
        tr.appendChild(td);
        rt.appendChild(tr);
      } else {
        det.reservations.forEach((r) => {
          const tr = document.createElement("tr");
          const tdB = document.createElement("td");
          tdB.className = "mono";
          tdB.textContent = r.board_id;
          const tdS = document.createElement("td");
          tdS.appendChild(state.helpers.makeBadge(r.status));
          const tdC = document.createElement("td");
          tdC.className = "mono small";
          tdC.textContent = state.helpers.fmtTime(r.created_at);
          const tdE = document.createElement("td");
          tdE.className = "mono small";
          tdE.textContent = state.helpers.fmtTime(r.expires_at);
          tr.append(tdB, tdS, tdC, tdE);
          rt.appendChild(tr);
        });
      }

      const jt = $("adm-u-jobs-tbody");
      jt.textContent = "";
      if (!det.jobs.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 6;
        td.className = "empty-cell";
        td.textContent = "No programming jobs recorded.";
        tr.appendChild(td);
        jt.appendChild(tr);
      } else {
        det.jobs.forEach((j) => {
          const tr = document.createElement("tr");
          const tdId = document.createElement("td");
          tdId.className = "mono small";
          tdId.textContent = `${j.job_id.slice(0, 8)}…`;
          const tdB = document.createElement("td");
          tdB.className = "mono";
          tdB.textContent = j.board_id;
          const tdF = document.createElement("td");
          tdF.className = "filename-cell";
          tdF.textContent = j.filename;
          const tdS = document.createElement("td");
          tdS.appendChild(state.helpers.makeBadge(j.status));
          const tdH = document.createElement("td");
          tdH.appendChild(state.helpers.makeBadge(state.helpers.fmtHwLabel(j.hardware_test_status)));
          const tdC = document.createElement("td");
          tdC.className = "mono small";
          tdC.textContent = state.helpers.fmtTime(j.created_at);
          tr.append(tdId, tdB, tdF, tdS, tdH, tdC);
          jt.appendChild(tr);
        });
      }

      $("admin-user-modal").classList.remove("hidden");
    } catch (err) {
      state.helpers.toast(err.message, "error");
    }
  }

  async function loadReservations() {
    const res = await state.api.adminListReservations({
      user: $("a-res-user").value.trim(),
      status: $("a-res-status").value,
      limit: 150,
    });
    state.reservations = res.reservations || [];
    const tbody = $("a-res-tbody");
    tbody.textContent = "";
    if (!state.reservations.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 7;
      td.className = "empty-cell";
      td.textContent = "No reservations match the current filter.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    state.reservations.forEach((r) => {
      const tr = document.createElement("tr");
      const tdU = document.createElement("td");
      tdU.className = "mono";
      tdU.textContent = r.username;
      const tdB = document.createElement("td");
      tdB.className = "mono";
      tdB.textContent = r.board_id;
      const tdS = document.createElement("td");
      tdS.className = "mono small";
      tdS.textContent = state.helpers.fmtTime(r.created_at);
      const tdE = document.createElement("td");
      tdE.className = "mono small";
      tdE.textContent = state.helpers.fmtTime(r.expires_at);
      const tdSt = document.createElement("td");
      tdSt.appendChild(state.helpers.makeBadge(r.status));
      const tdJ = document.createElement("td");
      tdJ.className = "mono";
      tdJ.textContent = String(r.job_count || 0);
      const tdAct = document.createElement("td");
      if (r.status === "active") {
        const btn = document.createElement("button");
        btn.className = "btn btn-danger btn-xs";
        btn.type = "button";
        btn.textContent = "Cancel";
        btn.addEventListener("click", async () => {
          const ok = await state.helpers.askConfirm(
            "Cancel Reservation",
            `Cancel active reservation on '${r.board_id}' held by '${r.username}'?`,
            "Cancel Reservation"
          );
          if (!ok) return;
          try {
            await state.api.adminCancelReservation(r.reservation_id);
            state.helpers.toast(`Cancelled reservation for ${r.username}`);
            loadReservations();
            loadDashboard();
          } catch (err) {
            state.helpers.toast(err.message, "error");
          }
        });
        tdAct.appendChild(btn);
      } else {
        tdAct.className = "muted small";
        tdAct.textContent = r.released_at ? state.helpers.fmtShortTime(r.released_at) : "-";
      }
      tr.append(tdU, tdB, tdS, tdE, tdSt, tdJ, tdAct);
      tbody.appendChild(tr);
    });
  }

  async function loadHardware() {
    const [bRes, pRes, blRes, clRes, mcvRes] = await Promise.all([
      state.api.adminListBoards(),
      state.api.listBoardProfiles(),
      state.api.adminListBaselines().catch(() => ({ baselines: [] })),
      state.api.adminListManualChecklists().catch(() => ({ checklists: [] })),
      state.api.adminListManualVerifications({ limit: 50 }).catch(() => ({ verifications: [] })),
    ]);
    state.boards = bRes.boards || [];
    state.gateways = bRes.gateways || [];
    state.profiles = pRes.board_profiles || [];
    state.slots = bRes.slots || [];
    state.unassignedDevices = bRes.unassigned_devices || [];
    state.mdpConfigs = bRes.mdp_configs || [];
    state.baselines = blRes.baselines || [];
    state.checklists = clRes.checklists || [];
    state.manualVerifications = mcvRes.verifications || [];
    setTopStatus();

    const grid = $("a-boards-grid");
    grid.textContent = "";
    if (!state.boards.length) {
      grid.appendChild(state.helpers.makeEmptyState("No physical boards reported", "Connect a lab gateway agent to view USB-JTAG diagnostics."));
    } else {
      state.boards.forEach((b) => {
        const card = document.createElement("div");
        const stCls = ["available", "reserved", "busy", "offline", "unavailable", "maintenance"].includes(b.availability)
          ? `status-${b.availability}`
          : "";
        card.className = `board-card ${stCls}`.trim();

        const head = document.createElement("div");
        head.className = "board-head";
        const left = document.createElement("div");
        const t = document.createElement("div");
        t.className = "board-title";
        t.textContent = b.display_name || b.board_id;
        const sub = document.createElement("div");
        sub.className = "board-sub";
        sub.textContent = `${b.board_id} · ${b.family ? `${b.family} · ` : ""}${b.fpga_part}`;
        left.append(t, sub);
        const label = state.helpers.boardDisplayStatus(b);
        head.append(left, state.helpers.makeBadge(label));

        const probes = document.createElement("div");
        probes.className = "probe-strip";
        const addProbe = (k, ok, v) => {
          const item = document.createElement("div");
          item.className = `probe-item ${ok ? "ok" : "bad"}`;
          const s1 = document.createElement("span");
          s1.textContent = k;
          const s2 = document.createElement("small");
          s2.textContent = v;
          item.append(s1, s2);
          probes.appendChild(item);
        };
        addProbe("GW", Boolean(b.gateway_healthy), b.gateway_healthy ? "ONLINE" : "OFFLINE");
        addProbe("USB", Boolean(b.gateway_healthy && b.usb_detected), b.gateway_healthy && b.usb_detected ? "OK" : "NO");
        addProbe(b.transport === "usb_spi" ? "SPI" : (b.jtag_required === false ? "REPL" : "JTAG"), Boolean(b.gateway_healthy && b.jtag_detected), b.gateway_healthy && b.jtag_detected ? "OK" : "NO");
        addProbe("ID", Boolean(b.gateway_healthy && b.jtag_identity_verified), b.gateway_healthy && b.jtag_identity_verified ? "VERIFIED" : "NO");

        const spec = document.createElement("div");
        spec.className = "spec-grid";
        const addSpec = (k, v, mono = false) => {
          const cell = document.createElement("div");
          cell.className = "spec-cell";
          const ks = document.createElement("span");
          ks.textContent = k;
          const vs = document.createElement("strong");
          if (mono) vs.className = "mono";
          vs.textContent = v;
          cell.append(ks, vs);
          spec.appendChild(cell);
        };
        const hbAge = b.gateway_heartbeat_age_seconds == null ? "no hb" : `${Math.round(b.gateway_heartbeat_age_seconds)}s ago`;
        addSpec("Family / Vendor", `${b.family || "-"} · ${b.vendor || "-"}`);
        addSpec("Interface", b.programming_interface || "FTDI USB-JTAG");
        addSpec("Physical Detection", b.detected ? "DETECTED" : "NOT DETECTED");
        addSpec("FPGA Identity", `${b.detected_fpga_model || "none"}${b.jtag_idcode ? ` / ${b.jtag_idcode}` : ""}${b.jtag_identity_verified ? " (verified)" : " (unverified)"}`);
        addSpec("Gateway Assignment", `${b.gateway_id} · ${hbAge}`, true);
        addSpec("USB Selector", b.detected && b.usb_identity && b.usb_identity.busdev_num ? b.usb_identity.busdev_num : "Not attached", true);
        if (b.configuration_profile) {
          addSpec("Config Profile", b.configuration_profile, true);
          addSpec("Registered Serial", b.registered_ftdi_serial || "None (usb_path fallback)", true);
          addSpec("Registered USB Path", b.registered_usb_path || "Unpinned", true);
          addSpec("Capabilities", (b.capabilities || []).join(", ") || "-");
          addSpec("Methods", (b.supported_programming_methods || []).join(", ") || "None (discovery-only)");
          addSpec("Jumper Sensor", "None (manual attestation)");
        }
        addSpec("Last Scan", b.last_scan_at ? state.helpers.fmtTime(b.last_scan_at) : "Never scanned");
        addSpec("Cleanup State", `${b.cleanup_state || "unknown_dirty"} (dirty=${b.dirty_flag ? "yes" : "no"})`, true);
        addSpec("Recovery", `${b.reconciliation_state || "done"}${b.recovery_blocked ? " · BLOCKED" : ""}`, true);
        addSpec("Clean Source", b.last_clean_source || "none", true);
        addSpec("Auto Cleanup", b.auto_cleanup_supported ? "Enabled" : "Disabled (manual/pending)");
        addSpec("Reservation", b.reservation ? `${b.reservation.username} (exp ${state.helpers.fmtShortTime(b.reservation.expires_at)})` : "Unreserved");

        const reason = document.createElement("p");
        const isQuar = b.display_status === "QUARANTINED" || b.cleanup_state === "quarantined" || b.cleanup_state === "cleanup_failed";
        const isMaint = Boolean(b.maintenance_mode) || isQuar;
        const blocked = ["offline", "unavailable", "unknown"].includes(b.availability);
        reason.className = `board-reason${isMaint ? " maint-note" : blocked ? " blocked" : ""}`;
        reason.textContent = isQuar
          ? `Quarantined: ${(b.cleanup_error && b.cleanup_error.message) || b.maintenance_note || "Cleanup verification failed"}`
          : (isMaint
            ? `Maintenance: ${b.maintenance_note || "Scheduled maintenance"}`
            : (b.error_state
              ? `Error: ${typeof b.error_state === "object" ? (b.error_state.message || b.error_state.code || "Hardware error") : String(b.error_state)}`
              : (b.status_reason || "")));

        const actions = document.createElement("div");
        actions.className = "board-actions";
        const bScan = document.createElement("button");
        bScan.className = "btn btn-secondary btn-xs";
        bScan.type = "button";
        bScan.textContent = "Trigger Scan";
        bScan.addEventListener("click", async () => {
          try {
            await state.api.scanBoard(b.board_id);
            state.helpers.toast(`Scan dispatched to '${b.board_id}'`);
            setTimeout(() => loadHardware(), 900);
          } catch (err) {
            state.helpers.toast(err.message, "error");
          }
        });
        actions.appendChild(bScan);

        if (b.maintenance_mode) {
          const bRest = document.createElement("button");
          bRest.className = "btn btn-primary btn-xs";
          bRest.type = "button";
          bRest.textContent = "Restore Board";
          bRest.addEventListener("click", async () => {
            try {
              await state.api.adminSetBoardMaintenance(b.board_id, false, "");
              state.helpers.toast(`Restored '${b.board_id}' from maintenance`);
              loadHardware();
            } catch (err) {
              state.helpers.toast(err.message, "error");
            }
          });
          actions.appendChild(bRest);
        } else {
          const bMaint = document.createElement("button");
          bMaint.className = "btn btn-danger btn-xs";
          bMaint.type = "button";
          bMaint.textContent = "Mark Maintenance";
          bMaint.addEventListener("click", () => {
            $("maint-board-id").value = b.board_id;
            $("maint-desc").textContent = `Board '${b.board_id}' will be marked MAINTENANCE and blocked from new reservations and programming jobs.`;
            $("maint-note").value = b.maintenance_note || "";
            $("maint-error").classList.add("hidden");
            $("maint-modal").classList.remove("hidden");
            $("maint-note").focus();
          });
          actions.appendChild(bMaint);
        }

        const bClean = document.createElement("button");
        bClean.className = "btn btn-secondary btn-xs";
        bClean.type = "button";
        bClean.textContent = "Re-run Cleanup";
        bClean.disabled = !b.auto_cleanup_supported || isQuar || Boolean(b.reservation);
        bClean.title = !b.auto_cleanup_supported
          ? "Automatic cleanup disabled pending physical validation"
          : (isQuar ? "Resolve quarantine first" : "Queue verified cleanup job");
        bClean.addEventListener("click", async () => {
          try {
            const out = await state.api.adminTriggerCleanup(b.board_id, "admin_rerun");
            state.helpers.toast(`Queued cleanup job '${out.cleanup_job_id}' for '${b.board_id}'`);
            loadHardware();
          } catch (err) {
            state.helpers.toast(err.message, "error");
          }
        });
        actions.appendChild(bClean);

        if (isQuar) {
          const bResQ = document.createElement("button");
          bResQ.className = "btn btn-primary btn-xs";
          bResQ.type = "button";
          bResQ.textContent = "Resolve Quarantine";
          bResQ.addEventListener("click", async () => {
            const targetState = window.prompt("Target state ('manual_maintenance' or 'unknown_dirty'):", "manual_maintenance");
            if (!targetState) return;
            const ref = window.prompt("Manual attestation reference (e.g. INC-2027-001):", "");
            if (!ref) return;
            const notes = window.prompt("Investigation notes (optional):", "") || "";
            try {
              await state.api.adminResolveQuarantine(b.board_id, {
                target_state: targetState.trim(),
                manual_attestation_ref: ref.trim(),
                notes: notes.trim(),
              });
              state.helpers.toast(`Quarantine resolved for '${b.board_id}' (${targetState.trim()})`);
              loadHardware();
            } catch (err) {
              state.helpers.toast(err.message, "error");
            }
          });
          actions.appendChild(bResQ);
        } else if (b.dirty_flag || b.recovery_blocked || b.cleanup_state !== "idle") {
          const bMcv = document.createElement("button");
          bMcv.className = "btn btn-secondary btn-xs";
          bMcv.type = "button";
          bMcv.textContent = "Submit Manual Verify";
          bMcv.addEventListener("click", async () => {
            const matching = (state.checklists || []).filter(
              (c) => c.board_family === (b.profile_id || b.board_id) && (!c.configuration_profile || c.configuration_profile === b.configuration_profile)
            );
            const defCl = matching[0] || (state.checklists || [])[0];
            const cid = window.prompt("Checklist ID:", defCl ? defCl.checklist_id : "");
            if (!cid) return;
            const crevRaw = window.prompt("Checklist revision:", defCl ? String(defCl.revision) : "1");
            const crev = Number.parseInt(crevRaw || "", 10);
            if (!Number.isInteger(crev) || crev < 1) {
              state.helpers.toast("Checklist revision must be a positive integer", "error");
              return;
            }
            const ident = window.prompt("Verified board identity (serial or USB path):", b.registered_ftdi_serial || b.registered_usb_path || "");
            if (!ident) return;
            const evRef = window.prompt("Evidence reference (log/photo path or ticket):", "");
            if (!evRef) return;
            const evSha = window.prompt("Evidence SHA-256 (64 lowercase hex):", "");
            if (!evSha) return;
            try {
              const out = await state.api.adminSubmitManualCleanup(b.board_id, {
                checklist_id: cid.trim(),
                checklist_revision: crev,
                cleanup_cycle_id: b.cleanup_cycle_id || "",
                board_identity_ref: ident.trim(),
                evidence_refs: [evRef.trim()],
                evidence_sha256: evSha.trim().toLowerCase(),
                notes: "",
              });
              state.helpers.toast(`Submitted verification '${out.verification.verification_id}' for independent approval`);
              loadHardware();
            } catch (err) {
              state.helpers.toast(err.message, "error");
            }
          });
          actions.appendChild(bMcv);
        }

        card.append(head, probes, spec, reason, actions);
        grid.appendChild(card);
      });
    }

    const gwt = $("a-gws-tbody");
    gwt.textContent = "";
    if (!state.gateways.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 7;
      td.className = "empty-cell";
      td.textContent = "No gateway agents registered.";
      tr.appendChild(td);
      gwt.appendChild(tr);
    } else {
      state.gateways.forEach((gw) => {
        const tr = document.createElement("tr");
        const tdId = document.createElement("td");
        tdId.className = "mono";
        tdId.textContent = gw.gateway_id;
        const tdN = document.createElement("td");
        tdN.textContent = gw.name;
        const tdS = document.createElement("td");
        tdS.appendChild(state.helpers.makeBadge(gw.status));
        const tdSock = document.createElement("td");
        tdSock.appendChild(state.helpers.makeBadge(gw.connected ? "connected" : "offline"));
        const tdAge = document.createElement("td");
        tdAge.className = "mono";
        tdAge.textContent = gw.heartbeat_age_seconds == null ? "-" : `${gw.heartbeat_age_seconds}s`;
        const tdLast = document.createElement("td");
        tdLast.className = "mono small";
        tdLast.textContent = gw.last_heartbeat_at ? state.helpers.fmtTime(gw.last_heartbeat_at) : "-";
        const tdB = document.createElement("td");
        tdB.className = "mono small";
        tdB.textContent = (gw.board_ids || []).join(", ") || "-";
        tr.append(tdId, tdN, tdS, tdSock, tdAge, tdLast, tdB);
        gwt.appendChild(tr);
      });
    }

    // M25.4 Manual Cleanup Verifications (dual-control approval queue)
    const mcvBody = $("a-mcv-tbody");
    if (mcvBody) {
      mcvBody.textContent = "";
      if (!state.manualVerifications.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 7;
        td.className = "empty-cell";
        td.textContent = "No manual cleanup verifications recorded.";
        tr.appendChild(td);
        mcvBody.appendChild(tr);
      } else {
        state.manualVerifications.forEach((v) => {
          const tr = document.createElement("tr");
          const tdId = document.createElement("td");
          tdId.className = "mono small";
          tdId.textContent = v.verification_id;
          const tdB = document.createElement("td");
          tdB.className = "mono";
          tdB.textContent = v.board_id;
          const tdC = document.createElement("td");
          tdC.className = "mono small";
          tdC.textContent = `${v.checklist_id} r${v.checklist_revision}`;
          const tdCyc = document.createElement("td");
          tdCyc.className = "mono small";
          tdCyc.textContent = String(v.cleanup_cycle_id || "").slice(0, 12);
          const tdSha = document.createElement("td");
          tdSha.className = "mono small";
          tdSha.textContent = String(v.evidence_sha256 || "").slice(0, 12);
          const tdSt = document.createElement("td");
          tdSt.appendChild(state.helpers.makeBadge(v.status));
          const tdAct = document.createElement("td");
          if (v.status === "pending_approval") {
            const isSelf = state.user && v.operator_id === state.user.user_id;
            const bApp = document.createElement("button");
            bApp.className = "btn btn-primary btn-xs";
            bApp.type = "button";
            bApp.textContent = "Approve";
            bApp.disabled = Boolean(isSelf);
            if (isSelf) bApp.title = "Distinct authorized approver required";
            bApp.addEventListener("click", async () => {
              try {
                await state.api.adminApproveManualCleanup(v.verification_id, "approve", "");
                state.helpers.toast(`Approved verification '${v.verification_id}'`);
                loadHardware();
              } catch (err) {
                state.helpers.toast(err.message, "error");
              }
            });
            const bRej = document.createElement("button");
            bRej.className = "btn btn-danger btn-xs";
            bRej.type = "button";
            bRej.textContent = "Reject";
            bRej.disabled = Boolean(isSelf);
            bRej.addEventListener("click", async () => {
              const reason = window.prompt("Rejection reason:", "") || "";
              try {
                await state.api.adminApproveManualCleanup(v.verification_id, "reject", reason.trim());
                state.helpers.toast(`Rejected verification '${v.verification_id}'`);
                loadHardware();
              } catch (err) {
                state.helpers.toast(err.message, "error");
              }
            });
            tdAct.append(bApp, document.createTextNode(" "), bRej);
          } else {
            tdAct.className = "muted small";
            tdAct.textContent = v.approver_id ? `by ${String(v.approver_id).slice(0, 8)}` : "-";
          }
          tr.append(tdId, tdB, tdC, tdCyc, tdSha, tdSt, tdAct);
          mcvBody.appendChild(tr);
        });
      }
    }

    // M25.4 Golden Cleanup Baselines table (read-only safety gate view)
    const blBody = $("a-baselines-tbody");
    if (blBody) {
      blBody.textContent = "";
      state.baselines.forEach((bl) => {
        const tr = document.createElement("tr");
        const tdId = document.createElement("td");
        tdId.className = "mono small";
        tdId.textContent = bl.baseline_id;
        const tdF = document.createElement("td");
        tdF.className = "mono small";
        tdF.textContent = bl.board_family;
        const tdS = document.createElement("td");
        tdS.className = "mono small";
        tdS.textContent = bl.cleanup_strategy;
        const tdA = document.createElement("td");
        tdA.appendChild(state.helpers.makeBadge(bl.auto_cleanup_supported ? "enabled" : "disabled"));
        const tdV = document.createElement("td");
        tdV.appendChild(state.helpers.makeBadge(bl.physical_validation_status || "pending"));
        tr.append(tdId, tdF, tdS, tdA, tdV);
        blBody.appendChild(tr);
      });
    }

    // M25.4 Versioned Manual Checklists table
    const clBody = $("a-checklists-tbody");
    if (clBody) {
      clBody.textContent = "";
      state.checklists.forEach((cl) => {
        const tr = document.createElement("tr");
        const tdId = document.createElement("td");
        tdId.className = "mono small";
        tdId.textContent = cl.checklist_id;
        const tdR = document.createElement("td");
        tdR.className = "mono";
        tdR.textContent = String(cl.revision);
        const tdF = document.createElement("td");
        tdF.className = "mono small";
        tdF.textContent = cl.board_family;
        const tdT = document.createElement("td");
        tdT.textContent = cl.title;
        const tdN = document.createElement("td");
        tdN.className = "muted small";
        tdN.textContent = `${(cl.items || []).length} checks`;
        tr.append(tdId, tdR, tdF, tdT, tdN);
        clBody.appendChild(tr);
      });
    }

    // M19.1 MDP Physical Slots table (full admin visibility + Edit / Enable / Delete)
    const slotBody = $("a-slots-tbody");
    if (slotBody) {
      slotBody.textContent = "";
      if (!state.slots.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 7;
        td.className = "empty-cell";
        td.textContent = "No physical MDP slots registered. Click '+ Create Slot' or assign an unambiguous unassigned device below.";
        tr.appendChild(td);
        slotBody.appendChild(tr);
      } else {
        state.slots.forEach((s) => {
          const tr = document.createElement("tr");

          const tdId = document.createElement("td");
          const idMain = document.createElement("div");
          idMain.className = "mono";
          idMain.textContent = s.slot_id;
          const idSub = document.createElement("div");
          idSub.className = "slot-meta-sub";
          idSub.textContent = `${s.display_name || s.slot_id} · ${s.gateway_id || "-"}`;
          tdId.append(idMain, idSub);
          tr.appendChild(tdId);

          const tdCfg = document.createElement("td");
          const cfgMain = document.createElement("div");
          cfgMain.className = "mono small";
          cfgMain.textContent = s.configuration_profile;
          const cfgSub = document.createElement("div");
          cfgSub.className = "slot-meta-sub";
          const caps = (s.capabilities || []).join(", ") || "-";
          const tgts = (s.supported_targets || []).join(", ") || "-";
          cfgSub.textContent = `Targets: ${tgts} · Caps: ${caps}`;
          tdCfg.append(cfgMain, cfgSub);
          tr.appendChild(tdCfg);

          const tdIdent = document.createElement("td");
          const serEl = document.createElement("div");
          serEl.className = "mono small";
          serEl.textContent = `Serial: ${s.ftdi_serial || "(none)"}`;
          const pathEl = document.createElement("div");
          pathEl.className = "slot-meta-sub mono";
          pathEl.textContent = `USB: ${s.usb_path || "(unpinned)"}`;
          tdIdent.append(serEl, pathEl);
          tr.appendChild(tdIdent);

          const tdSeen = document.createElement("td");
          const seenPath = document.createElement("div");
          seenPath.className = "mono small";
          seenPath.textContent = s.last_seen_usb_path || "(never seen)";
          const seenBd = document.createElement("div");
          seenBd.className = "slot-meta-sub mono";
          seenBd.textContent = `Bus:Dev: ${s.last_seen_busdev || "-"}`;
          tdSeen.append(seenPath, seenBd);
          tr.appendChild(tdSeen);

          const tdMeth = document.createElement("td");
          tdMeth.className = "small";
          tdMeth.textContent = (s.supported_programming_methods || []).join(", ") || "discovery-only";
          tr.appendChild(tdMeth);

          const tdSt = document.createElement("td");
          const stack = document.createElement("div");
          stack.className = "slot-badge-stack";
          stack.appendChild(state.helpers.makeBadge(s.detected ? "online" : "offline"));
          const enBadge = document.createElement("span");
          enBadge.className = `badge ${s.enabled ? "badge-ok" : "badge-muted"}`;
          enBadge.textContent = s.enabled ? "Enabled" : "Disabled";
          const verBadge = document.createElement("span");
          verBadge.className = `badge ${s.configuration_verified ? "badge-info" : "badge-warn"}`;
          verBadge.textContent = s.configuration_verified ? "Manually Verified" : "Unverified";
          stack.append(enBadge, verBadge);
          tdSt.appendChild(stack);
          tr.appendChild(tdSt);

          const tdAct = document.createElement("td");
          const actRow = document.createElement("div");
          actRow.className = "slot-action-row";

          const btnEdit = document.createElement("button");
          btnEdit.type = "button";
          btnEdit.className = "btn btn-secondary btn-xs";
          btnEdit.textContent = "Edit";
          btnEdit.addEventListener("click", () => openSlotModal("edit", { slot: s }));

          const btnToggle = document.createElement("button");
          btnToggle.type = "button";
          btnToggle.className = "btn btn-secondary btn-xs";
          btnToggle.textContent = s.enabled ? "Disable" : "Enable";
          btnToggle.addEventListener("click", async () => {
            try {
              await state.api.adminUpdateSlot(s.slot_id, { enabled: !s.enabled });
              state.helpers.toast(`Slot '${s.slot_id}' ${s.enabled ? "disabled" : "enabled"}`);
              loadHardware();
            } catch (err) {
              state.helpers.toast(err.message, "error");
            }
          });

          const btnDel = document.createElement("button");
          btnDel.type = "button";
          btnDel.className = "btn btn-danger btn-xs";
          btnDel.textContent = "Delete";
          btnDel.addEventListener("click", async () => {
            const ok = await state.helpers.askConfirm(
              "Delete Physical Slot",
              `Delete slot '${s.slot_id}' (${s.configuration_profile}) from gateway '${s.gateway_id}'? Offline history/diagnostics for this slot will be removed.`,
              "Delete Slot"
            );
            if (!ok) return;
            try {
              await state.api.adminDeleteSlot(s.slot_id);
              state.helpers.toast(`Deleted slot '${s.slot_id}'`);
              loadHardware();
            } catch (err) {
              state.helpers.toast(err.message, "error");
            }
          });

          actRow.append(btnEdit, btnToggle, btnDel);
          tdAct.appendChild(actRow);
          tr.appendChild(tdAct);
          slotBody.appendChild(tr);
        });
      }
    }

    // M19.1 Unassigned USB devices table (safe assignment workflow)
    const AMBIGUOUS_REASONS = new Set(["duplicate_serial", "duplicate_usb_path", "missing_usb_path"]);
    const unBody = $("a-unassigned-tbody");
    if (unBody) {
      unBody.textContent = "";
      if (!state.unassignedDevices.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 6;
        td.className = "empty-cell";
        td.textContent = "No unassigned MDP USB devices detected.";
        tr.appendChild(td);
        unBody.appendChild(tr);
      } else {
        state.unassignedDevices.forEach((d) => {
          const tr = document.createElement("tr");
          [
            [d.gateway_id || "-", "mono small"],
            [d.ftdi_serial || "(empty)", "mono small"],
            [d.usb_path || "(missing)", "mono small"],
            [d.busdev_num || "-", "mono small"],
            [d.reason || "unassigned", "small"],
          ].forEach(([txt, cls]) => {
            const td = document.createElement("td");
            td.className = cls;
            td.textContent = txt;
            tr.appendChild(td);
          });
          const tdAct = document.createElement("td");
          const isAmb = AMBIGUOUS_REASONS.has(String(d.reason || ""));
          const btnAssign = document.createElement("button");
          btnAssign.type = "button";
          btnAssign.className = isAmb ? "btn btn-secondary btn-xs" : "btn btn-primary btn-xs";
          btnAssign.disabled = isAmb;
          btnAssign.textContent = isAmb ? "Ambiguous — blocked" : "Assign to Slot…";
          if (!isAmb) {
            btnAssign.addEventListener("click", () => openSlotModal("assign", { device: d }));
          }
          tdAct.appendChild(btnAssign);
          tr.appendChild(tdAct);
          unBody.appendChild(tr);
        });
      }
    }

    renderProfilesTable($("a-profiles-tbody"), state.profiles);
  }

  const SLOT_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
  const SLOT_SERIAL_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
  const SLOT_USB_PATH_RE = /^pci-[0-9a-fA-F:.]+-usb-[0-9.:-]+$/;
  const SLOT_AMBIGUOUS_REASONS = new Set(["duplicate_serial", "duplicate_usb_path", "missing_usb_path"]);

  function showSlotError(msg) {
    const el = $("slot-error");
    if (!el) return;
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  function clearSlotError() {
    const el = $("slot-error");
    if (el) el.classList.add("hidden");
  }

  function populateSlotGatewayOptions(selectedGw) {
    const sel = $("slot-gateway");
    sel.textContent = "";
    const gws = state.gateways || [];
    if (!gws.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No registered gateways available";
      sel.appendChild(opt);
      return;
    }
    gws.forEach((gw) => {
      const opt = document.createElement("option");
      opt.value = gw.gateway_id;
      opt.textContent = `${gw.gateway_id} (${gw.status || "unknown"})`;
      sel.appendChild(opt);
    });
    if (selectedGw && gws.some((g) => g.gateway_id === selectedGw)) {
      sel.value = selectedGw;
    }
  }

  function populateSlotConfigOptions(selectedCfg) {
    const sel = $("slot-config-profile");
    sel.textContent = "";
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "— Select configuration profile —";
    sel.appendChild(placeholder);
    (state.mdpConfigs || []).forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c.config_id;
      opt.textContent = `${c.display_name} (${c.programming_enabled ? "CRAM" : "discovery-only"})`;
      sel.appendChild(opt);
    });
    sel.value = selectedCfg || "";
    renderSlotConfigPreview();
  }

  function renderSlotConfigPreview() {
    const box = $("slot-config-preview");
    if (!box) return;
    const cfgId = $("slot-config-profile").value;
    const cfg = (state.mdpConfigs || []).find((c) => c.config_id === cfgId);
    if (!cfg) {
      box.textContent = "";
      box.classList.add("hidden");
      return;
    }
    box.textContent = "";
    box.className = `slot-preview-box${cfg.programming_enabled ? "" : " warn"}`;
    const title = document.createElement("div");
    title.className = "slot-preview-title";
    title.textContent = cfg.programming_enabled
      ? "Selected Configuration Profile"
      : "Discovery-Only Configuration (Programming Disabled)";
    const meta = document.createElement("div");
    meta.textContent = `Targets: ${(cfg.supported_targets || []).join(", ") || "-"} · Methods: ${(cfg.supported_programming_methods || []).join(", ") || "none"} · Caps: ${(cfg.capabilities || []).join(", ") || "-"}`;
    const jmp = document.createElement("div");
    jmp.className = "slot-meta-sub";
    jmp.textContent = `Jumper status (${cfg.jumper_verification_status || "physical_verification_required"}): ${cfg.jumper_summary || "-"}`;
    box.append(title, meta, jmp);
    if (cfg.unavailable_reason) {
      const warn = document.createElement("div");
      warn.className = "slot-meta-sub";
      warn.textContent = cfg.unavailable_reason;
      box.appendChild(warn);
    }
  }

  function syncAssignTargetFields() {
    const mode = $("slot-mode").value;
    if (mode !== "assign") {
      $("slot-assign-mode-row").classList.add("hidden");
      $("slot-existing-wrap").classList.add("hidden");
      $("slot-new-id-wrap").classList.remove("hidden");
      $("slot-id").required = true;
      return;
    }
    $("slot-assign-mode-row").classList.remove("hidden");
    const target = $("slot-assign-target").value;
    if (target === "existing") {
      $("slot-existing-wrap").classList.remove("hidden");
      $("slot-new-id-wrap").classList.add("hidden");
      $("slot-id").required = false;
      const exId = $("slot-existing-select").value;
      const exSlot = state.slots.find((s) => s.slot_id === exId);
      const dev = state.assignDevice || {};
      if (exSlot) {
        $("slot-display-name").value = exSlot.display_name || exSlot.slot_id;
        populateSlotConfigOptions(exSlot.configuration_profile);
        $("slot-orig-cfg").value = exSlot.configuration_profile || "";
        $("slot-ftdi-serial").value = dev.ftdi_serial || exSlot.ftdi_serial || "";
        $("slot-usb-path").value = dev.usb_path || exSlot.usb_path || "";
        $("slot-notes").value = exSlot.notes || "";
        $("slot-enabled").checked = Boolean(exSlot.enabled);
        $("slot-cfg-verified").checked = false;
      }
    } else {
      $("slot-existing-wrap").classList.add("hidden");
      $("slot-new-id-wrap").classList.remove("hidden");
      $("slot-id").required = true;
      const dev = state.assignDevice || {};
      $("slot-ftdi-serial").value = dev.ftdi_serial || "";
      $("slot-usb-path").value = dev.usb_path || "";
      $("slot-orig-cfg").value = "";
      populateSlotConfigOptions("");
      $("slot-display-name").value = "";
      $("slot-notes").value = "";
      $("slot-enabled").checked = true;
      $("slot-cfg-verified").checked = false;
    }
  }

  function openSlotModal(mode, opts = {}) {
    clearSlotError();
    $("slot-mode").value = mode;
    $("slot-assign-diag").classList.add("hidden");
    $("slot-assign-mode-row").classList.add("hidden");
    $("slot-existing-wrap").classList.add("hidden");
    $("slot-new-id-wrap").classList.remove("hidden");
    $("slot-id").disabled = false;
    $("slot-id").required = true;
    $("slot-gateway").disabled = false;
    state.assignDevice = null;

    if (mode === "create") {
      $("slot-modal-title").textContent = "Create Physical MDP Slot";
      $("slot-modal-desc").textContent = "Register a physical MDP slot explicitly. Never inferred from USB enumeration order.";
      $("slot-save").textContent = "Create Slot";
      $("slot-orig-id").value = "";
      $("slot-orig-cfg").value = "";
      $("slot-id").value = "";
      populateSlotGatewayOptions(state.gateways[0] ? state.gateways[0].gateway_id : "");
      $("slot-display-name").value = "";
      populateSlotConfigOptions("");
      $("slot-ftdi-serial").value = "";
      $("slot-usb-path").value = "";
      $("slot-notes").value = "";
      $("slot-enabled").checked = true;
      $("slot-cfg-verified").checked = false;
    } else if (mode === "edit" && opts.slot) {
      const s = opts.slot;
      $("slot-modal-title").textContent = `Edit Slot '${s.slot_id}'`;
      $("slot-modal-desc").textContent = "Changing configuration profile or USB identity requires the slot to be unreserved and idle.";
      $("slot-save").textContent = "Save Changes";
      $("slot-orig-id").value = s.slot_id;
      $("slot-orig-cfg").value = s.configuration_profile || "";
      $("slot-id").value = s.slot_id;
      $("slot-id").disabled = true;
      populateSlotGatewayOptions(s.gateway_id);
      $("slot-gateway").disabled = true;
      $("slot-display-name").value = s.display_name || "";
      populateSlotConfigOptions(s.configuration_profile);
      $("slot-ftdi-serial").value = s.ftdi_serial || "";
      $("slot-usb-path").value = s.usb_path || "";
      $("slot-notes").value = s.notes || "";
      $("slot-enabled").checked = Boolean(s.enabled);
      $("slot-cfg-verified").checked = Boolean(s.configuration_verified);
    } else if (mode === "assign" && opts.device) {
      const d = opts.device;
      if (SLOT_AMBIGUOUS_REASONS.has(String(d.reason || ""))) {
        state.helpers.toast("Ambiguous USB devices cannot be assigned.", "error");
        return;
      }
      state.assignDevice = d;
      $("slot-modal-title").textContent = "Assign Unassigned MDP Device";
      $("slot-modal-desc").textContent = "Explicitly select a configuration profile and verify physical jumpers before attesting.";
      $("slot-save").textContent = "Assign Device";
      $("slot-orig-id").value = "";
      $("slot-id").value = "";
      populateSlotGatewayOptions(d.gateway_id);
      $("slot-gateway").disabled = true;

      const diagGrid = $("slot-assign-diag-grid");
      diagGrid.textContent = "";
      [
        ["Gateway", d.gateway_id || "-"],
        ["FTDI Serial", d.ftdi_serial || "(empty — usb_path fallback)"],
        ["USB Path", d.usb_path || "(missing)"],
        ["Bus:Dev", d.busdev_num || "-"],
        ["Vendor / Model", `${d.vendor_string || "-"} / ${d.model_string || "-"}`],
        ["Reason", d.reason || "unassigned"],
      ].forEach(([k, v]) => {
        const cell = document.createElement("div");
        cell.className = "spec-cell";
        const ks = document.createElement("span");
        ks.textContent = k;
        const vs = document.createElement("strong");
        vs.className = "mono";
        vs.textContent = v;
        cell.append(ks, vs);
        diagGrid.appendChild(cell);
      });
      $("slot-assign-diag").classList.remove("hidden");

      const exSel = $("slot-existing-select");
      exSel.textContent = "";
      const sameGwSlots = state.slots.filter((s) => s.gateway_id === d.gateway_id);
      const exOpt = $("slot-assign-target").querySelector('option[value="existing"]');
      if (sameGwSlots.length) {
        sameGwSlots.forEach((s) => {
          const opt = document.createElement("option");
          opt.value = s.slot_id;
          opt.textContent = `${s.slot_id} — ${s.configuration_profile} (${s.ftdi_serial || s.usb_path || "unpinned"})`;
          exSel.appendChild(opt);
        });
        if (exOpt) exOpt.disabled = false;
      } else if (exOpt) {
        exOpt.disabled = true;
      }
      $("slot-assign-target").value = "new";
      syncAssignTargetFields();
    }

    $("slot-modal").classList.remove("hidden");
  }

  async function handleSlotSubmit(ev) {
    ev.preventDefault();
    clearSlotError();
    const mode = $("slot-mode").value;
    const targetMode = mode === "assign" ? $("slot-assign-target").value : mode;
    const isUpdate = targetMode === "edit" || targetMode === "existing";
    const slotId = (
      targetMode === "edit"
        ? $("slot-orig-id").value
        : (targetMode === "existing" ? $("slot-existing-select").value : $("slot-id").value)
    ).trim().toLowerCase();
    const gatewayId = $("slot-gateway").value.trim();
    const displayName = $("slot-display-name").value.trim();
    const cfgProfile = $("slot-config-profile").value.trim().toLowerCase();
    const ftdiSerial = $("slot-ftdi-serial").value.trim() || null;
    const usbPath = $("slot-usb-path").value.trim() || null;
    const notes = $("slot-notes").value.trim();
    const enabled = $("slot-enabled").checked;
    const cfgVerified = $("slot-cfg-verified").checked;

    if (!slotId || !SLOT_ID_RE.test(slotId)) {
      showSlotError("Enter a valid Slot ID (letters, numbers, hyphen, or underscore; e.g. mdp-01).");
      return;
    }
    if (!isUpdate && !gatewayId) {
      showSlotError("A registered gateway must be selected.");
      return;
    }
    if (!cfgProfile) {
      showSlotError("Explicitly select a configuration profile before saving.");
      return;
    }
    if (ftdiSerial && !SLOT_SERIAL_RE.test(ftdiSerial)) {
      showSlotError("FTDI serial format is invalid.");
      return;
    }
    if (usbPath && !SLOT_USB_PATH_RE.test(usbPath)) {
      showSlotError("USB path must look like pci-0000:00:14.0-usb-0:8.1.");
      return;
    }
    if (mode === "assign" && state.assignDevice && SLOT_AMBIGUOUS_REASONS.has(String(state.assignDevice.reason || ""))) {
      showSlotError("Ambiguous USB devices cannot be assigned.");
      return;
    }

    // Immediate client-side duplicate detection (server unique indexes remain authoritative).
    const dupSerial = ftdiSerial && state.slots.find(
      (s) => s.slot_id !== slotId && s.gateway_id === gatewayId && s.ftdi_serial && s.ftdi_serial.toLowerCase() === ftdiSerial.toLowerCase()
    );
    if (dupSerial) {
      showSlotError(`FTDI serial '${ftdiSerial}' is already assigned to slot '${dupSerial.slot_id}'.`);
      return;
    }
    const dupPath = usbPath && state.slots.find(
      (s) => s.slot_id !== slotId && s.gateway_id === gatewayId && s.usb_path && s.usb_path.toLowerCase() === usbPath.toLowerCase()
    );
    if (dupPath) {
      showSlotError(`USB path '${usbPath}' is already assigned to slot '${dupPath.slot_id}'.`);
      return;
    }

    const origCfg = ($("slot-orig-cfg").value || "").trim().toLowerCase();
    if (isUpdate && origCfg && origCfg !== cfgProfile) {
      const ok = await state.helpers.askConfirm(
        "Change Configuration Profile",
        `Change '${slotId}' from '${origCfg}' to '${cfgProfile}'? MDP Rev D has no electronic jumper sensor—confirm physical jumpers match the new profile.`,
        "Change Profile"
      );
      if (!ok) return;
    }

    const btn = $("slot-save");
    btn.disabled = true;
    try {
      if (isUpdate) {
        const res = await state.api.adminUpdateSlot(slotId, {
          display_name: displayName || undefined,
          configuration_profile: cfgProfile,
          ftdi_serial: ftdiSerial,
          usb_path: usbPath,
          notes,
          enabled,
          configuration_verified: cfgVerified,
        });
        state.helpers.toast(`Updated slot '${slotId}'${res.synced ? " (synced to gateway)" : " (saved; gateway offline)"}`);
      } else {
        const res = await state.api.adminCreateSlot({
          slot_id: slotId,
          gateway_id: gatewayId,
          display_name: displayName || undefined,
          configuration_profile: cfgProfile,
          ftdi_serial: ftdiSerial,
          usb_path: usbPath,
          notes,
          enabled,
          configuration_verified: cfgVerified,
        });
        state.helpers.toast(`Created slot '${slotId}'${res.synced ? " (synced to gateway)" : " (saved; gateway offline)"}`);
      }
      $("slot-modal").classList.add("hidden");
      loadHardware();
    } catch (err) {
      showSlotError(err.message);
    } finally {
      btn.disabled = false;
    }
  }

  function renderProfilesTable(tbody, profiles) {
    tbody.textContent = "";
    profiles.forEach((p) => {
      const tr = document.createElement("tr");
      [p.board_id, p.display_name, `${p.fpga_part}${p.family ? ` (${p.family})` : ""}`, `${p.programmer} (${p.programming_mode})`].forEach((v, i) => {
        const td = document.createElement("td");
        if (i === 0 || i === 2) td.className = "mono";
        td.textContent = v;
        tr.appendChild(td);
      });
      const tdM = document.createElement("td");
      tdM.className = "mono small";
      tdM.textContent = (p.access_modes || []).join(", ");
      tr.appendChild(tdM);
      tbody.appendChild(tr);
    });
  }

  async function loadJobs() {
    const res = await state.api.adminListJobs({
      user: $("a-job-user").value.trim(),
      board_id: $("a-job-board").value.trim(),
      status: $("a-job-status").value,
      date_from: $("a-job-from").value,
      date_to: $("a-job-to").value,
      failed_only: $("a-job-failed-only").checked ? "1" : "",
      limit: 150,
    });
    state.jobs = res.jobs || [];
    const tbody = $("a-jobs-tbody");
    tbody.textContent = "";
    if (!state.jobs.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 9;
      td.className = "empty-cell";
      td.textContent = "No programming jobs match the current filters.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    state.jobs.forEach((j) => {
      const tr = document.createElement("tr");
      tr.className = `clickable${state.selectedJob && state.selectedJob.job_id === j.job_id ? " selected" : ""}`;
      tr.addEventListener("click", () => {
        state.selectedJob = j;
        renderAdminJobDetail(j);
        loadJobs();
      });
      const tdId = document.createElement("td");
      tdId.className = "mono small";
      tdId.textContent = `${j.job_id.slice(0, 8)}…`;
      const tdU = document.createElement("td");
      tdU.className = "mono small";
      tdU.textContent = j.username || "-";
      const tdB = document.createElement("td");
      tdB.className = "mono";
      tdB.textContent = j.board_id;
      const tdF = document.createElement("td");
      tdF.className = "filename-cell";
      tdF.textContent = j.filename;
      const tdT = document.createElement("td");
      tdT.className = "mono small";
      tdT.textContent = state.helpers.fmtTime(j.created_at);
      const tdS = document.createElement("td");
      tdS.appendChild(state.helpers.makeBadge(j.status));
      const tdD = document.createElement("td");
      tdD.className = "mono small";
      tdD.textContent = state.helpers.fmtDuration(j);
      const tdRc = document.createElement("td");
      tdRc.className = "mono";
      tdRc.textContent = j.return_code == null ? "-" : String(j.return_code);
      const tdH = document.createElement("td");
      tdH.appendChild(state.helpers.makeBadge(state.helpers.fmtHwLabel(j.hardware_test_status)));
      tr.append(tdId, tdU, tdB, tdF, tdT, tdS, tdD, tdRc, tdH);
      tbody.appendChild(tr);
    });
  }

  async function renderAdminJobDetail(j) {
    $("a-job-detail-panel").classList.remove("hidden");
    $("a-job-detail-sub").textContent = `${j.job_id} · owner: ${j.username || "-"} · ${j.board_id}`;
    const meta = $("a-job-detail-meta");
    meta.textContent = "";
    [
      ["Status", String(j.status || "").toUpperCase()],
      ["Bitstream", j.filename],
      ["Duration", state.helpers.fmtDuration(j)],
      ["Return Code", j.return_code == null ? "-" : String(j.return_code)],
      ["HW Verification", state.helpers.fmtHwLabel(j.hardware_test_status)],
      ["Error", j.error_message || "-"],
    ].forEach(([k, v]) => {
      const cell = document.createElement("div");
      cell.className = "spec-cell";
      const ks = document.createElement("span");
      ks.textContent = k;
      const vs = document.createElement("strong");
      vs.textContent = v;
      cell.append(ks, vs);
      meta.appendChild(cell);
    });
    const pre = $("a-job-logs-view");
    pre.textContent = "Loading logs…";
    try {
      const logs = await state.api.getJobLogs(j.job_id);
      const lines = [`=== Events (${logs.status} / ${state.helpers.fmtHwLabel(logs.hardware_test_status)}) ===`];
      (logs.events || []).forEach((ev) => {
        lines.push(`[${state.helpers.fmtShortTime(ev.timestamp)}] ${ev.actor_type}:${ev.event} — ${ev.message}`);
      });
      if (logs.stdout) lines.push(`\n--- stdout ---\n${logs.stdout}`);
      if (logs.stderr) lines.push(`\n--- stderr ---\n${logs.stderr}`);
      if (logs.error && logs.error.code) lines.push(`\n--- error ---\n${logs.error.code}: ${logs.error.message || ""}`);
      pre.textContent = lines.join("\n");
    } catch (err) {
      pre.textContent = `Could not load logs: ${err.message}`;
    }
  }

  async function loadProjects() {
    const data = await state.api.adminListProjects();
    state.projectsData = data;
    const st = data.storage;
    $("a-st-bytes").textContent = state.helpers.fmtBytes(st.total_bytes);
    $("a-st-active").textContent = String(st.active_files);
    $("a-st-term").textContent = String(st.terminal_files);
    $("a-st-temp").textContent = String(st.temp_files);

    const pt = $("a-proj-tbody");
    pt.textContent = "";
    if (!data.projects.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 5;
      td.className = "empty-cell";
      td.textContent = "No user projects registered.";
      tr.appendChild(td);
      pt.appendChild(tr);
    } else {
      data.projects.forEach((p) => {
        const tr = document.createElement("tr");
        const lastBit = p.last_bitstream_name ? `${p.last_bitstream_name} (${state.helpers.fmtBytes(p.last_bitstream_size)})` : "-";
        [p.name, p.username, p.board_id, lastBit, state.helpers.fmtTime(p.updated_at)].forEach((v, i) => {
          const td = document.createElement("td");
          if (i === 1 || i === 2 || i === 4) td.className = "mono small";
          td.textContent = v;
          tr.appendChild(td);
        });
        pt.appendChild(tr);
      });
    }

    const at = $("a-art-tbody");
    at.textContent = "";
    if (!data.artifacts.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 8;
      td.className = "empty-cell";
      td.textContent = "No bitstream artifacts uploaded.";
      tr.appendChild(td);
      at.appendChild(tr);
    } else {
      data.artifacts.forEach((a) => {
        const tr = document.createElement("tr");
        const tdId = document.createElement("td");
        tdId.className = "mono small";
        tdId.textContent = `${a.job_id.slice(0, 8)}…`;
        const tdU = document.createElement("td");
        tdU.className = "mono small";
        tdU.textContent = a.username;
        const tdB = document.createElement("td");
        tdB.className = "mono small";
        tdB.textContent = a.board_id;
        const tdF = document.createElement("td");
        tdF.className = "filename-cell";
        tdF.textContent = a.filename;
        const tdSz = document.createElement("td");
        tdSz.className = "mono small";
        tdSz.textContent = state.helpers.fmtBytes(a.size_bytes);
        const tdSha = document.createElement("td");
        tdSha.className = "mono small";
        tdSha.title = a.sha256;
        tdSha.textContent = `${String(a.sha256).slice(0, 12)}…`;
        const tdT = document.createElement("td");
        tdT.className = "mono small";
        tdT.textContent = state.helpers.fmtTime(a.created_at);
        const tdSt = document.createElement("td");
        const purged = Boolean(a.bitstream_purged_at);
        tdSt.appendChild(state.helpers.makeBadge(purged ? "Purged" : "Stored", purged ? "badge-muted" : "badge-pass"));
        tr.append(tdId, tdU, tdB, tdF, tdSz, tdSha, tdT, tdSt);
        at.appendChild(tr);
      });
    }
  }

  async function loadAnalytics() {
    const data = await state.api.adminAnalytics();
    state.dashboard = data;
    $("a-an-daily").textContent = String(data.jobs.daily);
    $("a-an-weekly").textContent = String(data.jobs.weekly);
    $("a-an-monthly").textContent = String(data.jobs.monthly);
    $("a-an-avg-res").textContent = fmtSec(data.avg_reservation_duration_seconds);
    $("a-an-avg-prog").textContent = fmtMs(data.avg_programming_duration_ms);
    renderBarChartSvg(
      $("a-an-chart-reg"),
      data.trends.days,
      [{ name: "Registrations", values: data.trends.registrations, color: "#1769AA" }],
      { label: "Registrations over 14 days" }
    );
    renderRatioSvg($("a-an-chart-ratio"), data.jobs.succeeded, data.jobs.failed, data.jobs.cancelled);
    renderUtilizationBars($("a-an-util"), data.board_utilization);
  }

  async function loadAudit() {
    const res = await state.api.adminListAudit({
      outcome: $("a-audit-outcome").value,
      action: $("a-audit-action").value.trim(),
      limit: 200,
    });
    state.audit = res.audit_log || [];
    renderAuditRows();
  }

  function renderAuditRows() {
    const tbody = $("a-audit-tbody");
    tbody.textContent = "";
    const q = $("a-audit-search").value.trim().toLowerCase();
    const rows = state.audit.filter((l) => {
      if (!q) return true;
      return `${l.actor_type} ${l.actor_id} ${l.action} ${l.resource_type || ""} ${l.resource_id || ""} ${l.details ? JSON.stringify(l.details) : ""}`
        .toLowerCase()
        .includes(q);
    });
    if (!rows.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = "No audit entries match the current filter.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    rows.forEach((l) => {
      const tr = document.createElement("tr");
      const tdTs = document.createElement("td");
      tdTs.className = "mono small";
      tdTs.textContent = state.helpers.fmtTime(l.timestamp);
      const tdAct = document.createElement("td");
      tdAct.className = "mono small";
      tdAct.textContent = `${l.actor_type}:${String(l.actor_id).slice(0, 12)}`;
      const tdA = document.createElement("td");
      tdA.textContent = l.action;
      const tdRes = document.createElement("td");
      tdRes.className = "mono small";
      tdRes.textContent = l.resource_type ? `${l.resource_type}/${String(l.resource_id || "").slice(0, 8)}` : "-";
      const tdOut = document.createElement("td");
      tdOut.appendChild(state.helpers.makeBadge(l.outcome));
      const tdDet = document.createElement("td");
      tdDet.className = "mono small";
      tdDet.textContent = l.details ? JSON.stringify(l.details) : "-";
      tr.append(tdTs, tdAct, tdA, tdRes, tdOut, tdDet);
      tbody.appendChild(tr);
    });
  }

  async function loadSettings() {
    const res = await state.api.adminGetSettings();
    const s = res.settings;
    state.settings = s;
    $("set-min-ttl").value = String(s.min_reservation_ttl_seconds);
    $("set-max-ttl").value = String(s.max_reservation_ttl_seconds);
    $("set-max-res").value = String(s.max_concurrent_reservations_per_user);
    $("set-reg-policy").value = s.registration_policy;
    $("set-ret-hours").value = String(s.bitstream_retention_hours);
    $("set-max-mib").value = String(s.bitstream_max_mib);
    $("set-maint-mode").checked = Boolean(s.maintenance_mode);
    renderProfilesTable($("a-set-profiles-tbody"), res.board_profiles || []);
  }

  async function loadCurrentView() {
    if (!state.active) return;
    try {
      if (state.view === "dashboard") await loadDashboard();
      else if (state.view === "users") await loadUsers();
      else if (state.view === "reservations") await loadReservations();
      else if (state.view === "hardware") await loadHardware();
      else if (state.view === "jobs") await loadJobs();
      else if (state.view === "projects") await loadProjects();
      else if (state.view === "analytics") await loadAnalytics();
      else if (state.view === "audit") await loadAudit();
      else if (state.view === "settings") await loadSettings();
      $("a-conn-text").textContent = "Connected";
      $("a-conn-dot").className = "status-dot ok";
    } catch (err) {
      if (err.status === 401 || err.status === 403) {
        state.helpers.toast(err.message, "error");
        state.onLogout();
        return;
      }
      $("a-conn-text").textContent = "Error";
      $("a-conn-dot").className = "status-dot bad";
      state.helpers.toast(err.message, "error");
    }
  }

  function bindOnce() {
    if (state.initialized) return;
    state.initialized = true;

    document.querySelectorAll("[data-admin-view]").forEach((btn) => {
      btn.addEventListener("click", () => setActiveView(btn.dataset.adminView));
    });
    document.querySelectorAll("[data-admin-goto]").forEach((btn) => {
      btn.addEventListener("click", () => setActiveView(btn.dataset.adminGoto));
    });
    $("a-btn-logout").addEventListener("click", () => state.onLogout && state.onLogout());
    $("a-btn-refresh").addEventListener("click", async () => {
      const btn = $("a-btn-refresh");
      btn.classList.add("is-spinning");
      try {
        await loadCurrentView();
      } finally {
        setTimeout(() => btn.classList.remove("is-spinning"), 420);
      }
    });

    $("a-user-apply").addEventListener("click", () => loadUsers());
    $("a-user-search").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") loadUsers();
    });
    $("a-user-status").addEventListener("change", () => loadUsers());
    $("a-user-role").addEventListener("change", () => loadUsers());
    $("adm-u-close").addEventListener("click", () => $("admin-user-modal").classList.add("hidden"));
    $("admin-user-modal").addEventListener("click", (ev) => {
      if (ev.target === $("admin-user-modal")) $("admin-user-modal").classList.add("hidden");
    });

    $("a-res-apply").addEventListener("click", () => loadReservations());
    $("a-res-status").addEventListener("change", () => loadReservations());

    $("a-job-apply").addEventListener("click", () => loadJobs());
    $("a-job-failed-only").addEventListener("change", () => loadJobs());
    $("a-job-detail-close").addEventListener("click", () => {
      state.selectedJob = null;
      $("a-job-detail-panel").classList.add("hidden");
      loadJobs();
    });

    $("maint-cancel").addEventListener("click", () => $("maint-modal").classList.add("hidden"));
    $("maint-modal").addEventListener("click", (ev) => {
      if (ev.target === $("maint-modal")) $("maint-modal").classList.add("hidden");
    });

    const createSlotBtn = $("a-btn-create-slot");
    if (createSlotBtn) createSlotBtn.addEventListener("click", () => openSlotModal("create"));
    $("slot-cancel").addEventListener("click", () => $("slot-modal").classList.add("hidden"));
    $("slot-modal").addEventListener("click", (ev) => {
      if (ev.target === $("slot-modal")) $("slot-modal").classList.add("hidden");
    });
    $("slot-assign-target").addEventListener("change", () => syncAssignTargetFields());
    $("slot-existing-select").addEventListener("change", () => syncAssignTargetFields());
    $("slot-config-profile").addEventListener("change", () => {
      renderSlotConfigPreview();
      // Always reset manual physical verification when configuration profile changes.
      $("slot-cfg-verified").checked = false;
    });
    $("slot-form").addEventListener("submit", handleSlotSubmit);
    $("maint-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      $("maint-error").classList.add("hidden");
      const bid = $("maint-board-id").value;
      const note = $("maint-note").value.trim();
      try {
        await state.api.adminSetBoardMaintenance(bid, true, note);
        $("maint-modal").classList.add("hidden");
        state.helpers.toast(`Marked '${bid}' under maintenance`);
        loadHardware();
        loadDashboard();
      } catch (err) {
        $("maint-error").textContent = err.message;
        $("maint-error").classList.remove("hidden");
      }
    });

    document.querySelectorAll("[data-csv-export]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const kind = btn.dataset.csvExport;
        btn.disabled = true;
        try {
          await state.api.adminDownloadCsv(kind);
          state.helpers.toast(`Exported fpga-nexus-${kind}.csv`);
        } catch (err) {
          state.helpers.toast(err.message, "error");
        } finally {
          btn.disabled = false;
        }
      });
    });

    $("a-btn-refresh-audit").addEventListener("click", () => loadAudit());
    $("a-audit-outcome").addEventListener("change", () => loadAudit());
    $("a-audit-action").addEventListener("input", () => loadAudit());
    $("a-audit-search").addEventListener("input", () => renderAuditRows());

    $("a-settings-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const errEl = $("a-settings-error");
      errEl.classList.add("hidden");
      const btn = $("a-btn-save-settings");
      btn.disabled = true;
      try {
        const patch = {
          min_reservation_ttl_seconds: parseInt($("set-min-ttl").value, 10),
          max_reservation_ttl_seconds: parseInt($("set-max-ttl").value, 10),
          max_concurrent_reservations_per_user: parseInt($("set-max-res").value, 10),
          registration_policy: $("set-reg-policy").value,
          bitstream_retention_hours: parseFloat($("set-ret-hours").value),
          bitstream_max_mib: parseInt($("set-max-mib").value, 10),
          maintenance_mode: $("set-maint-mode").checked,
        };
        await state.api.adminUpdateSettings(patch);
        state.helpers.toast("Platform settings saved and applied.");
        loadSettings();
      } catch (err) {
        errEl.textContent = err.message;
        errEl.classList.remove("hidden");
      } finally {
        btn.disabled = false;
      }
    });
  }

  function start(user, api, helpers, onLogout) {
    bindOnce();
    state.active = true;
    state.user = user;
    state.api = api;
    state.helpers = helpers;
    state.onLogout = onLogout;
    $("a-display-name").textContent = user.full_name || user.username;
    $("a-avatar").textContent = (user.username || "A")[0].toUpperCase();
    $("auth-view").classList.add("hidden");
    $("user-portal").classList.add("hidden");
    $("admin-portal").classList.remove("hidden");
    const saved = sessionStorage.getItem(ADMIN_VIEW_KEY) || "dashboard";
    setActiveView(saved);
    if (saved !== "dashboard") {
      state.api.adminDashboard().then((d) => {
        if (!state.active) return;
        state.dashboard = d;
        state.gateways = d.gateways || [];
        const pendBadge = $("a-nav-pending-count");
        if (pendBadge && d.users) {
          pendBadge.textContent = String(d.users.pending);
          pendBadge.className = `nav-count ${d.users.pending > 0 ? "warn" : "hidden"}`;
        }
        setTopStatus();
      }).catch(() => {});
    }
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(() => {
      if (state.active && (state.view === "dashboard" || state.view === "hardware")) {
        loadCurrentView();
      }
    }, 5000);
  }

  function stop() {
    state.active = false;
    state.selectedJob = null;
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    $("admin-portal").classList.add("hidden");
    $("admin-user-modal").classList.add("hidden");
    $("maint-modal").classList.add("hidden");
    $("slot-modal").classList.add("hidden");
    $("a-job-detail-panel").classList.add("hidden");
  }

  window.NexusAdminPortal = { start, stop };
})();
