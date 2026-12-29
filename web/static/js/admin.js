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
    const [bRes, pRes] = await Promise.all([
      state.api.adminListBoards(),
      state.api.listBoardProfiles(),
    ]);
    state.boards = bRes.boards || [];
    state.gateways = bRes.gateways || [];
    state.profiles = pRes.board_profiles || [];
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
        addSpec("Last Scan", b.last_scan_at ? state.helpers.fmtTime(b.last_scan_at) : "Never scanned");
        addSpec("Reservation", b.reservation ? `${b.reservation.username} (exp ${state.helpers.fmtShortTime(b.reservation.expires_at)})` : "Unreserved");

        const reason = document.createElement("p");
        const isMaint = Boolean(b.maintenance_mode);
        const blocked = ["offline", "unavailable", "unknown"].includes(b.availability);
        reason.className = `board-reason${isMaint ? " maint-note" : blocked ? " blocked" : ""}`;
        reason.textContent = isMaint
          ? `Maintenance: ${b.maintenance_note || "Scheduled maintenance"}`
          : (b.error_state ? `Error: ${b.error_state}` : (b.status_reason || ""));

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

    renderProfilesTable($("a-profiles-tbody"), state.profiles);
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
    $("a-job-detail-panel").classList.add("hidden");
  }

  window.NexusAdminPortal = { start, stop };
})();
