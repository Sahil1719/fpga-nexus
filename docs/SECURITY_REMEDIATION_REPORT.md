# FPGA Nexus — Security Remediation Report

**Date:** 2026-12-23  
**Baseline Tag:** `pre-security-audit-baseline` (`1be5640`)

All confirmed Critical/High/Medium code-level vulnerabilities identified in [SECURITY_AUDIT_REPORT.md](file:///home/sahiln/fpga-nexus/docs/SECURITY_AUDIT_REPORT.md) were fixed minimally without changing the existing USB-JTAG programming architecture, auth flow, DB schema, or institutional network configuration.

## Fixes Applied

### 1. `common/security.py` — SEC-01
- **`verify_password()`:** Bounded `scrypt` cost parameters (`1024 <= n <= 131072`, power-of-2; `1 <= r <= 16`; `1 <= p <= 8`), enabled `validate=True` base64 decoding, enforced `len(salt) >= 16` and `len(expected) in (32, 64)`.
- **`dummy_verify_password()`:** Added random-salt dummy `scrypt` check invoked on non-existent usernames to equalize login timing.
- **`generate_self_signed_tls_cert()`:** Writes private keys atomically with `os.open(..., O_WRONLY | O_CREAT | O_TRUNC, 0o600)` to remove the brief umask window before `chmod(0o600)`.

### 2. `server/db.py` — SEC-02, SEC-04, SEC-05, SEC-06, SEC-08, SEC-13
- **`_tighten_mode()`:** Sets `0o700` on `bitstreams_dir` and `project_artifacts_dir`, and `0o600` on `central.db` (only when owned by current process user and non-symlink).
- **`login()`:** Calls `dummy_verify_password()` when username does not exist.
- **`upsert_board_status()`:** Validates `board_id` (`SAFE_ID_RE`), allowlists `operational_status` and `programming_state`, truncates/sanitizes strings, and **blocks cross-gateway takeover** when an existing board's owning gateway is currently `online` (audited as `board_hijack_blocked`).
- **`update_job_from_gateway()`:** Enforces `ALLOWED_GATEWAY_JOB_STATUSES` and `ALLOWED_HW_TEST_STATUSES`, validates integer `return_code`, and makes terminal job states (`cancelled`, `programmed`, `failed`) immutable from gateway updates.
- **`create_project_artifact()`:** Enforces per-project quotas (`MAX_ARTIFACTS_PER_PROJECT = 100`, `MAX_BYTES_PER_PROJECT = 512 MiB`).
- **`_csv_safe()`:** Also neutralizes formula characters preceded by whitespace (e.g., `"  =CMD()"`).

### 3. `server/app.py` — SEC-02, SEC-03, SEC-04, SEC-05, SEC-06, SEC-07
- **`SlidingWindowLimiter`:** Added stale-entry pruning and `max_keys=4096` eviction bound.
- **`NexusServer`:** Added `upload_user_limiter` (`30/min` per user) applied to `/api/v1/jobs`, `/api/v1/jobs/from-artifact`, and `/api/v1/projects/{id}/artifacts`.
- **`NexusRequestHandler`:** Masked `Server:` header (`FPGA-Nexus`, empty `sys_version`), set `timeout = 30` (slowloris mitigation), enforced `Content-Type: application/json` on non-empty JSON bodies (`415`), added null-byte guard to `do_DELETE()`, wrapped integer `?limit=` parsing safely (`400 invalid_limit`), and rejected `/`, `\`, and `\x00` in `X-Filename` on `_handle_job_submit()`.
- **`GET /api/v1/gateway/jobs/{id}/bitstream`:** Rejects symlinks, validates `resolve().relative_to(bitstreams_dir.resolve())`, and sends security headers + `Cache-Control: no-store`.
- **`_handle_gateway_ws()`:** Validates `Sec-WebSocket-Version: 13` and 16-byte base64 `Sec-WebSocket-Key`, bounds `outbox` (`maxsize=256`), validates `job_update`/`job_result` IDs, status/hw allowlists, integer `return_code`, and error message lengths.

### 4. `gateway/services/remote_client.py` & `gateway/services/job_manager.py` — SEC-03, SEC-04, SEC-08
- **`_download_bitstream()`:** Replaced prefix check with strict `SAFE_DOWNLOAD_PATH_RE` regex (`^/api/v1/gateway/jobs/[A-Za-z0-9][A-Za-z0-9_-]{0,63}/bitstream$`).
- **Bounded queues & threads:** `_outbox` (`maxsize=512`), `_intake_queues` (`maxsize=64`), and non-blocking `_scan_lock.acquire(blocking=False)` in `_handle_board_scan()` before spawning a scan thread.
- **`GatewayJobManager`:** Enforces `0o600` on `gateway.db` when owned by current user.

## Unresolved / Deferred Items (Require Ops or IT Decision)
- **SEC-08 (Git history):** Historical `data/*.db` and `data/logs/programming.log` remain tracked in Git; do not rewrite history without explicit team agreement.
- **SEC-09 (Production TLS):** Replace self-signed `lan_dev.crt` with an Institutional/IT CA-issued certificate before production deployment.
- **SEC-10 (Offline tool/lockfile setup):** Add a pinned `requirements.txt` if external Python packages are introduced later; track Ubuntu 24.04 security updates for `cryptography`.
- **SEC-11 (`sessionStorage` token):** Acceptable for LAN PoC with strict CSP; migrate to `HttpOnly; Secure; SameSite=Strict` cookies + CSRF token for public multi-tenant production.
