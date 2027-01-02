/* FPGA Nexus — Common Auth Router & User Portal Controller */
(function () {
  "use strict";

  const USER_VIEW_KEY = "fpga_nexus_user_view";
  const LAST_JOB_KEY_PREFIX = "fpga_nexus_last_job_";
  const api = new window.NexusAPI();

  const state = {
    authMode: "login",
    user: null,
    policy: null,
    view: "dashboard",
    boards: [],
    profiles: [],
    projects: [],
    jobs: [],
    // Create-project multi-file queue (transient pre-upload only; permanent storage is server-side)
    queuedCreateFiles: [],
    // Selected project in My Projects -> Bitstream Files section
    activeProjectId: null,
    activeProjectArtifacts: [],
    // Upload & Program 5-step selection state
    uploadArtifactsProjectId: null,
    uploadArtifacts: [],
    selectedArtifactId: "",
    isLoadingUploadArtifacts: false,
    isUploadingProjectFiles: false,
    // Job & submission tracking
    selectedJob: null,
    lastSubmittedJobId: null,
    failedAttempt: null,
    pendingSubmission: null,
    uploadLogsJobId: null,
    uploadLogsSig: null,
    uploadLogsReqSeq: 0,
    detailLogsJobId: null,
    detailLogsSig: null,
    detailLogsReqSeq: 0,
    pollError: "",
    isSubmittingJob: false,
    jobFilter: "all",
    jobSearch: "",
    projectSearch: "",
    pollTimer: null,
    countdownTimer: null,
    heartbeatTimer: null,
    confirmResolve: null,
  };

  const VIEW_META = {
    dashboard: ["Dashboard", "Your reservations, FPGA boards, projects, and programming activity"],
    boards: ["Explore Boards", "Physically connected lab FPGA boards ready for reservation"],
    projects: ["My Projects", "Create projects and manage your persistent bitstream library"],
    upload: ["Upload & Program", "Select a board, project, and saved bitstream to program"],
    jobs: ["My Jobs", "Track your programming job status, logs, and hardware verification"],
    account: ["My Account", "Profile details, account status, and password management"],
  };

  const $ = (id) => document.getElementById(id);

  function toast(msg, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind === "error" ? "error" : kind === "warn" ? "warn" : ""}`.trim();
    el.textContent = String(msg || "");
    $("toast-container").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function askConfirm(title, message, okLabel = "Confirm") {
    return new Promise((resolve) => {
      state.confirmResolve = resolve;
      $("confirm-title").textContent = title;
      $("confirm-message").textContent = message;
      $("confirm-ok").textContent = okLabel;
      $("confirm-modal").classList.remove("hidden");
      $("confirm-cancel").focus();
    });
  }

  function closeConfirm(accepted) {
    $("confirm-modal").classList.add("hidden");
    const r = state.confirmResolve;
    state.confirmResolve = null;
    if (r) r(Boolean(accepted));
  }

  async function copyText(label, value) {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      toast(`Copied ${label}`);
    } catch (_) {
      toast(`Could not copy ${label}`, "warn");
    }
  }

  function fmtBytes(n) {
    if (n == null || !Number.isFinite(Number(n))) return "-";
    const v = Number(n);
    if (v < 1024) return `${v} B`;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KiB`;
    return `${(v / (1024 * 1024)).toFixed(2)} MiB`;
  }

  function fmtTime(iso) {
    if (!iso) return "-";
    try {
      return new Date(iso).toLocaleString([], {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      });
    } catch (_) {
      return String(iso);
    }
  }

  function fmtShortTime(iso) {
    if (!iso) return "-";
    try {
      return new Date(iso).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      });
    } catch (_) {
      return String(iso);
    }
  }

  function fmtDuration(job) {
    const ms = job && job.result && job.result.duration_ms;
    if (typeof ms === "number" && Number.isFinite(ms) && ms >= 0) {
      return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;
    }
    if (job && job.created_at && job.finished_at) {
      const diff = new Date(job.finished_at).getTime() - new Date(job.created_at).getTime();
      if (Number.isFinite(diff) && diff >= 0) {
        return diff < 1000 ? `${Math.round(diff)} ms` : `${(diff / 1000).toFixed(2)} s`;
      }
    }
    return "-";
  }

  function fmtHwLabel(raw) {
    const s = String(raw || "not_run").toLowerCase();
    if (s === "passed_user_visual_confirmation") return "Passed";
    if (s === "hardware_test_failed") return "Failed";
    if (s === "requires_user_confirmation") return "Pending Check";
    if (s === "not_run") return "Not Run";
    return raw;
  }

  function fmtFileType(raw) {
    if (String(raw || "").toLowerCase() === "bitstream") return "Xilinx Bitstream (.bit)";
    return String(raw || "Unknown");
  }

  function fmtCountdown(iso) {
    const ms = new Date(iso).getTime() - Date.now();
    if (!Number.isFinite(ms) || ms <= 0) return { text: "expired", cls: "critical" };
    const totalSec = Math.floor(ms / 1000);
    const m = Math.floor(totalSec / 60);
    const s = totalSec % 60;
    const text = m >= 60
      ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`
      : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    const cls = totalSec < 60 ? "critical" : totalSec < 300 ? "soon" : "";
    return { text, cls };
  }

  function updateCountdowns() {
    document.querySelectorAll("[data-countdown-exp]").forEach((el) => {
      const info = fmtCountdown(el.dataset.countdownExp);
      el.textContent = info.text;
      el.className = `countdown-pill ${info.cls}`.trim();
    });
  }

  function badgeClassFor(val) {
    const v = String(val || "").toLowerCase();
    if (["available", "programmed", "cleaned", "online", "operational", "active", "connected", "ok", "passed", "passed_user_visual_confirmation", "verified", "detected", "stored", "ready"].includes(v)) {
      return "badge-pass";
    }
    if (["reserved", "busy", "queued", "dispatched", "acknowledged", "validating", "programming", "waiting for job", "cleaning", "verifying clean", "verifying_clean", "release_requested", "cleanup required", "pending", "pending check", "requires_user_confirmation", "maintenance", "interrupted"].includes(v)) {
      return "badge-warn";
    }
    if (["failed", "fault", "quarantined", "cleanup_failed", "not_supported", "unavailable", "not available", "offline", "not detected", "not_detected", "missing", "disconnected", "suspended", "denied", "error", "hardware_test_failed", "cancelled", "invalid"].includes(v)) {
      return "badge-danger";
    }
    return "badge-muted";
  }

  function boardDisplayStatus(b) {
    if (b.display_status === "RECONCILING" || b.reconciliation_state === "pending") {
      return "RECONCILING";
    }
    if (b.display_status === "QUARANTINED" || b.cleanup_state === "quarantined" || b.cleanup_state === "cleanup_failed") {
      return "QUARANTINED";
    }
    if (b.display_status === "WAITING FOR JOB") return "WAITING FOR JOB";
    if (b.cleanup_state === "verifying_clean") return "VERIFYING CLEAN";
    if (b.availability === "cleaning" || b.cleanup_state === "release_requested" || b.cleanup_state === "cleaning") {
      return "CLEANING";
    }
    if (b.recovery_blocked || b.display_status === "CLEANUP REQUIRED") return "CLEANUP REQUIRED";
    if (b.availability === "maintenance") return "MAINTENANCE";
    if (b.availability === "offline" || b.availability === "unavailable") {
      return b.display_status === "FAULT" ? "FAULT" : "NOT AVAILABLE";
    }
    return b.display_status || String(b.availability || "").toUpperCase();
  }

  function isBoardMine(b) {
    return Boolean(b && b.reservation && (b.reservation.is_mine || b.reservation.user_id === state.user.user_id));
  }

  function isBoardReady(b) {
    return Boolean(b && b.detected && b.gateway_status === "online" && b.availability !== "maintenance");
  }

  function makeBadge(text, cls) {
    const span = document.createElement("span");
    span.className = `badge ${cls || badgeClassFor(text)}`;
    span.textContent = String(text || "");
    return span;
  }

  function makeEmptyState(title, copy, btnLabel = "", gotoView = "") {
    const box = document.createElement("div");
    box.className = "empty-state";
    const t = document.createElement("div");
    t.className = "empty-state-title";
    t.textContent = title;
    const p = document.createElement("p");
    p.className = "empty-state-copy";
    p.textContent = copy;
    box.append(t, p);
    if (btnLabel && gotoView) {
      const btn = document.createElement("button");
      btn.className = "btn btn-secondary btn-xs";
      btn.type = "button";
      btn.textContent = btnLabel;
      btn.addEventListener("click", () => setUserView(gotoView));
      box.appendChild(btn);
    }
    return box;
  }

  const sharedHelpers = {
    toast,
    askConfirm,
    fmtBytes,
    fmtTime,
    fmtShortTime,
    fmtDuration,
    fmtHwLabel,
    badgeClassFor,
    boardDisplayStatus,
    makeBadge,
    makeEmptyState,
  };

  function updatePasswordStrength(pw) {
    let score = 0;
    if (pw.length >= 8) score += 1;
    if (pw.length >= 12) score += 1;
    if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) score += 1;
    if (/\d/.test(pw)) score += 1;
    if (/[^A-Za-z0-9]/.test(pw)) score += 1;
    const widths = ["0%", "25%", "45%", "65%", "85%", "100%"];
    const colors = ["#64748B", "#DC5050", "#D99019", "#CA8A04", "#15966B", "#1769AA"];
    const labels = [
      "Enter at least 8 characters",
      "Weak — add length and variety",
      "Fair — add digits or symbols",
      "Good",
      "Strong",
      "Very strong",
    ];
    $("pw-bar-fill").style.width = widths[score];
    $("pw-bar-fill").style.background = colors[score];
    $("pw-strength-label").textContent = labels[score];
  }

  function showAuth() {
    stopPolling();
    if (window.NexusAdminPortal) window.NexusAdminPortal.stop();
    $("user-portal").classList.add("hidden");
    $("admin-portal").classList.add("hidden");
    $("auth-view").classList.remove("hidden");
  }

  function lastJobKey() {
    return state.user && state.user.user_id ? `${LAST_JOB_KEY_PREFIX}${state.user.user_id}` : "";
  }

  function saveLastSubmittedJobId(jobId) {
    state.lastSubmittedJobId = jobId || null;
    const k = lastJobKey();
    if (!k) return;
    if (jobId) sessionStorage.setItem(k, String(jobId));
    else sessionStorage.removeItem(k);
  }

  function loadLastSubmittedJobId() {
    const k = lastJobKey();
    if (!k) return null;
    return sessionStorage.getItem(k) || null;
  }

  function routeAuthenticated(user, policy = null) {
    state.user = user;
    state.policy = policy;
    state.failedAttempt = null;
    state.pendingSubmission = null;
    state.uploadLogsJobId = null;
    state.uploadLogsSig = null;
    state.detailLogsJobId = null;
    state.detailLogsSig = null;
    state.pollError = "";
    state.queuedCreateFiles = [];
    state.activeProjectId = null;
    state.activeProjectArtifacts = [];
    state.uploadArtifactsProjectId = null;
    state.uploadArtifacts = [];
    state.selectedArtifactId = "";
    $("auth-view").classList.add("hidden");
    if (user.role === "admin" && window.NexusAdminPortal) {
      stopPolling();
      $("user-portal").classList.add("hidden");
      window.NexusAdminPortal.start(user, api, sharedHelpers, handleLogout);
      return;
    }
    if (window.NexusAdminPortal) window.NexusAdminPortal.stop();
    $("admin-portal").classList.add("hidden");
    $("user-portal").classList.remove("hidden");
    state.lastSubmittedJobId = loadLastSubmittedJobId();
    $("u-display-name").textContent = user.full_name || user.username;
    $("u-display-role").textContent = user.role;
    $("u-avatar").textContent = (user.username || "U")[0].toUpperCase();
    renderAccount();
    renderQueuedCreateFiles();
    setUserView(sessionStorage.getItem(USER_VIEW_KEY) || "dashboard");
    refreshUserAll();
    startPolling();
  }

  function setUserView(view) {
    const target = VIEW_META[view] ? view : "dashboard";
    state.view = target;
    sessionStorage.setItem(USER_VIEW_KEY, target);
    document.querySelectorAll("[data-user-view]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.userView === target);
    });
    document.querySelectorAll("#user-portal .view-section").forEach((sec) => {
      sec.classList.toggle("hidden", sec.id !== `u-view-${target}`);
    });
    const meta = VIEW_META[target];
    $("u-page-title").textContent = meta[0];
    $("u-page-subtitle").textContent = meta[1];
    if (target === "account") renderAccount();
    if (target === "upload") {
      const pid = $("upload-project").value;
      if (pid) loadUploadArtifacts(pid);
      else renderUploadArtifacts();
      renderLastSubmission();
    }
    if (target === "projects" && state.activeProjectId) {
      openProjectFiles(state.activeProjectId, false);
    }
  }

  async function refreshUserAll() {
    if (!state.user || state.user.role === "admin") return;
    try {
      const [bRes, pRes, prRes, jRes, polRes] = await Promise.all([
        api.listBoards(),
        api.listBoardProfiles(),
        api.listProjects(),
        api.listJobs(),
        api.getPolicy().catch(() => null),
      ]);
      state.boards = bRes.boards || [];
      state.profiles = pRes.board_profiles || [];
      state.projects = prRes.projects || [];
      state.jobs = jRes.jobs || [];
      state.pollError = "";
      if (polRes && polRes.policy) state.policy = polRes.policy;
      if (state.selectedJob) {
        const updated = state.jobs.find((j) => j.job_id === state.selectedJob.job_id);
        if (updated) {
          state.selectedJob = updated;
          renderJobDetail(updated);
        }
      }
      if (state.activeProjectId && !state.projects.some((p) => p.project_id === state.activeProjectId)) {
        state.activeProjectId = null;
        state.activeProjectArtifacts = [];
      }
      if (state.lastSubmittedJobId && !state.jobs.some((j) => j.job_id === state.lastSubmittedJobId)) {
        saveLastSubmittedJobId(null);
      }
      if (!state.lastSubmittedJobId && state.jobs.length > 0) {
        saveLastSubmittedJobId(state.jobs[0].job_id);
      }
      $("u-conn-text").textContent = "Connected";
      $("u-conn-dot").className = "status-dot ok";
      renderUserAll();
      if (state.view === "upload" && $("upload-project").value && state.uploadArtifactsProjectId !== $("upload-project").value) {
        loadUploadArtifacts($("upload-project").value);
      }
    } catch (err) {
      if (err.status === 401 || err.status === 403) {
        api.setToken(null);
        state.user = null;
        showAuth();
        toast(err.message, "error");
        return;
      }
      state.pollError = err.message || "Network interruption while refreshing job status.";
      $("u-conn-text").textContent = "Error";
      $("u-conn-dot").className = "status-dot bad";
      renderLastSubmission();
      toast(err.message, "error");
    }
  }

  function startPolling() {
    stopPolling();
    state.pollTimer = setInterval(() => {
      const hasActiveJob = state.jobs.some((j) =>
        ["queued", "dispatched", "validating", "programming"].includes(j.status)
      );
      const pollBadge = $("job-poll-badge");
      if (pollBadge) {
        pollBadge.textContent = hasActiveJob ? "Auto-poll: Live (2s)" : "Auto-poll: Idle";
        pollBadge.className = `badge ${hasActiveJob ? "badge-info" : "badge-muted"}`;
      }
      if (hasActiveJob || state.view === "boards" || state.view === "dashboard" || state.view === "upload") {
        refreshUserAll();
      }
    }, 2000);
    state.countdownTimer = setInterval(updateCountdowns, 1000);
    state.heartbeatTimer = setInterval(() => {
      if (!state.user || !api.token) {
        stopPolling();
        return;
      }
      if (!state.boards.some((b) => isBoardMine(b))) return;
      api.sessionHeartbeat().catch((err) => {
        if (err && (err.status === 401 || err.status === 403)) {
          api.setToken(null);
          state.user = null;
          showAuth();
          toast(err.message || "Session expired.", "error");
        }
      });
    }, 60000);
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    if (state.countdownTimer) {
      clearInterval(state.countdownTimer);
      state.countdownTimer = null;
    }
    if (state.heartbeatTimer) {
      clearInterval(state.heartbeatTimer);
      state.heartbeatTimer = null;
    }
  }

  function setStage(id, text, cls) {
    const el = $(id);
    if (!el) return;
    el.textContent = text;
    el.className = `badge ${cls}`;
  }

  function resetPipeline() {
    ["stage-1", "stage-2", "stage-3", "stage-4", "stage-5", "stage-6"].forEach((id) => {
      setStage(id, "Pending", "badge-muted");
    });
    const note = $("pipeline-note");
    if (note) note.textContent = "Select a reserved board, project, and saved bitstream file to program.";
    const btn = $("btn-inspect-last-job");
    if (btn) btn.classList.add("hidden");
  }

  function syncPipelineFromJob(job) {
    if (!job) return;
    const st = String(job.status || "").toLowerCase();
    setStage("stage-1", "Verified", "badge-pass");
    setStage("stage-2", "Verified", "badge-pass");
    setStage("stage-3", "Passed", "badge-pass");
    const note = $("pipeline-note");
    const btn = $("btn-inspect-last-job");
    if (btn) btn.classList.remove("hidden");

    if (st === "queued") {
      setStage("stage-4", "Awaiting", "badge-warn");
      setStage("stage-5", "Pending", "badge-muted");
      setStage("stage-6", "Pending", "badge-muted");
      if (note) note.textContent = `Job ${job.job_id.slice(0, 8)}… queued; waiting for lab gateway pickup.`;
    } else if (st === "dispatched") {
      setStage("stage-4", "Awaiting", "badge-warn");
      setStage("stage-5", "Pending", "badge-muted");
      setStage("stage-6", "Pending", "badge-muted");
      if (note) note.textContent = `Job ${job.job_id.slice(0, 8)}… dispatched; awaiting hardware validation.`;
    } else if (st === "validating") {
      setStage("stage-4", "Checking…", "badge-info");
      setStage("stage-5", "Pending", "badge-muted");
      setStage("stage-6", "Pending", "badge-muted");
      if (note) note.textContent = "Validating bitstream integrity and target hardware readiness.";
    } else if (st === "programming") {
      setStage("stage-4", "Passed", "badge-pass");
      setStage("stage-5", "Running…", "badge-info");
      setStage("stage-6", "Pending", "badge-muted");
      if (note) note.textContent = "Programming FPGA hardware now.";
    } else if (st === "programmed") {
      setStage("stage-4", "Passed", "badge-pass");
      setStage("stage-5", "Succeeded", "badge-pass");
      setStage("stage-6", "Reported", "badge-pass");
      if (note) note.textContent = `Job ${job.job_id.slice(0, 8)}… completed cleanly (exit code 0). Open logs to verify hardware behavior.`;
    } else if (st === "failed") {
      setStage("stage-4", job.return_code == null ? "Failed" : "Passed", job.return_code == null ? "badge-danger" : "badge-pass");
      setStage("stage-5", job.return_code == null ? "Skipped" : "Failed", job.return_code == null ? "badge-muted" : "badge-danger");
      setStage("stage-6", "Reported", "badge-danger");
      if (note) note.textContent = `Job ${job.job_id.slice(0, 8)}… failed${job.error_message ? `: ${job.error_message}` : "."}`;
    } else if (st === "cancelled") {
      setStage("stage-4", "Cancelled", "badge-muted");
      setStage("stage-5", "Skipped", "badge-muted");
      setStage("stage-6", "Cancelled", "badge-muted");
      if (note) note.textContent = `Job ${job.job_id.slice(0, 8)}… was cancelled before programming.`;
    }
  }

  function renderUserAll() {
    const maint = Boolean(state.policy && state.policy.maintenance_mode);
    $("u-maint-banner").classList.toggle("hidden", !maint);
    syncReserveTtlOptions();
    renderUserDashboard();
    renderUserBoards();
    renderSelectOptions();
    renderUploadBanner();
    renderUploadArtifacts();
    renderProjects();
    renderProjectFilesPanel();
    renderJobs();
    renderLastSubmission();
    updateCountdowns();
  }

  function renderLastSubmission() {
    const card = $("last-submission-card");
    const badge = $("last-sub-badge");
    const idEl = $("last-sub-id");
    const boardEl = $("last-sub-board");
    const fileEl = $("last-sub-file");
    const timeEl = $("last-sub-time");
    const alertEl = $("last-sub-alert");
    const dismissBtn = $("btn-dismiss-failed-attempt");
    const inspectBtn = $("btn-inspect-last-job");
    if (!card) return;

    if (state.failedAttempt) {
      const f = state.failedAttempt;
      const isNet = f.status === 0;
      card.classList.remove("hidden");
      card.className = `last-sub-card ${isNet ? "status-interrupted" : "status-failed"}`;
      badge.textContent = isNet ? "NETWORK ERROR" : "FAILED";
      badge.className = `badge ${isNet ? "badge-warn" : "badge-danger"}`;
      idEl.textContent = "Not created";
      idEl.title = "";
      boardEl.textContent = f.board_id || "-";
      fileEl.textContent = f.filename || "-";
      timeEl.textContent = fmtTime(f.timestamp);
      alertEl.textContent = isNet
        ? `Submission interrupted: ${f.message}. Check My Jobs before retrying.`
        : `Submission rejected: ${f.message}`;
      alertEl.className = `inline-alert mt-8${isNet ? " warn" : ""}`;
      dismissBtn.classList.remove("hidden");
      inspectBtn.classList.toggle("hidden", !state.lastSubmittedJobId);
      setStage("stage-1", "Verified", "badge-pass");
      setStage("stage-2", "Verified", "badge-pass");
      setStage("stage-3", isNet ? "Interrupted" : "Failed", isNet ? "badge-warn" : "badge-danger");
      setStage("stage-4", "Pending", "badge-muted");
      setStage("stage-5", "Pending", "badge-muted");
      setStage("stage-6", isNet ? "Unconfirmed" : "Failed", isNet ? "badge-muted" : "badge-danger");
      renderUploadLiveJob();
      return;
    }

    dismissBtn.classList.add("hidden");
    const tracked = state.lastSubmittedJobId
      ? state.jobs.find((j) => j.job_id === state.lastSubmittedJobId)
      : state.jobs[0] || null;
    if (!tracked) {
      card.classList.add("hidden");
      inspectBtn.classList.add("hidden");
      if (!state.isSubmittingJob) {
        resetPipeline();
      }
      renderUploadLiveJob();
      return;
    }

    const st = String(tracked.status || "").toLowerCase();
    const stCls = st === "programmed" ? "status-programmed"
      : st === "failed" ? "status-failed"
      : ["queued", "dispatched", "validating", "programming"].includes(st) ? "status-active"
      : "";
    card.classList.remove("hidden");
    card.className = `last-sub-card ${state.pollError ? "status-interrupted" : stCls}`.trim();
    badge.textContent = st.toUpperCase();
    badge.className = `badge ${badgeClassFor(st)}`;
    idEl.textContent = `${tracked.job_id.slice(0, 10)}…`;
    idEl.title = tracked.job_id;
    boardEl.textContent = tracked.board_id || "-";
    fileEl.textContent = tracked.filename || "-";
    timeEl.textContent = fmtTime(tracked.created_at);
    inspectBtn.classList.remove("hidden");

    if (state.pollError) {
      alertEl.textContent = `Refresh interrupted — showing last confirmed backend status (${state.pollError}).`;
      alertEl.className = "inline-alert warn mt-8";
    } else if (st === "failed" && tracked.error_message) {
      alertEl.textContent = tracked.error_message;
      alertEl.className = "inline-alert mt-8";
    } else {
      alertEl.textContent = "";
      alertEl.className = "inline-alert hidden mt-8";
    }

    if (!state.isSubmittingJob) {
      syncPipelineFromJob(tracked);
    }
    renderUploadLiveJob();
  }

  const ACTIVE_JOB_STATUSES = ["queued", "dispatched", "validating", "programming"];

  function getTrackedUploadJob() {
    return state.lastSubmittedJobId
      ? state.jobs.find((j) => j.job_id === state.lastSubmittedJobId) || null
      : state.jobs[0] || null;
  }

  function jobLogSignature(job) {
    if (!job) return "";
    return `${job.job_id}|${job.status || ""}|${job.hardware_test_status || ""}|${job.return_code ?? ""}|${job.finished_at ?? ""}|${job.error_message || ""}`;
  }

  function hwBannerClass(hwStatus) {
    const hw = String(hwStatus || "").toLowerCase();
    if (hw === "passed_user_visual_confirmation") return "banner ready";
    if (hw === "hardware_test_failed") return "banner error";
    return "banner warn";
  }

  function getJobStatusGuide(j) {
    if (!j) return "";
    const st = String(j.status || "").toLowerCase();
    const hw = String(j.hardware_test_status || "").toLowerCase();
    if (st === "queued") return "Job is queued and waiting for hardware pickup.";
    if (st === "dispatched") return "Dispatched for validation and programming.";
    if (st === "validating") return "Validating bitstream integrity before programming.";
    if (st === "programming") return "FPGA programming is actively running.";
    if (st === "programmed" && hw === "requires_user_confirmation") return "Programming finished with exit code 0. Confirm physical board behavior (e.g., LED0) below.";
    if (st === "programmed" && hw === "passed_user_visual_confirmation") return "Programming succeeded and hardware verification was confirmed PASSED.";
    if (st === "programmed" && hw === "hardware_test_failed") return "Programming exited 0, but physical hardware verification was reported FAILED.";
    if (st === "failed") return `Job failed${j.error_message ? `: ${j.error_message}` : ". Inspect the log output below."}`;
    if (st === "cancelled") return "Job was cancelled before programming started.";
    return "";
  }

  function formatJobLogsText(logs) {
    const lines = [`=== Events (${logs.status} / ${fmtHwLabel(logs.hardware_test_status)}) ===`];
    (logs.events || []).forEach((ev) => {
      lines.push(`[${fmtShortTime(ev.timestamp)}] ${ev.actor_type}:${ev.event} — ${ev.message}`);
    });
    if (logs.duration_ms != null) lines.push(`\nDuration: ${(logs.duration_ms / 1000).toFixed(2)} s | Return code: ${logs.return_code ?? "-"}`);
    if (logs.stdout) lines.push(`\n--- stdout ---\n${logs.stdout}`);
    if (logs.stderr) lines.push(`\n--- stderr ---\n${logs.stderr}`);
    if (logs.error && logs.error.code) lines.push(`\n--- error ---\n${logs.error.code}: ${logs.error.message || ""}`);
    return lines.join("\n");
  }

  function setUploadPollBadge(text, cls) {
    const el = $("upload-log-poll-badge");
    if (!el) return;
    el.textContent = text;
    el.className = `badge ${cls}`;
  }

  function renderUploadLiveJob(opts = {}) {
    const panel = $("upload-live-job-panel");
    const sub = $("upload-job-detail-sub");
    const badge = $("upload-job-status-badge");
    const guide = $("upload-job-status-guide");
    const cancelBtn = $("btn-upload-cancel-job");
    const hwBar = $("upload-hw-confirm-bar");
    const pre = $("upload-job-logs-view");
    if (!panel || !pre) return;

    if (state.pendingSubmission) {
      const p = state.pendingSubmission;
      panel.classList.remove("hidden");
      sub.textContent = `Submitting… · ${p.board_id} · ${p.filename}`;
      badge.textContent = "SUBMITTING";
      badge.className = "badge badge-info";
      guide.textContent = "Submitting programming job to the central server…";
      cancelBtn.classList.add("hidden");
      hwBar.classList.add("hidden");
      setUploadPollBadge("Live (2s)", "badge-info");
      if (!state.uploadLogsJobId) {
        pre.textContent = `[${fmtShortTime(p.timestamp)}] Submitting '${p.filename}' to board '${p.board_id}'…`;
      }
      return;
    }

    if (state.failedAttempt) {
      const f = state.failedAttempt;
      const isNet = f.status === 0;
      panel.classList.remove("hidden");
      sub.textContent = `Not created · ${f.board_id || "-"} · ${f.filename || "-"}`;
      badge.textContent = isNet ? "NETWORK ERROR" : "FAILED";
      badge.className = `badge ${isNet ? "badge-warn" : "badge-danger"}`;
      guide.textContent = isNet
        ? "Submission was interrupted before confirmation. Check My Jobs before retrying."
        : "The server rejected this programming request.";
      cancelBtn.classList.add("hidden");
      hwBar.classList.add("hidden");
      setUploadPollBadge(isNet ? "Interrupted" : "Failed", isNet ? "badge-warn" : "badge-danger");
      state.uploadLogsJobId = null;
      state.uploadLogsSig = null;
      pre.textContent = `[${fmtShortTime(f.timestamp)}] ${isNet ? "Network interruption" : "Submission rejected"}: ${f.message}`;
      return;
    }

    const tracked = getTrackedUploadJob();
    if (!tracked) {
      panel.classList.add("hidden");
      state.uploadLogsJobId = null;
      state.uploadLogsSig = null;
      pre.textContent = "";
      return;
    }

    const st = String(tracked.status || "").toLowerCase();
    const isActive = ACTIVE_JOB_STATUSES.includes(st);
    panel.classList.remove("hidden");
    sub.textContent = `${tracked.job_id} · ${tracked.board_id} · ${tracked.filename}`;
    badge.textContent = st.toUpperCase();
    badge.className = `badge ${badgeClassFor(st)}`;
    guide.textContent = getJobStatusGuide(tracked);
    cancelBtn.classList.toggle("hidden", !["queued", "dispatched"].includes(st));
    hwBar.className = `${hwBannerClass(tracked.hardware_test_status)} mb-12${st === "programmed" ? "" : " hidden"}`;

    if (isActive) setUploadPollBadge("Live (2s)", "badge-info");
    else if (st === "programmed") setUploadPollBadge("Complete", "badge-pass");
    else if (st === "failed") setUploadPollBadge("Failed", "badge-danger");
    else setUploadPollBadge("Cancelled", "badge-muted");

    const sig = jobLogSignature(tracked);
    const needsFetch = Boolean(opts.forceLogFetch)
      || isActive
      || state.uploadLogsJobId !== tracked.job_id
      || state.uploadLogsSig !== sig
      || !pre.textContent;
    if (needsFetch && (state.view === "upload" || opts.forceLogFetch)) {
      loadJobLogs(tracked.job_id, "upload", { sig });
    }
  }

  function syncReserveTtlOptions() {
    const sel = $("u-reserve-ttl");
    if (!sel || !state.policy) return;
    const minT = Number(state.policy.min_reservation_ttl_seconds) || 60;
    const maxT = Number(state.policy.max_reservation_ttl_seconds) || 3600;
    const choices = [
      { v: 300, l: "5 min" },
      { v: 900, l: "15 min" },
      { v: 1800, l: "30 min" },
      { v: 3600, l: "60 min" },
      { v: 7200, l: "2 hours" },
    ].filter((c) => c.v >= minT && c.v <= maxT);
    if (!choices.length) choices.push({ v: maxT, l: `${Math.round(maxT / 60)} min` });
    const prev = sel.value;
    const key = choices.map((c) => c.v).join(",");
    if (sel.dataset.choicesKey === key) return;
    sel.dataset.choicesKey = key;
    sel.textContent = "";
    choices.forEach((c) => {
      const opt = document.createElement("option");
      opt.value = String(c.v);
      opt.textContent = c.l;
      sel.appendChild(opt);
    });
    if (choices.some((c) => String(c.v) === prev)) sel.value = prev;
    else if (choices.some((c) => c.v === 1800)) sel.value = "1800";
    else sel.value = String(choices[0].v);
  }

  function renderUserDashboard() {
    const avail = state.boards.filter((b) => b.availability === "available").length;
    const myRes = state.boards.filter((b) => isBoardMine(b));
    const activeJobs = state.jobs.filter((j) =>
      ["queued", "dispatched", "validating", "programming"].includes(j.status)
    ).length;
    const okJobs = state.jobs.filter((j) => j.status === "programmed").length;
    const failJobs = state.jobs.filter((j) => j.status === "failed").length;
    const pendingVerify = state.jobs.filter(
      (j) => j.status === "programmed" && j.hardware_test_status === "requires_user_confirmation"
    ).length;

    const bBadge = $("u-nav-boards-count");
    bBadge.textContent = String(avail);
    bBadge.className = `nav-count ${avail > 0 ? "ok" : "bad"}`;

    const jBadge = $("u-nav-jobs-count");
    const attn = activeJobs + pendingVerify;
    jBadge.textContent = String(attn);
    jBadge.className = `nav-count ${attn === 0 ? "hidden" : activeJobs > 0 ? "warn" : "ok"}`;

    $("u-kpi-avail").textContent = String(avail);
    $("u-kpi-avail-sub").textContent = avail > 0 ? "Ready to reserve" : "No boards open right now";

    if (myRes.length) {
      $("u-kpi-res").textContent = myRes[0].board_id;
      const pill = document.createElement("span");
      pill.className = "countdown-pill";
      pill.dataset.countdownExp = myRes[0].reservation.expires_at;
      pill.textContent = fmtCountdown(myRes[0].reservation.expires_at).text;
      const sub = $("u-kpi-res-sub");
      sub.textContent = "Expires in ";
      sub.appendChild(pill);
    } else {
      $("u-kpi-res").textContent = "None";
      $("u-kpi-res-sub").textContent = "Reserve a board to upload";
    }

    $("u-kpi-jobs").textContent = String(state.jobs.length);
    $("u-kpi-jobs-sub").textContent = activeJobs > 0 ? `${activeJobs} in progress` : `${pendingVerify} pending HW check`;
    $("u-kpi-ok").textContent = String(okJobs);
    $("u-kpi-fail").textContent = String(failJobs);
    $("u-kpi-fail").className = `kpi-value ${failJobs > 0 ? "bad-val" : ""}`.trim();

    const dProj = $("u-dash-projects");
    dProj.textContent = "";
    if (!state.projects.length) {
      dProj.appendChild(makeEmptyState("No projects yet", "Create a project entry to store your compiled FPGA bitstreams.", "Create Project", "projects"));
    } else {
      state.projects.slice(0, 4).forEach((p) => {
        const row = document.createElement("div");
        row.className = "list-row clickable";
        row.addEventListener("click", () => {
          setUserView("projects");
          openProjectFiles(p.project_id, true);
        });
        const main = document.createElement("div");
        main.className = "list-row-main";
        const t = document.createElement("div");
        t.className = "list-row-title";
        t.textContent = p.name;
        const sub = document.createElement("div");
        sub.className = "list-row-sub mono";
        const fc = Number(p.artifact_count || 0);
        sub.textContent = `${p.board_id} · ${fc} saved file${fc === 1 ? "" : "s"}`;
        main.append(t, sub);
        row.append(main, makeBadge(p.fpga_part, "badge-muted"));
        dProj.appendChild(row);
      });
    }

    const dBoards = $("u-dash-boards");
    dBoards.textContent = "";
    if (!state.boards.length) {
      dBoards.appendChild(makeEmptyState("No boards currently online", "Physically connected boards will appear here once ready.", "Explore Boards", "boards"));
    } else {
      state.boards.forEach((b) => {
        const row = document.createElement("div");
        row.className = "list-row clickable";
        row.addEventListener("click", () => setUserView("boards"));
        const main = document.createElement("div");
        main.className = "list-row-main";
        const t = document.createElement("div");
        t.className = "list-row-title";
        t.textContent = b.display_name || b.board_id;
        const sub = document.createElement("div");
        sub.className = "list-row-sub";
        sub.textContent = `${b.fpga_part} · ${b.status_reason || ""}`;
        main.append(t, sub);
        const label = boardDisplayStatus(b);
        row.append(main, makeBadge(label, badgeClassFor(label)));
        dBoards.appendChild(row);
      });
    }

    const empty = $("u-dash-jobs-empty");
    const wrap = $("u-dash-jobs-wrap");
    const tbody = $("u-dash-jobs-tbody");
    tbody.textContent = "";
    if (!state.jobs.length) {
      empty.textContent = "";
      empty.appendChild(makeEmptyState("No programming activity yet", "Save a .bit file in My Projects, reserve a board, and run your first programming job.", "Upload & Program", "upload"));
      empty.classList.remove("hidden");
      wrap.classList.add("hidden");
    } else {
      empty.classList.add("hidden");
      wrap.classList.remove("hidden");
      state.jobs.slice(0, 6).forEach((j) => {
        const tr = document.createElement("tr");
        tr.className = "clickable";
        tr.addEventListener("click", () => {
          state.selectedJob = j;
          setUserView("jobs");
          renderJobDetail(j);
        });
        const tdId = document.createElement("td");
        tdId.className = "mono small";
        tdId.textContent = `${j.job_id.slice(0, 8)}…`;
        const tdB = document.createElement("td");
        tdB.className = "mono";
        tdB.textContent = j.board_id;
        const tdF = document.createElement("td");
        tdF.className = "filename-cell";
        tdF.textContent = j.filename;
        const tdT = document.createElement("td");
        tdT.className = "mono small";
        tdT.textContent = fmtShortTime(j.created_at);
        const tdS = document.createElement("td");
        tdS.appendChild(makeBadge(j.status));
        const tdD = document.createElement("td");
        tdD.className = "mono small";
        tdD.textContent = fmtDuration(j);
        const tdH = document.createElement("td");
        tdH.appendChild(makeBadge(fmtHwLabel(j.hardware_test_status)));
        tr.append(tdId, tdB, tdF, tdT, tdS, tdD, tdH);
        tbody.appendChild(tr);
      });
    }
  }

  function renderUserBoards() {
    const grid = $("u-boards-grid");
    grid.textContent = "";
    if (!state.boards.length) {
      grid.appendChild(
        makeEmptyState(
          "No physical FPGA boards detected",
          "No lab boards are currently connected and ready for reservation. Please check back later."
        )
      );
      return;
    }
    const globalMaint = Boolean(state.policy && state.policy.maintenance_mode);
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
      const label = boardDisplayStatus(b);
      head.append(left, makeBadge(label, badgeClassFor(label)));

      const spec = document.createElement("div");
      spec.className = "spec-grid";
      const addSpec = (k, v, extra = null) => {
        const cell = document.createElement("div");
        cell.className = "spec-cell";
        const ks = document.createElement("span");
        ks.textContent = k;
        const vs = document.createElement("strong");
        vs.textContent = v;
        if (extra) vs.appendChild(extra);
        cell.append(ks, vs);
        spec.appendChild(cell);
      };
      addSpec("Vendor", b.vendor || b.fpga_vendor || "-");
      addSpec("FPGA Family", b.family || "-");
      addSpec("FPGA Device", b.fpga_part);
      addSpec("Interface", b.programming_interface || "-");
      addSpec("Gateway", b.gateway_status === "online" ? "Online" : "Offline");
      addSpec("Hardware State", b.detected ? "Online" : "Offline");
      addSpec("Programming State", b.programming_state || "idle");
      if (b.configuration_profile) {
        addSpec("Configuration", b.configuration_profile);
        addSpec("Targets", (b.supported_targets || []).join(", ") || "-");
        addSpec("Capabilities", (b.capabilities || []).join(", ") || "-");
        addSpec("Methods", (b.supported_programming_methods || []).join(", ") || "None (not implemented)");
        addSpec(
          "Config Attestation",
          b.configuration_verified ? "Manually attested (no jumper sensor)" : "Unverified (no jumper sensor)"
        );
      } else {
        addSpec("Programming Mode", (b.access_modes || ["jtag_sram"]).join(", "));
      }
      const mine = isBoardMine(b);
      if (b.reservation) {
        const pill = document.createElement("span");
        pill.className = "countdown-pill";
        pill.dataset.countdownExp = b.reservation.expires_at;
        pill.textContent = fmtCountdown(b.reservation.expires_at).text;
        addSpec("Reservation", mine ? "Reserved by you" : "Reserved", pill);
      } else {
        addSpec("Reservation", "Unreserved");
      }

      const reason = document.createElement("p");
      const isMaint = b.availability === "maintenance" || b.display_status === "QUARANTINED";
      const isCleaning = b.availability === "cleaning" || ["release_requested", "cleaning", "verifying_clean"].includes(b.cleanup_state);
      const blocked = ["offline", "unavailable", "unknown"].includes(b.availability) || b.display_status === "CLEANUP REQUIRED" || Boolean(b.recovery_blocked) || label === "RECONCILING" || globalMaint;
      reason.className = `board-reason${isMaint || globalMaint ? " maint-note" : isCleaning ? "" : blocked ? " blocked" : ""}`;
      reason.textContent = globalMaint ? "Platform is currently in maintenance mode." : (b.status_reason || "");

      const actions = document.createElement("div");
      actions.className = "board-actions";
      if (b.availability === "available" && b.programming_enabled !== false && !globalMaint) {
        const btn = document.createElement("button");
        btn.className = "btn btn-primary btn-sm";
        btn.type = "button";
        btn.textContent = "Reserve Board";
        btn.addEventListener("click", () => handleReserve(b.board_id));
        actions.appendChild(btn);
      } else if (!b.reservation) {
        const btn = document.createElement("button");
        btn.className = "btn btn-secondary btn-sm";
        btn.type = "button";
        btn.disabled = true;
        if (globalMaint) btn.textContent = "Maintenance";
        else if (label === "RECONCILING") btn.textContent = "Reconciling...";
        else if (label === "QUARANTINED") btn.textContent = "Quarantined";
        else if (label === "WAITING FOR JOB") btn.textContent = "Waiting...";
        else if (label === "CLEANING" || label === "VERIFYING CLEAN") btn.textContent = "Cleaning...";
        else if (label === "CLEANUP REQUIRED") btn.textContent = "Cleanup Required";
        else if (label === "MAINTENANCE") btn.textContent = "Maintenance";
        else btn.textContent = label;
        actions.appendChild(btn);
      }
      if (mine) {
        const btnUp = document.createElement("button");
        btnUp.className = "btn btn-primary btn-sm";
        btnUp.type = "button";
        btnUp.textContent = "Upload & Program";
        btnUp.disabled = !isBoardReady(b) || globalMaint;
        btnUp.addEventListener("click", () => {
          setUserView("upload");
          $("upload-board").value = b.board_id;
          renderUploadBanner();
          updateSubmitButtonState();
        });
        const btnRel = document.createElement("button");
        btnRel.className = "btn btn-danger btn-sm";
        btnRel.type = "button";
        btnRel.textContent = "Release";
        btnRel.addEventListener("click", () => handleRelease(b.board_id));
        actions.append(btnUp, btnRel);
      }

      card.append(head, spec, reason, actions);
      grid.appendChild(card);
    });
  }

  function allowedExtsForBoardModel(boardId) {
    const prof = state.profiles.find((p) => p.board_id === boardId);
    const exts = prof && Array.isArray(prof.allowed_extensions) && prof.allowed_extensions.length
      ? prof.allowed_extensions
      : [".bit"];
    return exts.map((e) => String(e).toLowerCase());
  }

  function hasAllowedExt(filename, exts) {
    const nm = String(filename || "").toLowerCase();
    return exts.some((e) => nm.endsWith(e));
  }

  function revalidateQueuedCreateFiles() {
    const selBoard = $("proj-board") ? $("proj-board").value : "";
    const exts = allowedExtsForBoardModel(selBoard);
    const inp = $("proj-create-files");
    if (inp) inp.accept = exts.join(",");
    state.queuedCreateFiles = state.queuedCreateFiles.map((item) => {
      const extOk = hasAllowedExt(item.file.name, exts);
      const valid = extOk && item.file.size > 0;
      return {
        file: item.file,
        valid,
        reason: !extOk
          ? `Only ${exts.join(" / ")} files are accepted for this board`
          : item.file.size <= 0
            ? "Empty file (0 bytes)"
            : "",
      };
    });
    renderQueuedCreateFiles();
  }

  // ---- My Projects: Queued Create Files & Persistent Bitstream Library ----
  function addQueuedCreateFiles(fileList) {
    const incoming = Array.from(fileList || []);
    incoming.forEach((f) => {
      state.queuedCreateFiles.push({ file: f, valid: false, reason: "" });
    });
    revalidateQueuedCreateFiles();
  }

  function renderQueuedCreateFiles() {
    const list = $("proj-create-file-list");
    if (!list) return;
    list.textContent = "";
    if (!state.queuedCreateFiles.length) {
      list.classList.add("hidden");
      return;
    }
    list.classList.remove("hidden");
    state.queuedCreateFiles.forEach((item, idx) => {
      const row = document.createElement("div");
      row.className = `queued-file-row${item.valid ? "" : " invalid"}`;
      const meta = document.createElement("div");
      meta.className = "queued-file-meta";
      const nm = document.createElement("div");
      nm.className = "queued-file-name";
      nm.textContent = item.file.name;
      const sub = document.createElement("div");
      sub.className = "queued-file-sub";
      sub.textContent = item.valid ? `${fmtBytes(item.file.size)} · Ready to upload` : `${fmtBytes(item.file.size)} · ${item.reason}`;
      meta.append(nm, sub);
      const badge = makeBadge(item.valid ? "Ready" : "Invalid");
      const rm = document.createElement("button");
      rm.className = "btn btn-ghost btn-xs";
      rm.type = "button";
      rm.textContent = "Remove";
      rm.addEventListener("click", () => {
        state.queuedCreateFiles.splice(idx, 1);
        renderQueuedCreateFiles();
      });
      row.append(meta, badge, rm);
      list.appendChild(row);
    });
  }

  async function openProjectFiles(projectId, scrollIntoView = false) {
    state.activeProjectId = projectId;
    $("proj-files-error").classList.add("hidden");
    renderProjectFilesPanel();
    if (scrollIntoView) {
      const p = $("proj-files-panel");
      if (p && p.scrollIntoView) p.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    try {
      const res = await api.listProjectArtifacts(projectId);
      if (state.activeProjectId === projectId) {
        state.activeProjectArtifacts = res.artifacts || [];
        renderProjectFilesPanel();
      }
    } catch (err) {
      $("proj-files-error").textContent = err.message;
      $("proj-files-error").classList.remove("hidden");
    }
  }

  function renderProjectFilesPanel() {
    const panel = $("proj-files-panel");
    if (!panel) return;
    const proj = state.projects.find((p) => p.project_id === state.activeProjectId);
    if (!proj) {
      panel.classList.add("hidden");
      return;
    }
    panel.classList.remove("hidden");
    $("proj-files-title").textContent = `Bitstream Files — ${proj.name}`;
    $("proj-files-meta").textContent = `${proj.board_id} · ${proj.fpga_part} · ${state.activeProjectArtifacts.length} stored file${state.activeProjectArtifacts.length === 1 ? "" : "s"}`;
    $("proj-files-desc").textContent = proj.description || "No description provided.";

    const emptyEl = $("proj-artifacts-empty");
    const wrapEl = $("proj-artifacts-table-wrap");
    const tbody = $("proj-artifacts-tbody");
    tbody.textContent = "";

    const projExts = allowedExtsForBoardModel(proj.board_id);
    const addInp = $("proj-add-files");
    if (addInp) addInp.accept = projExts.join(",");

    if (!state.activeProjectArtifacts.length) {
      emptyEl.textContent = "";
      emptyEl.appendChild(makeEmptyState("No bitstream files stored yet", `Drop one or more compiled ${projExts.join(" / ")} files above to save them permanently in this project.`));
      emptyEl.classList.remove("hidden");
      wrapEl.classList.add("hidden");
      return;
    }
    emptyEl.classList.add("hidden");
    wrapEl.classList.remove("hidden");

    state.activeProjectArtifacts.forEach((art) => {
      const tr = document.createElement("tr");
      const tdName = document.createElement("td");
      tdName.className = "filename-cell mono small";
      tdName.textContent = art.filename;
      tdName.title = `Artifact ID: ${art.artifact_id}`;

      const tdSize = document.createElement("td");
      tdSize.className = "mono small";
      tdSize.textContent = fmtBytes(art.size_bytes);

      const tdDate = document.createElement("td");
      tdDate.className = "mono small";
      tdDate.textContent = fmtTime(art.created_at);

      const tdType = document.createElement("td");
      tdType.className = "small";
      tdType.textContent = fmtFileType(art.file_type);

      const tdSt = document.createElement("td");
      tdSt.appendChild(makeBadge(art.status));

      const tdSha = document.createElement("td");
      tdSha.className = "mono small";
      tdSha.title = art.sha256;
      tdSha.textContent = `${String(art.sha256 || "").slice(0, 12)}…`;

      const tdAct = document.createElement("td");
      const btns = document.createElement("div");
      btns.className = "btn-row";
      const useBtn = document.createElement("button");
      useBtn.className = "btn btn-primary btn-xs";
      useBtn.type = "button";
      useBtn.textContent = "Select to Program";
      useBtn.addEventListener("click", () => {
        state.selectedArtifactId = art.artifact_id;
        setUserView("upload");
        const matchingBoard = state.boards.find((b) => (b.profile_id || b.board_id) === proj.board_id && isBoardMine(b) && isBoardReady(b))
          || state.boards.find((b) => (b.profile_id || b.board_id) === proj.board_id && b.availability === "available");
        if (matchingBoard) $("upload-board").value = matchingBoard.board_id;
        $("upload-project").value = proj.project_id;
        loadUploadArtifacts(proj.project_id, art.artifact_id);
        renderUploadBanner();
      });
      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger btn-xs";
      delBtn.type = "button";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        const ok = await askConfirm(
          "Delete Bitstream File",
          `Remove '${art.filename}' permanently from project '${proj.name}'? Existing programming job history is preserved.`,
          "Delete File"
        );
        if (!ok) return;
        try {
          await api.deleteProjectArtifact(proj.project_id, art.artifact_id);
          if (state.selectedArtifactId === art.artifact_id) state.selectedArtifactId = "";
          toast(`Deleted '${art.filename}'`);
          await openProjectFiles(proj.project_id, false);
          refreshUserAll();
        } catch (err) {
          toast(err.message, "error");
        }
      });
      btns.append(useBtn, delBtn);
      tdAct.appendChild(btns);

      tr.append(tdName, tdSize, tdDate, tdType, tdSt, tdSha, tdAct);
      tbody.appendChild(tr);
    });
  }

  async function uploadMultipleToProject(projectId, files, progressRefs = null) {
    const proj = state.projects.find((p) => p.project_id === projectId);
    const exts = allowedExtsForBoardModel(proj ? proj.board_id : "");
    const validFiles = [];
    const errors = [];
    Array.from(files || []).forEach((f) => {
      if (!hasAllowedExt(f.name, exts)) {
        errors.push(`${f.name}: only ${exts.join(" / ")} files are accepted`);
      } else if (f.size <= 0) {
        errors.push(`${f.name}: file is empty`);
      } else {
        validFiles.push(f);
      }
    });
    let uploaded = 0;
    for (let i = 0; i < validFiles.length; i += 1) {
      const file = validFiles[i];
      if (progressRefs) {
        progressRefs.wrap.classList.remove("hidden");
        progressRefs.label.textContent = `Uploading ${i + 1}/${validFiles.length}: ${file.name}…`;
        progressRefs.fill.style.width = "0%";
        progressRefs.pct.textContent = "0%";
      }
      try {
        await api.uploadProjectArtifact(projectId, file, (loaded, total) => {
          if (!progressRefs) return;
          const pct = total > 0 ? Math.min(100, Math.round((loaded / total) * 100)) : 0;
          progressRefs.fill.style.width = `${pct}%`;
          progressRefs.pct.textContent = `${pct}%`;
        });
        uploaded += 1;
      } catch (err) {
        errors.push(`${file.name}: ${err.message}`);
      }
    }
    if (progressRefs) {
      progressRefs.wrap.classList.add("hidden");
      progressRefs.fill.style.width = "0%";
    }
    return { uploaded, errors };
  }

  function renderProjects() {
    const emptyEl = $("projects-empty");
    const wrapEl = $("projects-table-wrap");
    const tbody = $("projects-tbody");
    tbody.textContent = "";
    const q = state.projectSearch.trim().toLowerCase();
    const filtered = state.projects.filter((p) => {
      if (!q) return true;
      return `${p.name} ${p.board_id} ${p.description || ""} ${p.last_bitstream_name || ""}`
        .toLowerCase()
        .includes(q);
    });
    if (!filtered.length) {
      if (!state.projects.length) {
        emptyEl.textContent = "";
        emptyEl.appendChild(makeEmptyState("No projects created yet", "Create a project above to organize designs and save permanent .bit files."));
        emptyEl.classList.remove("hidden");
        wrapEl.classList.add("hidden");
        return;
      }
      emptyEl.classList.add("hidden");
      wrapEl.classList.remove("hidden");
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 8;
      td.className = "empty-cell";
      td.textContent = "No projects match your filter.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    emptyEl.classList.add("hidden");
    wrapEl.classList.remove("hidden");
    filtered.forEach((p) => {
      const tr = document.createElement("tr");
      if (state.activeProjectId === p.project_id) tr.className = "selected";
      const fileCount = Number(p.artifact_count || 0);
      const lastBit = p.last_bitstream_name
        ? `${p.last_bitstream_name} (${fmtBytes(p.last_bitstream_size)})`
        : "-";
      [
        p.name,
        p.board_id,
        p.fpga_part,
        `${fileCount} file${fileCount === 1 ? "" : "s"}`,
        lastBit,
        p.description || "-",
        fmtTime(p.created_at),
      ].forEach((val, idx) => {
        const td = document.createElement("td");
        if (idx === 1 || idx === 2 || idx === 3 || (idx === 4 && p.last_bitstream_name) || idx === 6) td.className = "mono small";
        if (idx === 4 && p.last_bitstream_sha256) td.title = `SHA-256: ${p.last_bitstream_sha256}`;
        td.textContent = val;
        tr.appendChild(td);
      });
      const tdAct = document.createElement("td");
      const rowBtns = document.createElement("div");
      rowBtns.className = "btn-row";
      const filesBtn = document.createElement("button");
      filesBtn.className = "btn btn-primary btn-xs";
      filesBtn.type = "button";
      filesBtn.textContent = "Manage Files";
      filesBtn.addEventListener("click", () => openProjectFiles(p.project_id, true));
      const editBtn = document.createElement("button");
      editBtn.className = "btn btn-secondary btn-xs";
      editBtn.type = "button";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openEditProject(p));
      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger btn-xs";
      delBtn.type = "button";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        const ok = await askConfirm(
          "Delete Project",
          `Delete project '${p.name}' and its saved bitstream library? Existing programming job history is preserved.`,
          "Delete Project"
        );
        if (!ok) return;
        try {
          await api.deleteProject(p.project_id);
          if (state.activeProjectId === p.project_id) {
            state.activeProjectId = null;
            state.activeProjectArtifacts = [];
          }
          if (state.uploadArtifactsProjectId === p.project_id) {
            state.uploadArtifactsProjectId = null;
            state.uploadArtifacts = [];
            state.selectedArtifactId = "";
          }
          toast(`Deleted project '${p.name}'`);
          refreshUserAll();
        } catch (err) {
          toast(err.message, "error");
        }
      });
      rowBtns.append(filesBtn, editBtn, delBtn);
      tdAct.appendChild(rowBtns);
      tr.appendChild(tdAct);
      tbody.appendChild(tr);
    });
  }

  function openEditProject(p) {
    $("edit-proj-id").value = p.project_id;
    $("edit-proj-name").value = p.name;
    $("edit-proj-board").value = p.board_id;
    $("edit-proj-desc").value = p.description || "";
    $("edit-project-error").classList.add("hidden");
    $("edit-project-modal").classList.remove("hidden");
    $("edit-proj-name").focus();
  }

  // ---- Upload & Program: 5-Step Project Bitstream Library Workflow ----
  function renderUploadBanner() {
    const banner = $("upload-ready-banner");
    const info = $("upload-reservation-info");
    const reserveBtn = $("btn-upload-reserve-board");
    if (!banner) return;
    banner.textContent = "";
    const maint = Boolean(state.policy && state.policy.maintenance_mode);
    const selBoardId = $("upload-board").value;
    const selBoard = state.boards.find((b) => b.board_id === selBoardId) || null;
    if (reserveBtn) reserveBtn.classList.add("hidden");

    if (maint) {
      banner.className = "banner warn";
      banner.textContent = "Platform is in maintenance mode. Programming submissions are temporarily paused.";
      if (info) info.textContent = "Paused during maintenance.";
      return;
    }

    if (selBoard && isBoardMine(selBoard) && isBoardReady(selBoard)) {
      banner.className = "banner ready";
      const msg = document.createElement("span");
      const strong = document.createElement("strong");
      strong.textContent = `Ready to program ${selBoard.board_id} (${selBoard.fpga_part})`;
      msg.append(strong, document.createTextNode(" — select a project and saved bitstream below."));
      const pill = document.createElement("span");
      pill.className = "countdown-pill";
      pill.dataset.countdownExp = selBoard.reservation.expires_at;
      pill.textContent = fmtCountdown(selBoard.reservation.expires_at).text;
      banner.append(msg, pill);
      if (info) info.textContent = `Reserved by you · expires ${fmtTime(selBoard.reservation.expires_at)}.`;
    } else if (selBoard && selBoard.availability === "available") {
      banner.className = "banner info";
      banner.textContent = `Board '${selBoard.board_id}' is available. Reserve it to enable programming.`;
      if (info) info.textContent = "Click Reserve Board to lock this board before programming.";
      if (reserveBtn) reserveBtn.classList.remove("hidden");
    } else if (selBoard && isBoardMine(selBoard)) {
      banner.className = "banner error";
      banner.textContent = `Reserved board '${selBoard.board_id}' is currently not ready for programming.`;
      if (info) info.textContent = selBoard.status_reason || "Board is offline or unavailable.";
    } else if (selBoard) {
      banner.className = "banner warn";
      banner.textContent = `Board '${selBoard.board_id}' cannot be programmed right now (${boardDisplayStatus(selBoard)}).`;
      if (info) info.textContent = selBoard.status_reason || "Select an available or reserved board.";
    } else {
      banner.className = "banner warn";
      const span = document.createElement("span");
      span.textContent = "No physical FPGA board is currently available or reserved.";
      const btn = document.createElement("button");
      btn.className = "btn btn-secondary btn-xs";
      btn.type = "button";
      btn.textContent = "Explore Boards";
      btn.addEventListener("click", () => setUserView("boards"));
      banner.append(span, btn);
      if (info) info.textContent = "Select a physical board once connected.";
    }
  }

  function renderSelectOptions() {
    const syncSelect = (el, items, emptyLabel, preferValue = "") => {
      if (!el) return;
      const prev = preferValue || el.value;
      el.textContent = "";
      if (!items.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = emptyLabel;
        el.appendChild(opt);
        return;
      }
      items.forEach(({ value, label, disabled }) => {
        const opt = document.createElement("option");
        opt.value = value;
        opt.textContent = label;
        if (disabled) opt.disabled = true;
        el.appendChild(opt);
      });
      if (items.some((i) => i.value === prev && !i.disabled)) {
        el.value = prev;
      } else {
        const firstEnabled = items.find((i) => !i.disabled);
        el.value = firstEnabled ? firstEnabled.value : "";
      }
    };

    const profileOpts = state.profiles.map((p) => ({
      value: p.board_id,
      label: `${p.display_name || p.board_id} (${p.family ? `${p.family} · ` : ""}${p.fpga_part})`,
    }));
    syncSelect($("proj-board"), profileOpts, "No supported board models");
    syncSelect($("edit-proj-board"), profileOpts, "No supported board models");
    revalidateQueuedCreateFiles();

    // Step 1: physical boards (prefer user's ready reserved board, then available boards)
    const boardItems = state.boards.map((b) => {
      const mine = isBoardMine(b);
      const ready = isBoardReady(b);
      const tag = mine && ready
        ? "Reserved by you"
        : b.availability === "available"
          ? "Available"
          : boardDisplayStatus(b);
      return {
        value: b.board_id,
        label: `${b.display_name || b.board_id} (${b.fpga_part}) — ${tag}`,
        disabled: !(mine || b.availability === "available"),
      };
    });
    const myReady = state.boards.find((b) => isBoardMine(b) && isBoardReady(b));
    syncSelect($("upload-board"), boardItems, "No physical boards detected", myReady ? myReady.board_id : "");

    // Step 2: user's projects
    const selectedBoardId = $("upload-board").value;
    const selectedBoardObj = state.boards.find((b) => b.board_id === selectedBoardId) || null;
    const selectedBoardModel = selectedBoardObj ? (selectedBoardObj.profile_id || selectedBoardObj.board_id) : selectedBoardId;
    const prevProj = $("upload-project").value;
    const projSel = $("upload-project");
    projSel.textContent = "";
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = state.projects.length ? "Select a project…" : "Create a project in My Projects first";
    projSel.appendChild(placeholder);
    state.projects.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.project_id;
      const fc = Number(p.artifact_count || 0);
      const mismatch = selectedBoardId && p.board_id !== selectedBoardModel;
      opt.textContent = mismatch
        ? `${p.name} (${p.board_id} — board mismatch · ${fc} file${fc === 1 ? "" : "s"})`
        : `${p.name} (${p.board_id} · ${fc} file${fc === 1 ? "" : "s"})`;
      projSel.appendChild(opt);
    });
    if (prevProj && state.projects.some((p) => p.project_id === prevProj)) {
      projSel.value = prevProj;
    }

    updateSubmitButtonState();
  }

  async function loadUploadArtifacts(projectId, preferArtifactId = "") {
    if (!projectId) {
      state.uploadArtifactsProjectId = null;
      state.uploadArtifacts = [];
      state.selectedArtifactId = "";
      renderUploadArtifacts();
      return;
    }
    state.uploadArtifactsProjectId = projectId;
    state.isLoadingUploadArtifacts = true;
    renderUploadArtifacts();
    try {
      const res = await api.listProjectArtifacts(projectId);
      if (state.uploadArtifactsProjectId === projectId) {
        state.uploadArtifacts = res.artifacts || [];
        if (preferArtifactId && state.uploadArtifacts.some((a) => a.artifact_id === preferArtifactId)) {
          state.selectedArtifactId = preferArtifactId;
        } else if (!state.uploadArtifacts.some((a) => a.artifact_id === state.selectedArtifactId)) {
          state.selectedArtifactId = "";
        }
      }
    } catch (err) {
      state.uploadArtifacts = [];
      state.selectedArtifactId = "";
      $("upload-error").textContent = err.message;
      $("upload-error").classList.remove("hidden");
    } finally {
      state.isLoadingUploadArtifacts = false;
      renderUploadArtifacts();
      updateSubmitButtonState();
    }
  }

  function renderUploadArtifacts() {
    const emptyBox = $("upload-artifacts-empty");
    const emptyMsg = $("upload-artifacts-empty-msg");
    const goBtn = $("btn-go-project-files");
    const listEl = $("upload-artifacts-list");
    const projInfo = $("upload-project-info");
    if (!emptyBox || !listEl) return;

    listEl.textContent = "";
    const boardId = $("upload-board").value;
    const selBoard = state.boards.find((b) => b.board_id === boardId) || null;
    const boardModel = selBoard ? (selBoard.profile_id || selBoard.board_id) : boardId;
    const projectId = $("upload-project").value;
    const proj = state.projects.find((p) => p.project_id === projectId) || null;

    if (!projectId || !proj) {
      emptyBox.classList.remove("hidden");
      emptyMsg.textContent = "Select a project above to display its saved bitstream files.";
      goBtn.classList.add("hidden");
      if (projInfo) projInfo.textContent = "Pick the project that stores your compiled .bit file.";
      updateSubmitButtonState();
      return;
    }

    if (boardId && proj.board_id !== boardModel) {
      if (projInfo) projInfo.textContent = `Board mismatch: '${proj.name}' targets ${proj.board_id}, while selected board is ${boardId}.`;
    } else if (projInfo) {
      projInfo.textContent = `Target model matches ${proj.board_id} (${proj.fpga_part}).`;
    }

    if (state.isLoadingUploadArtifacts) {
      emptyBox.classList.remove("hidden");
      emptyMsg.textContent = "Loading saved bitstreams from server storage…";
      goBtn.classList.add("hidden");
      updateSubmitButtonState();
      return;
    }

    if (!state.uploadArtifacts.length) {
      emptyBox.classList.remove("hidden");
      emptyMsg.textContent = "No bitstream files found in this project. Please upload a bitstream from My Projects.";
      goBtn.classList.remove("hidden");
      updateSubmitButtonState();
      return;
    }

    emptyBox.classList.add("hidden");
    state.uploadArtifacts.forEach((art) => {
      const selected = state.selectedArtifactId === art.artifact_id;
      const label = document.createElement("label");
      label.className = `artifact-option${selected ? " selected" : ""}`;
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "upload-artifact-radio";
      radio.value = art.artifact_id;
      radio.checked = selected;
      radio.addEventListener("change", () => {
        state.selectedArtifactId = art.artifact_id;
        $("upload-error").classList.add("hidden");
        renderUploadArtifacts();
        updateSubmitButtonState();
      });

      const main = document.createElement("div");
      main.className = "artifact-option-main";
      const nm = document.createElement("div");
      nm.className = "artifact-option-name";
      nm.textContent = art.filename;
      const meta = document.createElement("div");
      meta.className = "artifact-option-meta mono";
      meta.textContent = `${fmtBytes(art.size_bytes)} · ${fmtTime(art.created_at)} · SHA-256 ${String(art.sha256 || "").slice(0, 10)}…`;
      main.append(nm, meta);
      label.append(radio, main, makeBadge(art.status));
      listEl.appendChild(label);
    });
    updateSubmitButtonState();
  }

  function updateSubmitButtonState() {
    const btn = $("btn-submit-job");
    if (!btn) return;
    const maint = Boolean(state.policy && state.policy.maintenance_mode);
    const board = state.boards.find((b) => b.board_id === $("upload-board").value) || null;
    const proj = state.projects.find((p) => p.project_id === $("upload-project").value) || null;
    const artOk = Boolean(state.selectedArtifactId && state.uploadArtifacts.some((a) => a.artifact_id === state.selectedArtifactId));
    const boardOk = Boolean(board && isBoardMine(board) && isBoardReady(board));
    const matchOk = Boolean(proj && board && proj.board_id === (board.profile_id || board.board_id));
    btn.disabled = maint || state.isSubmittingJob || !boardOk || !matchOk || !artOk;
  }

  async function loadJobLogs(jobId, target = "detail", opts = {}) {
    const isUpload = target === "upload";
    const pre = $(isUpload ? "upload-job-logs-view" : "job-logs-view");
    if (!pre) return;
    const prevJobId = isUpload ? state.uploadLogsJobId : state.detailLogsJobId;
    const switchingJob = prevJobId !== jobId;
    const reqSeq = isUpload ? ++state.uploadLogsReqSeq : ++state.detailLogsReqSeq;
    const wasNearBottom = switchingJob || (pre.scrollHeight - pre.scrollTop - pre.clientHeight <= 48);

    if (switchingJob || !pre.textContent) {
      pre.textContent = "Loading logs…";
    }
    if (isUpload) state.uploadLogsJobId = jobId;
    else state.detailLogsJobId = jobId;

    try {
      const logs = await api.getJobLogs(jobId);
      const curSeq = isUpload ? state.uploadLogsReqSeq : state.detailLogsReqSeq;
      const curJobId = isUpload ? state.uploadLogsJobId : state.detailLogsJobId;
      if (reqSeq !== curSeq || curJobId !== jobId) return;
      if (isUpload && opts.sig) state.uploadLogsSig = opts.sig;
      if (!isUpload && opts.sig) state.detailLogsSig = opts.sig;
      const nextText = formatJobLogsText(logs);
      if (pre.textContent !== nextText) {
        pre.textContent = nextText;
        if (wasNearBottom) {
          pre.scrollTop = pre.scrollHeight;
        }
      }
    } catch (err) {
      const curSeq = isUpload ? state.uploadLogsReqSeq : state.detailLogsReqSeq;
      const curJobId = isUpload ? state.uploadLogsJobId : state.detailLogsJobId;
      if (reqSeq !== curSeq || curJobId !== jobId) return;
      if (switchingJob || !pre.textContent || pre.textContent === "Loading logs…") {
        pre.textContent = `Could not load logs: ${err.message}`;
      }
    }
  }

  function renderJobDetail(j, opts = {}) {
    $("job-detail-panel").classList.remove("hidden");
    $("job-detail-sub").textContent = `${j.job_id} · ${j.board_id} · ${j.filename}`;
    const meta = $("job-detail-meta");
    meta.textContent = "";
    [
      ["Status", String(j.status || "").toUpperCase()],
      ["Duration", fmtDuration(j)],
      ["File Size", fmtBytes(j.size_bytes)],
      ["Return Code", j.return_code == null ? "-" : String(j.return_code)],
      ["Submitted", fmtTime(j.created_at)],
      ["Hardware Check", fmtHwLabel(j.hardware_test_status)],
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

    const st = String(j.status || "").toLowerCase();
    const canCancel = ["queued", "dispatched"].includes(st);
    $("btn-cancel-job").classList.toggle("hidden", !canCancel);
    $("hw-confirm-bar").className = `${hwBannerClass(j.hardware_test_status)} mb-12${st === "programmed" ? "" : " hidden"}`;
    $("job-status-guide").textContent = getJobStatusGuide(j);

    const sig = jobLogSignature(j);
    const isActive = ACTIVE_JOB_STATUSES.includes(st);
    const pre = $("job-logs-view");
    if (opts.forceLogFetch || isActive || state.detailLogsJobId !== j.job_id || state.detailLogsSig !== sig || !pre.textContent) {
      loadJobLogs(j.job_id, "detail", { sig });
    }

    const steps = ["queued", "dispatched", "validating", "programming", "programmed"];
    const stepper = $("job-stepper");
    stepper.textContent = "";
    const failed = st === "failed" || st === "cancelled";
    const curIdx = failed ? 3 : steps.indexOf(st);
    steps.forEach((step, idx) => {
      const node = document.createElement("span");
      let cls = "step-node";
      let label = step;
      if (failed && idx === steps.length - 1) {
        cls += " fail";
        label = st;
      } else if (curIdx > idx || (st === "programmed" && idx === steps.length - 1)) {
        cls += " done";
      } else if (curIdx === idx) {
        cls += " current";
      }
      node.className = cls;
      node.textContent = label;
      stepper.appendChild(node);
      if (idx < steps.length - 1) {
        const sep = document.createElement("span");
        sep.className = "step-sep";
        sep.textContent = "→";
        stepper.appendChild(sep);
      }
    });
  }

  function renderJobs() {
    const tbody = $("jobs-tbody");
    tbody.textContent = "";
    const q = state.jobSearch.trim().toLowerCase();
    const activeStates = ["queued", "dispatched", "validating", "programming"];
    const filtered = state.jobs.filter((j) => {
      if (state.jobFilter === "active" && !activeStates.includes(j.status)) return false;
      if (state.jobFilter === "programmed" && j.status !== "programmed") return false;
      if (state.jobFilter === "failed" && j.status !== "failed") return false;
      if (!q) return true;
      return `${j.job_id} ${j.board_id} ${j.filename} ${j.status}`.toLowerCase().includes(q);
    });
    if (!filtered.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 8;
      td.className = "empty-cell";
      td.textContent = state.jobs.length ? "No jobs match your filter." : "No programming jobs submitted yet.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    filtered.forEach((j) => {
      const tr = document.createElement("tr");
      const isSelected = state.selectedJob && state.selectedJob.job_id === j.job_id;
      tr.className = `clickable${isSelected ? " selected" : ""}`;
      tr.addEventListener("click", () => {
        state.selectedJob = j;
        renderJobs();
        renderJobDetail(j);
      });
      const tdId = document.createElement("td");
      tdId.className = "mono small";
      tdId.title = j.job_id;
      tdId.textContent = `${j.job_id.slice(0, 10)}…`;
      const tdBoard = document.createElement("td");
      tdBoard.className = "mono";
      tdBoard.textContent = j.board_id;
      const tdFile = document.createElement("td");
      tdFile.className = "filename-cell";
      tdFile.textContent = j.filename;
      const tdSub = document.createElement("td");
      tdSub.className = "mono small";
      tdSub.textContent = fmtShortTime(j.created_at);
      const tdStatus = document.createElement("td");
      tdStatus.appendChild(makeBadge(j.status));
      const tdDur = document.createElement("td");
      tdDur.className = "mono small";
      tdDur.textContent = fmtDuration(j);
      const tdRc = document.createElement("td");
      tdRc.className = "mono";
      tdRc.textContent = j.return_code == null ? "-" : String(j.return_code);
      const tdHw = document.createElement("td");
      tdHw.appendChild(makeBadge(fmtHwLabel(j.hardware_test_status)));
      tr.append(tdId, tdBoard, tdFile, tdSub, tdStatus, tdDur, tdRc, tdHw);
      tbody.appendChild(tr);
    });
  }

  function renderAccount() {
    if (!state.user) return;
    const u = state.user;
    const st = u.status || "active";
    const stBadge = $("acc-status-badge");
    stBadge.textContent = st;
    stBadge.className = `badge ${badgeClassFor(st)}`;
    $("acc-fullname").value = u.full_name || "";
    $("acc-email").value = u.email || "";
    const meta = $("acc-meta");
    meta.textContent = "";
    [
      ["Username", u.username],
      ["Role", u.role],
      ["Created", fmtTime(u.created_at)],
      ["Account Status", st],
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
  }

  const RESERVE_ERROR_MESSAGES = {
    board_quarantined: "Board is quarantined pending administrator investigation.",
    board_maintenance: "Board requires manual maintenance before it can be reserved.",
    board_dirty: "Board requires cleanup verification before reservation.",
    board_cleaning: "Automatic cleanup is in progress. Please check back shortly.",
  };

  async function handleReserve(boardId) {
    try {
      const ttl = parseInt($("u-reserve-ttl").value, 10) || 1800;
      await api.reserveBoard(boardId, ttl);
      toast(`Reserved board '${boardId}'`);
      await refreshUserAll();
    } catch (err) {
      toast((err && RESERVE_ERROR_MESSAGES[err.code]) || err.message, "error");
    }
  }

  async function handleRelease(boardId) {
    const ok = await askConfirm(
      "Release Reservation",
      `Release reservation on '${boardId}'? The board may enter cleanup verification before it becomes available to other users.`,
      "Release Board"
    );
    if (!ok) return;
    try {
      const res = await api.releaseBoard(boardId);
      if (res && res.cleanup_required) {
        const bState = (res.board && res.board.display_status) || "";
        if (bState === "QUARANTINED") {
          toast(`Release recorded for '${boardId}', but cleanup requires administrator attention (quarantined).`, "error");
        } else if (res.idempotent) {
          toast(`Cleanup is already in progress for '${boardId}'.`);
        } else {
          toast(`Release requested for '${boardId}'. Cleanup and verification are in progress.`);
        }
      } else {
        toast(`Released board '${boardId}'.`);
      }
      await refreshUserAll();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function handleLogout() {
    saveLastSubmittedJobId(null);
    try {
      await api.logout();
    } catch (_) {
      api.setToken(null);
    }
    state.user = null;
    state.policy = null;
    state.selectedJob = null;
    state.failedAttempt = null;
    state.pendingSubmission = null;
    state.uploadLogsJobId = null;
    state.uploadLogsSig = null;
    state.detailLogsJobId = null;
    state.detailLogsSig = null;
    state.pollError = "";
    state.queuedCreateFiles = [];
    state.activeProjectId = null;
    state.activeProjectArtifacts = [];
    state.uploadArtifactsProjectId = null;
    state.uploadArtifacts = [];
    state.selectedArtifactId = "";
    sessionStorage.removeItem(USER_VIEW_KEY);
    showAuth();
  }

  // Modal bindings
  $("confirm-cancel").addEventListener("click", () => closeConfirm(false));
  $("confirm-ok").addEventListener("click", () => closeConfirm(true));
  $("confirm-modal").addEventListener("click", (ev) => {
    if (ev.target === $("confirm-modal")) closeConfirm(false);
  });

  $("edit-proj-cancel").addEventListener("click", () => $("edit-project-modal").classList.add("hidden"));
  $("edit-project-modal").addEventListener("click", (ev) => {
    if (ev.target === $("edit-project-modal")) $("edit-project-modal").classList.add("hidden");
  });
  $("edit-project-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const errEl = $("edit-project-error");
    errEl.classList.add("hidden");
    const pid = $("edit-proj-id").value;
    try {
      await api.updateProject(pid, {
        name: $("edit-proj-name").value.trim(),
        board_id: $("edit-proj-board").value,
        description: $("edit-proj-desc").value.trim(),
      });
      $("edit-project-modal").classList.add("hidden");
      toast("Project updated.");
      refreshUserAll();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // Single consolidated keyboard handler
  document.addEventListener("keydown", (ev) => {
    const tag = ((ev.target && ev.target.tagName) || "").toLowerCase();
    if (ev.key === "Escape") {
      if (!$("confirm-modal").classList.contains("hidden")) closeConfirm(false);
      else if (!$("edit-project-modal").classList.contains("hidden")) $("edit-project-modal").classList.add("hidden");
      else if (!$("maint-modal").classList.contains("hidden")) $("maint-modal").classList.add("hidden");
      else if (!$("admin-user-modal").classList.contains("hidden")) $("admin-user-modal").classList.add("hidden");
      else if (state.selectedJob && state.view === "jobs") {
        state.selectedJob = null;
        $("job-detail-panel").classList.add("hidden");
        renderJobs();
      }
      return;
    }
    if (ev.key === "/" && !["input", "textarea", "select"].includes(tag) && !$("user-portal").classList.contains("hidden")) {
      const targetId = state.view === "jobs" ? "job-search" : state.view === "projects" ? "project-search" : "";
      if (targetId && $(targetId)) {
        ev.preventDefault();
        $(targetId).focus();
      }
    }
  });

  // Auth tab switching
  document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.authMode = btn.dataset.authTab;
      document.querySelectorAll("[data-auth-tab]").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      const isReg = state.authMode === "register";
      $("auth-heading").textContent = isReg ? "Create Account" : "Sign in";
      $("auth-sub").textContent = isReg ? "Register a standard FPGA Nexus user account" : "Enter your FPGA Nexus account credentials";
      $("auth-submit").textContent = isReg ? "Create Account" : "Sign In";
      $("auth-reg-fields").classList.toggle("hidden", !isReg);
      $("pw-strength-wrap").classList.toggle("hidden", !isReg);
      $("auth-error").classList.add("hidden");
      $("auth-info").classList.add("hidden");
    });
  });

  $("btn-toggle-pw").addEventListener("click", () => {
    const pw = $("auth-password");
    const show = pw.type === "password";
    pw.type = show ? "text" : "password";
    $("btn-toggle-pw").textContent = show ? "Hide" : "Show";
    $("btn-toggle-pw").setAttribute("aria-label", show ? "Hide password" : "Show password");
  });

  $("auth-password").addEventListener("input", (ev) => {
    if (state.authMode === "register") updatePasswordStrength(ev.target.value);
    $("auth-error").classList.add("hidden");
  });
  $("auth-username").addEventListener("input", () => $("auth-error").classList.add("hidden"));

  $("auth-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const u = $("auth-username").value.trim();
    const p = $("auth-password").value;
    $("auth-error").classList.add("hidden");
    $("auth-info").classList.add("hidden");
    if (!/^[A-Za-z0-9][A-Za-z0-9_.\-]{2,47}$/.test(u)) {
      $("auth-error").textContent = "Username must be 3–48 ASCII chars (letters, digits, _, -, .), starting with alphanumeric.";
      $("auth-error").classList.remove("hidden");
      return;
    }
    if (p.length < 8) {
      $("auth-error").textContent = "Password must be at least 8 characters long.";
      $("auth-error").classList.remove("hidden");
      return;
    }
    const submitBtn = $("auth-submit");
    submitBtn.disabled = true;
    try {
      if (state.authMode === "register") {
        const regRes = await api.register(u, p, $("auth-fullname").value.trim(), $("auth-email").value.trim());
        if (regRes.pending_approval) {
          $("auth-info").textContent = "Account registered and awaiting administrator approval before you can sign in.";
          $("auth-info").classList.remove("hidden");
          $("auth-password").value = "";
          toast("Registration submitted for admin approval.");
          return;
        }
        toast("Account created. Signing you in…");
      }
      const session = await api.login(u, p);
      let policy = null;
      try {
        const meRes = await api.me();
        policy = meRes.policy || null;
      } catch (_) {
        policy = null;
      }
      $("auth-password").value = "";
      $("auth-password").type = "password";
      $("btn-toggle-pw").textContent = "Show";
      routeAuthenticated(session.user, policy);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").classList.remove("hidden");
    } finally {
      submitBtn.disabled = false;
    }
  });

  // User Portal nav & common actions
  $("u-btn-logout").addEventListener("click", handleLogout);
  document.querySelectorAll("[data-user-view]").forEach((btn) => {
    btn.addEventListener("click", () => setUserView(btn.dataset.userView));
  });
  document.querySelectorAll("[data-user-goto]").forEach((btn) => {
    btn.addEventListener("click", () => setUserView(btn.dataset.userGoto));
  });
  $("u-btn-refresh").addEventListener("click", async () => {
    const btn = $("u-btn-refresh");
    btn.classList.add("is-spinning");
    try {
      await refreshUserAll();
      if (state.view === "projects" && state.activeProjectId) {
        await openProjectFiles(state.activeProjectId, false);
      }
      if (state.view === "upload" && $("upload-project").value) {
        await loadUploadArtifacts($("upload-project").value);
      }
    } finally {
      setTimeout(() => btn.classList.remove("is-spinning"), 420);
    }
  });

  $("btn-dismiss-failed-attempt").addEventListener("click", () => {
    state.failedAttempt = null;
    renderLastSubmission();
  });

  $("btn-inspect-last-job").addEventListener("click", () => {
    if (!state.lastSubmittedJobId) return;
    const found = state.jobs.find((j) => j.job_id === state.lastSubmittedJobId);
    setUserView("jobs");
    if (found) {
      state.selectedJob = found;
      renderJobs();
      renderJobDetail(found);
    }
  });

  $("btn-close-job-detail").addEventListener("click", () => {
    state.selectedJob = null;
    $("job-detail-panel").classList.add("hidden");
    renderJobs();
  });
  $("btn-copy-job-id").addEventListener("click", () => {
    if (state.selectedJob) copyText("Job ID", state.selectedJob.job_id);
  });
  $("btn-copy-job-sha").addEventListener("click", () => {
    if (state.selectedJob) copyText("SHA-256", state.selectedJob.sha256);
  });
  $("btn-copy-job-logs").addEventListener("click", () => {
    const txt = $("job-logs-view") ? $("job-logs-view").textContent : "";
    if (txt) copyText("Logs", txt);
  });
  $("btn-copy-upload-job-logs").addEventListener("click", () => {
    const txt = $("upload-job-logs-view") ? $("upload-job-logs-view").textContent : "";
    if (txt) copyText("Logs", txt);
  });

  $("project-search").addEventListener("input", (ev) => {
    state.projectSearch = ev.target.value;
    renderProjects();
  });
  $("job-search").addEventListener("input", (ev) => {
    state.jobSearch = ev.target.value;
    renderJobs();
  });
  document.querySelectorAll("[data-job-filter]").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.jobFilter = pill.dataset.jobFilter;
      document.querySelectorAll("[data-job-filter]").forEach((p) => p.classList.toggle("active", p === pill));
      renderJobs();
    });
  });

  // Dropzone wiring helper
  function bindDropzone(zoneId, inputId, onFiles) {
    const zone = $(zoneId);
    const inp = $(inputId);
    if (!zone || !inp) return;
    inp.addEventListener("change", (ev) => {
      onFiles(ev.target.files);
      inp.value = "";
    });
    ["dragover", "dragenter"].forEach((t) =>
      zone.addEventListener(t, (ev) => {
        ev.preventDefault();
        zone.classList.add("drag");
      })
    );
    ["dragleave", "drop"].forEach((t) =>
      zone.addEventListener(t, (ev) => {
        ev.preventDefault();
        zone.classList.remove("drag");
      })
    );
    zone.addEventListener("drop", (ev) => {
      if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {
        onFiles(ev.dataTransfer.files);
      }
    });
  }

  bindDropzone("proj-create-dropzone", "proj-create-files", (files) => addQueuedCreateFiles(files));
  if ($("proj-board")) {
    $("proj-board").addEventListener("change", () => revalidateQueuedCreateFiles());
  }
  bindDropzone("proj-add-dropzone", "proj-add-files", async (files) => {
    if (!state.activeProjectId || state.isUploadingProjectFiles) return;
    state.isUploadingProjectFiles = true;
    $("proj-files-error").classList.add("hidden");
    try {
      const { uploaded, errors } = await uploadMultipleToProject(state.activeProjectId, files, {
        wrap: $("proj-upload-progress-wrap"),
        label: $("proj-upload-progress-label"),
        pct: $("proj-upload-progress-pct"),
        fill: $("proj-upload-progress-fill"),
      });
      if (uploaded > 0) toast(`Uploaded ${uploaded} bitstream file${uploaded === 1 ? "" : "s"}.`);
      if (errors.length) {
        $("proj-files-error").textContent = errors.join(" · ");
        $("proj-files-error").classList.remove("hidden");
      }
      await openProjectFiles(state.activeProjectId, false);
      if (state.uploadArtifactsProjectId === state.activeProjectId) {
        await loadUploadArtifacts(state.activeProjectId, state.selectedArtifactId);
      }
      refreshUserAll();
    } finally {
      state.isUploadingProjectFiles = false;
    }
  });

  $("btn-proj-files-close").addEventListener("click", () => {
    state.activeProjectId = null;
    state.activeProjectArtifacts = [];
    renderProjectFilesPanel();
    renderProjects();
  });
  $("btn-proj-files-use").addEventListener("click", () => {
    if (!state.activeProjectId) return;
    const pid = state.activeProjectId;
    setUserView("upload");
    $("upload-project").value = pid;
    loadUploadArtifacts(pid);
    renderUploadBanner();
  });

  // Create project (0, 1, or multiple optional bitstreams)
  $("u-project-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const errEl = $("project-error");
    errEl.classList.add("hidden");
    const btn = $("btn-create-project");
    btn.disabled = true;
    try {
      const created = await api.createProject({
        name: $("proj-name").value.trim(),
        board_id: $("proj-board").value,
        description: $("proj-desc").value.trim(),
      });
      const pid = created.project.project_id;
      const toUpload = state.queuedCreateFiles.map((q) => q.file);
      $("proj-name").value = "";
      $("proj-desc").value = "";
      state.queuedCreateFiles = [];
      renderQueuedCreateFiles();
      toast(`Project '${created.project.name}' created.`);
      await refreshUserAll();
      await openProjectFiles(pid, true);
      if (toUpload.length) {
        const { uploaded, errors } = await uploadMultipleToProject(pid, toUpload, {
          wrap: $("proj-upload-progress-wrap"),
          label: $("proj-upload-progress-label"),
          pct: $("proj-upload-progress-pct"),
          fill: $("proj-upload-progress-fill"),
        });
        if (uploaded > 0) toast(`Saved ${uploaded} bitstream file${uploaded === 1 ? "" : "s"} to project.`);
        if (errors.length) {
          $("proj-files-error").textContent = errors.join(" · ");
          $("proj-files-error").classList.remove("hidden");
        }
        await openProjectFiles(pid, false);
        await refreshUserAll();
      }
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    } finally {
      btn.disabled = false;
    }
  });

  // Upload & Program 5-step controls
  $("upload-board").addEventListener("change", () => {
    $("upload-error").classList.add("hidden");
    renderSelectOptions();
    renderUploadBanner();
    renderUploadArtifacts();
    updateSubmitButtonState();
  });

  $("btn-upload-reserve-board").addEventListener("click", async () => {
    const bid = $("upload-board").value;
    if (!bid) return;
    await handleReserve(bid);
  });

  $("upload-project").addEventListener("change", () => {
    $("upload-error").classList.add("hidden");
    state.selectedArtifactId = "";
    const pid = $("upload-project").value;
    loadUploadArtifacts(pid);
  });

  $("btn-go-project-files").addEventListener("click", () => {
    const pid = $("upload-project").value;
    setUserView("projects");
    if (pid) openProjectFiles(pid, true);
  });

  $("upload-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (state.isSubmittingJob) return;
    $("upload-error").classList.add("hidden");
    const boardId = $("upload-board").value;
    const projectId = $("upload-project").value;
    const artifactId = state.selectedArtifactId;
    if (!boardId) {
      $("upload-error").textContent = "Step 1: Select an available or reserved FPGA board.";
      $("upload-error").classList.remove("hidden");
      return;
    }
    if (!projectId) {
      $("upload-error").textContent = "Step 2: Select a project.";
      $("upload-error").classList.remove("hidden");
      return;
    }
    if (!artifactId) {
      $("upload-error").textContent = "Step 4: Select exactly one bitstream file from the project.";
      $("upload-error").classList.remove("hidden");
      return;
    }

    const selArt = state.uploadArtifacts.find((a) => a.artifact_id === artifactId) || null;
    state.isSubmittingJob = true;
    state.failedAttempt = null;
    state.pendingSubmission = {
      board_id: boardId,
      filename: selArt ? selArt.filename : "-",
      timestamp: new Date().toISOString(),
    };
    state.uploadLogsJobId = null;
    state.uploadLogsSig = null;
    const uploadHwNote = $("upload-hw-confirm-note");
    if (uploadHwNote) uploadHwNote.value = "";
    const submitBtn = $("btn-submit-job");
    submitBtn.disabled = true;
    const prevLabel = submitBtn.textContent;
    submitBtn.textContent = "Starting…";
    setStage("stage-1", "Verified", "badge-pass");
    setStage("stage-2", "Verified", "badge-pass");
    setStage("stage-3", "Checking…", "badge-info");
    setStage("stage-4", "Pending", "badge-muted");
    setStage("stage-5", "Pending", "badge-muted");
    setStage("stage-6", "Pending", "badge-muted");
    renderUploadLiveJob();
    const livePanel = $("upload-live-job-panel");
    if (livePanel && typeof livePanel.scrollIntoView === "function") {
      livePanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    try {
      const res = await api.submitJobFromArtifact(boardId, projectId, artifactId);
      state.pendingSubmission = null;
      state.failedAttempt = null;
      saveLastSubmittedJobId(res.job.job_id);
      if (!state.jobs.some((j) => j.job_id === res.job.job_id)) {
        state.jobs.unshift(res.job);
      }
      state.selectedJob = res.job;
      toast(`Job ${res.job.job_id.slice(0, 8)}… submitted (${res.dispatched ? "dispatched" : "queued"}) using '${res.job.filename}'.`);
      syncPipelineFromJob(res.job);
      renderLastSubmission();
      refreshUserAll();
    } catch (err) {
      state.pendingSubmission = null;
      const isNet = err.status === 0;
      state.failedAttempt = {
        board_id: boardId,
        filename: selArt ? selArt.filename : "-",
        timestamp: new Date().toISOString(),
        message: err.message || "Submission failed.",
        status: err.status == null ? -1 : err.status,
      };
      setStage("stage-3", isNet ? "Interrupted" : "Failed", isNet ? "badge-warn" : "badge-danger");
      setStage("stage-4", "Pending", "badge-muted");
      setStage("stage-5", "Pending", "badge-muted");
      setStage("stage-6", isNet ? "Unconfirmed" : "Failed", isNet ? "badge-muted" : "badge-danger");
      $("pipeline-note").textContent = isNet
        ? `Network interruption: ${err.message}. Check My Jobs before retrying.`
        : `Server rejected job: ${err.message}`;
      $("upload-error").textContent = err.message;
      $("upload-error").classList.remove("hidden");
      renderLastSubmission();
      toast(err.message, "error");
    } finally {
      state.pendingSubmission = null;
      state.isSubmittingJob = false;
      submitBtn.textContent = prevLabel;
      updateSubmitButtonState();
    }
  });

  async function handleCancelJob(job) {
    if (!job) return;
    const jid = job.job_id;
    const ok = await askConfirm("Cancel Programming Job", `Cancel queued/dispatched job ${jid.slice(0, 12)}…?`, "Cancel Job");
    if (!ok) return;
    try {
      await api.cancelJob(jid, "user_cancelled");
      toast(`Cancelled job ${jid.slice(0, 8)}…`);
      await refreshUserAll();
      if (state.view === "upload") renderUploadLiveJob({ forceLogFetch: true });
      if (state.selectedJob && state.selectedJob.job_id === jid) renderJobDetail(state.selectedJob, { forceLogFetch: true });
    } catch (err) {
      toast(err.message, "error");
    }
  }
  $("btn-cancel-job").addEventListener("click", () => handleCancelJob(state.selectedJob));
  $("btn-upload-cancel-job").addEventListener("click", () => handleCancelJob(getTrackedUploadJob()));

  async function submitHwConfirm(job, status, noteEl) {
    if (!job) return;
    if (status === "hardware_test_failed") {
      const ok = await askConfirm(
        "Report Hardware Failure",
        "Mark physical hardware verification as FAILED for this programming job?",
        "Report Failed"
      );
      if (!ok) return;
    }
    const jid = job.job_id;
    const note = noteEl ? (noteEl.value || "").trim() : "";
    try {
      await api.confirmJobHardware(jid, status, note);
      toast(`Recorded hardware verification: ${fmtHwLabel(status)}`);
      if (noteEl) noteEl.value = "";
      await refreshUserAll();
      const tracked = getTrackedUploadJob();
      if (tracked && tracked.job_id === jid) renderUploadLiveJob({ forceLogFetch: true });
      if (state.selectedJob && state.selectedJob.job_id === jid) renderJobDetail(state.selectedJob, { forceLogFetch: true });
    } catch (err) {
      toast(err.message, "error");
    }
  }
  $("btn-hw-pass").addEventListener("click", () => submitHwConfirm(state.selectedJob, "passed_user_visual_confirmation", $("hw-confirm-note")));
  $("btn-hw-fail").addEventListener("click", () => submitHwConfirm(state.selectedJob, "hardware_test_failed", $("hw-confirm-note")));
  $("btn-upload-hw-pass").addEventListener("click", () => submitHwConfirm(getTrackedUploadJob(), "passed_user_visual_confirmation", $("upload-hw-confirm-note")));
  $("btn-upload-hw-fail").addEventListener("click", () => submitHwConfirm(getTrackedUploadJob(), "hardware_test_failed", $("upload-hw-confirm-note")));

  // Account management
  $("acc-profile-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const errEl = $("acc-profile-error");
    errEl.classList.add("hidden");
    const btn = $("btn-save-profile");
    btn.disabled = true;
    try {
      const res = await api.updateAccount({
        full_name: $("acc-fullname").value.trim(),
        email: $("acc-email").value.trim(),
      });
      state.user = res.user;
      $("u-display-name").textContent = state.user.full_name || state.user.username;
      renderAccount();
      toast("Profile updated.");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    } finally {
      btn.disabled = false;
    }
  });

  $("acc-pw-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const errEl = $("acc-pw-error");
    errEl.classList.add("hidden");
    const cur = $("acc-pw-current").value;
    const nw = $("acc-pw-new").value;
    const cf = $("acc-pw-confirm").value;
    if (nw.length < 8) {
      errEl.textContent = "New password must be at least 8 characters long.";
      errEl.classList.remove("hidden");
      return;
    }
    if (nw !== cf) {
      errEl.textContent = "New password and confirmation do not match.";
      errEl.classList.remove("hidden");
      return;
    }
    const btn = $("btn-change-pw");
    btn.disabled = true;
    try {
      await api.changePassword(cur, nw);
      $("acc-pw-current").value = "";
      $("acc-pw-new").value = "";
      $("acc-pw-confirm").value = "";
      toast("Password updated. Other active sessions were revoked.");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    } finally {
      btn.disabled = false;
    }
  });

  // Boot
  (async function boot() {
    if (api.token) {
      try {
        const res = await api.me();
        routeAuthenticated(res.user, res.policy || null);
        return;
      } catch (_) {
        api.setToken(null);
      }
    }
    showAuth();
  })();
})();
