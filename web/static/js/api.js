/* FPGA Nexus API Client — reuses existing /api/v1/* endpoints cleanly */
(function () {
  "use strict";

  const TOKEN_KEY = "fpga_nexus_session_token";

  class NexusAPI {
    constructor() {
      this.token = sessionStorage.getItem(TOKEN_KEY) || null;
    }

    setToken(token) {
      this.token = token || null;
      if (this.token) {
        sessionStorage.setItem(TOKEN_KEY, this.token);
      } else {
        sessionStorage.removeItem(TOKEN_KEY);
      }
    }

    async request(method, path, body = null, auth = true) {
      const headers = { Accept: "application/json" };
      if (auth && this.token) {
        headers.Authorization = `Bearer ${this.token}`;
      }
      const opts = { method, headers };
      if (body !== null) {
        headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(body);
      }
      const res = await fetch(path, opts);
      let data = {};
      try {
        data = await res.json();
      } catch (_) {
        data = {};
      }
      if (!res.ok) {
        const err = data.error || {};
        const error = new Error(err.message || `HTTP ${res.status}`);
        error.status = res.status;
        error.code = err.code || "http_error";
        throw error;
      }
      return data;
    }

    _qs(params = {}) {
      const sp = new URLSearchParams();
      Object.entries(params).forEach(([k, v]) => {
        if (v !== undefined && v !== null && String(v) !== "") {
          sp.set(k, String(v));
        }
      });
      const q = sp.toString();
      return q ? `?${q}` : "";
    }

    // ---- Auth & Self-Account ----
    register(username, password, fullName = "", email = "") {
      const payload = { username, password };
      if (fullName) payload.full_name = fullName;
      if (email) payload.email = email;
      return this.request("POST", "/api/v1/auth/register", payload, false);
    }

    async login(username, password, ttlSeconds = 3600) {
      const data = await this.request(
        "POST",
        "/api/v1/auth/login",
        { username, password, ttl_seconds: ttlSeconds },
        false
      );
      this.setToken(data.token);
      return data;
    }

    async logout() {
      try {
        await this.request("POST", "/api/v1/auth/logout");
      } finally {
        this.setToken(null);
      }
    }

    async logoutAll() {
      try {
        return await this.request("POST", "/api/v1/auth/logout-all");
      } finally {
        this.setToken(null);
      }
    }

    sessionHeartbeat() {
      return this.request("POST", "/api/v1/auth/heartbeat", {});
    }

    me() {
      return this.request("GET", "/api/v1/auth/me");
    }

    getPolicy() {
      return this.request("GET", "/api/v1/account/policy");
    }

    updateAccount(payload) {
      return this.request("PATCH", "/api/v1/account", payload);
    }

    changePassword(currentPassword, newPassword) {
      return this.request("POST", "/api/v1/account/password", {
        current_password: currentPassword,
        new_password: newPassword,
      });
    }

    // ---- User Portal Endpoints ----
    listBoards() {
      return this.request("GET", "/api/v1/boards");
    }

    listBoardProfiles() {
      return this.request("GET", "/api/v1/board-profiles");
    }

    reserveBoard(boardId, ttlSeconds = 1800) {
      return this.request("POST", `/api/v1/boards/${encodeURIComponent(boardId)}/reserve`, {
        ttl_seconds: ttlSeconds,
      });
    }

    releaseBoard(boardId) {
      return this.request("POST", `/api/v1/boards/${encodeURIComponent(boardId)}/release`, {});
    }

    listProjects() {
      return this.request("GET", "/api/v1/projects");
    }

    getProject(projectId) {
      return this.request("GET", `/api/v1/projects/${encodeURIComponent(projectId)}`);
    }

    createProject(payload) {
      return this.request("POST", "/api/v1/projects", payload);
    }

    updateProject(projectId, payload) {
      return this.request("PATCH", `/api/v1/projects/${encodeURIComponent(projectId)}`, payload);
    }

    deleteProject(projectId) {
      return this.request("DELETE", `/api/v1/projects/${encodeURIComponent(projectId)}`);
    }

    listProjectArtifacts(projectId) {
      return this.request("GET", `/api/v1/projects/${encodeURIComponent(projectId)}/artifacts`);
    }

    getProjectArtifact(projectId, artifactId) {
      return this.request(
        "GET",
        `/api/v1/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(artifactId)}`
      );
    }

    deleteProjectArtifact(projectId, artifactId) {
      return this.request(
        "DELETE",
        `/api/v1/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(artifactId)}`
      );
    }

    async uploadProjectArtifact(projectId, file, onProgress = null) {
      const buffer = await file.arrayBuffer();
      const sha256 = await this.sha256Hex(buffer);
      return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", `/api/v1/projects/${encodeURIComponent(projectId)}/artifacts`, true);
        xhr.setRequestHeader("Authorization", `Bearer ${this.token}`);
        xhr.setRequestHeader("Content-Type", "application/octet-stream");
        xhr.setRequestHeader("X-Filename", file.name);
        xhr.setRequestHeader("X-Bitstream-SHA256", sha256);
        if (typeof onProgress === "function") {
          onProgress(0, buffer.byteLength);
          xhr.upload.addEventListener("progress", (ev) => {
            if (ev.lengthComputable && ev.total > 0) {
              onProgress(ev.loaded, ev.total);
            }
          });
        }
        xhr.addEventListener("load", () => {
          let data = {};
          try {
            data = JSON.parse(xhr.responseText || "{}");
          } catch (_) {
            data = {};
          }
          if (xhr.status >= 200 && xhr.status < 300) {
            if (typeof onProgress === "function") onProgress(buffer.byteLength, buffer.byteLength);
            resolve(data);
            return;
          }
          const err = data.error || {};
          const error = new Error(err.message || `Upload failed (${xhr.status})`);
          error.status = xhr.status;
          error.code = err.code || "upload_error";
          reject(error);
        });
        xhr.addEventListener("error", () => {
          const error = new Error("Network error during bitstream upload.");
          error.status = 0;
          error.code = "network_error";
          reject(error);
        });
        xhr.addEventListener("abort", () => {
          const error = new Error("Bitstream upload was aborted.");
          error.status = 0;
          error.code = "upload_aborted";
          reject(error);
        });
        xhr.send(buffer);
      });
    }

    submitJobFromArtifact(boardId, projectId, artifactId) {
      return this.request("POST", "/api/v1/jobs/from-artifact", {
        board_id: boardId,
        project_id: projectId,
        artifact_id: artifactId,
      });
    }

    listJobs() {
      return this.request("GET", "/api/v1/jobs");
    }

    getJob(jobId) {
      return this.request("GET", `/api/v1/jobs/${encodeURIComponent(jobId)}`);
    }

    getJobLogs(jobId) {
      return this.request("GET", `/api/v1/jobs/${encodeURIComponent(jobId)}/logs`);
    }

    cancelJob(jobId, reason = "user_cancelled") {
      return this.request("POST", `/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`, { reason });
    }

    confirmJobHardware(jobId, status, note = "") {
      return this.request("POST", `/api/v1/jobs/${encodeURIComponent(jobId)}/hardware-confirm`, {
        status,
        note,
      });
    }

    scanBoard(boardId) {
      return this.request("POST", `/api/v1/boards/${encodeURIComponent(boardId)}/scan`, {});
    }

    listGateways() {
      return this.request("GET", "/api/v1/gateways");
    }

    async sha256Hex(arrayBuffer) {
      if (window.crypto && window.crypto.subtle) {
        const digest = await window.crypto.subtle.digest("SHA-256", arrayBuffer);
        return Array.from(new Uint8Array(digest))
          .map((b) => b.toString(16).padStart(2, "0"))
          .join("");
      }
      throw new Error("Web Crypto SHA-256 unavailable; serve over HTTPS or localhost.");
    }

    async submitBitstream(boardId, file, projectId = "") {
      const buffer = await file.arrayBuffer();
      const sha256 = await this.sha256Hex(buffer);
      const onProgress = typeof this.onUploadProgress === "function" ? this.onUploadProgress : null;
      return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", "/api/v1/jobs", true);
        xhr.setRequestHeader("Authorization", `Bearer ${this.token}`);
        xhr.setRequestHeader("Content-Type", "application/octet-stream");
        xhr.setRequestHeader("X-Board-Id", boardId);
        xhr.setRequestHeader("X-Filename", file.name);
        xhr.setRequestHeader("X-Bitstream-SHA256", sha256);
        if (projectId) {
          xhr.setRequestHeader("X-Project-Id", projectId);
        }
        if (onProgress) {
          onProgress(0, buffer.byteLength);
          xhr.upload.addEventListener("progress", (ev) => {
            if (ev.lengthComputable && ev.total > 0) {
              onProgress(ev.loaded, ev.total);
            }
          });
        }
        xhr.addEventListener("load", () => {
          let data = {};
          try {
            data = JSON.parse(xhr.responseText || "{}");
          } catch (_) {
            data = {};
          }
          if (xhr.status >= 200 && xhr.status < 300) {
            if (onProgress) onProgress(buffer.byteLength, buffer.byteLength);
            resolve(data);
            return;
          }
          const err = data.error || {};
          const error = new Error(err.message || `Upload failed (${xhr.status})`);
          error.status = xhr.status;
          error.code = err.code || "upload_error";
          reject(error);
        });
        xhr.addEventListener("error", () => {
          const error = new Error("Network error during bitstream upload.");
          error.status = 0;
          error.code = "network_error";
          reject(error);
        });
        xhr.addEventListener("abort", () => {
          const error = new Error("Bitstream upload was aborted.");
          error.status = 0;
          error.code = "upload_aborted";
          reject(error);
        });
        xhr.send(buffer);
      });
    }

    listAudit(limit = 100) {
      return this.request("GET", `/api/v1/audit?limit=${encodeURIComponent(limit)}`);
    }

    // ---- Admin Portal Endpoints (server-enforced admin role) ----
    adminDashboard() {
      return this.request("GET", "/api/v1/admin/dashboard");
    }

    adminAnalytics() {
      return this.request("GET", "/api/v1/admin/analytics");
    }

    adminListUsers(params = {}) {
      return this.request("GET", `/api/v1/admin/users${this._qs(params)}`);
    }

    adminGetUser(userId) {
      return this.request("GET", `/api/v1/admin/users/${encodeURIComponent(userId)}`);
    }

    adminUserAction(userId, action) {
      return this.request(
        "POST",
        `/api/v1/admin/users/${encodeURIComponent(userId)}/${encodeURIComponent(action)}`,
        {}
      );
    }

    adminSetUserRole(userId, role) {
      return this.request("POST", `/api/v1/admin/users/${encodeURIComponent(userId)}/role`, { role });
    }

    adminListReservations(params = {}) {
      return this.request("GET", `/api/v1/admin/reservations${this._qs(params)}`);
    }

    adminCancelReservation(reservationId) {
      return this.request(
        "POST",
        `/api/v1/admin/reservations/${encodeURIComponent(reservationId)}/cancel`,
        {}
      );
    }

    adminListBoards() {
      return this.request("GET", "/api/v1/admin/boards");
    }

    adminSetBoardMaintenance(boardId, enabled, note = "") {
      return this.request(
        "POST",
        `/api/v1/admin/boards/${encodeURIComponent(boardId)}/maintenance`,
        { enabled: Boolean(enabled), note: String(note || "") }
      );
    }

    adminListJobs(params = {}) {
      return this.request("GET", `/api/v1/admin/jobs${this._qs(params)}`);
    }

    adminListProjects() {
      return this.request("GET", "/api/v1/admin/projects");
    }

    adminGetSettings() {
      return this.request("GET", "/api/v1/admin/settings");
    }

    adminUpdateSettings(patch) {
      return this.request("PATCH", "/api/v1/admin/settings", patch);
    }

    adminListAudit(params = {}) {
      return this.request("GET", `/api/v1/admin/audit${this._qs(params)}`);
    }

    adminListSlots() {
      return this.request("GET", "/api/v1/admin/slots");
    }

    adminCreateSlot(payload) {
      return this.request("POST", "/api/v1/admin/slots", payload);
    }

    adminUpdateSlot(slotId, patch) {
      return this.request("PATCH", `/api/v1/admin/slots/${encodeURIComponent(slotId)}`, patch);
    }

    adminDeleteSlot(slotId) {
      return this.request("DELETE", `/api/v1/admin/slots/${encodeURIComponent(slotId)}`);
    }

    adminListBaselines() {
      return this.request("GET", "/api/v1/admin/baselines");
    }

    adminListManualChecklists(boardFamily = "") {
      return this.request("GET", `/api/v1/admin/manual-checklists${this._qs(boardFamily ? { board_family: boardFamily } : {})}`);
    }

    adminListQuarantineResolutions(boardId = "") {
      return this.request("GET", `/api/v1/admin/quarantine-resolutions${this._qs(boardId ? { board_id: boardId } : {})}`);
    }

    adminListManualVerifications(params = {}) {
      return this.request("GET", `/api/v1/admin/manual-cleanup-verifications${this._qs(params)}`);
    }

    adminTriggerCleanup(boardId, reason = "") {
      return this.request(
        "POST",
        `/api/v1/admin/boards/${encodeURIComponent(boardId)}/cleanup`,
        { reason: String(reason || "") }
      );
    }

    adminResolveQuarantine(boardId, payload) {
      return this.request(
        "POST",
        `/api/v1/admin/boards/${encodeURIComponent(boardId)}/quarantine/resolve`,
        payload
      );
    }

    adminSubmitManualCleanup(boardId, payload) {
      return this.request(
        "POST",
        `/api/v1/admin/boards/${encodeURIComponent(boardId)}/manual-cleanup-verify`,
        payload
      );
    }

    adminApproveManualCleanup(verificationId, decision = "approve", reason = "") {
      return this.request(
        "POST",
        `/api/v1/manual-cleanup-verifications/${encodeURIComponent(verificationId)}/approve`,
        { decision: String(decision || "approve"), reason: String(reason || "") }
      );
    }

    async adminDownloadCsv(kind) {
      const allowed = ["users", "jobs", "reservations", "audit"];
      if (!allowed.includes(kind)) {
        throw new Error(`Unsupported report type '${kind}'`);
      }
      const headers = { Accept: "text/csv" };
      if (this.token) {
        headers.Authorization = `Bearer ${this.token}`;
      }
      const res = await fetch(`/api/v1/admin/reports/${encodeURIComponent(kind)}.csv`, {
        method: "GET",
        headers,
      });
      if (!res.ok) {
        let msg = `Export failed (${res.status})`;
        try {
          const data = await res.json();
          if (data && data.error && data.error.message) msg = data.error.message;
        } catch (_) {
          // ignore non-JSON error
        }
        throw new Error(msg);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      try {
        const a = document.createElement("a");
        a.href = url;
        a.download = `fpga-nexus-${kind}.csv`;
        document.body.appendChild(a);
        a.click();
        a.remove();
      } finally {
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    }
  }

  window.NexusAPI = NexusAPI;
})();
