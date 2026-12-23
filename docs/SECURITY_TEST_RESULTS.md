# FPGA Nexus — Security Test Results

**Date:** 2026-12-23  
**Baseline Tag:** `pre-security-audit-baseline` (`1be5640`)  
**Interpreter:** `/usr/bin/python3` (Python 3.12 on Ubuntu 24.04.5 LTS)

---

## 1. Full Automated Regression & Security Suite

**Command:**
```bash
/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v
```

**Result:** `Ran 127 tests in 216.388s` — **`OK`** (0 failures, 0 errors, 0 skipped).

| Test Module | Count | Security / Functional Coverage |
|---|---:|---|
| `test_board_availability_detection` | 7 | Offline/disconnected/stale-heartbeat boards, strict reservation & job gating |
| `test_m11_m12_web_api` | 9 | Project CRUD, cross-user isolation, upload project linkage, static path traversal, CSP/security headers |
| `test_m3_programmer` | 24 | Bitstream validation, traversal, allowlist, `shell=False`, cross-process `flock`, SHA-256 & JTAG mismatch |
| `test_m4_job_manager` | 7 | Serialized FIFO execution, invalid/duplicate job IDs, cancel guards, failure logging |
| `test_m5_board_manager` | 4 | Single-board lock, busy/offline rejection, board state transitions |
| `test_m6_gateway_server` | 2 | Local gateway server safety and API checks |
| `test_m7_host_server` | 3 | Host client / server framing and validation |
| `test_m8_auth_reservation` | 3 | Authentication, bearer session lifecycle, reservation exclusivity |
| `test_m9_e2e_remote_access` | 1 | End-to-end TLS remote upload & programming flow |
| `test_new_arch_gateway_hardening` | 9 | Process-group termination, timeouts, USB selector safety, FIFO queueing |
| `test_new_arch_step_c_api` | 4 | Job cancellation, logs, hardware confirmation, board scan, gateway status |
| `test_portal_rbac_and_admin` | 8 | User/Admin portal RBAC, self-lockout & last-admin guard, audit logging, suspension |
| `test_project_bitstream_library` | 5 | Persistent artifact storage, ownership isolation, invalid extensions, duplicates, truncated uploads |
| `test_security_audit_hardening` | 8 | New security audit regression suite (`SEC-01`–`SEC-08`, detailed below) |
| `test_security_sqli_hardening` | 3 | Parameterized SQLite queries and SQLi payload rejection across auth/projects/admin |
| `test_step_e3a_tls_validation` | 5 | Expired/not-yet-valid certs, chain validation, hostname mismatch, TLS 1.1 rejection |
| `test_step_e3b_tls_hardening` | 5 | Pre-bind `SSLContext` failure, SIGHUP reload & rollback, non-loopback HTTP refusal, IPv6 Host |
| `test_step_e_bitstream_retention` | 2 | TTL/quota/orphan cleanup, active-job protection, `410` after purge |
| `test_step_e_runtime_config` | 5 | Data-dir isolation, SIGTERM clean shutdown, systemd unit security lint |
| `test_step_e_token_management` | 5 | `0600` token files, precedence, strict mode, log redaction, CLI provisioning |
| `test_step_e_usb_inventory_and_tls` | 3 | Inventory validation, shared-serial fail-closed behavior, TLS policy & HSTS |
| `test_ui_refinements_and_local_gw` | 5 | Per-user `sessionStorage` isolation, cache-busting headers, `--with-local-gateway` lifecycle |
| **Total** | **127** | **127 PASS / 0 FAIL / 0 ERROR** |

> **Expected negative-test output observed:**
> - `test_step_e3a_tls_validation`: `DeprecationWarning: ssl.TLSVersion.TLSv1_1 is deprecated` while intentionally testing rejection of TLS 1.1 clients.
> - `test_8_9_10_invalid_ext_duplicates_and_incomplete_uploads`: `server.db.ServerStoreError: Connection ended before Content-Length bytes received` traceback printed by `socketserver` when the test closes a truncated TLS upload mid-stream (confirms server aborts incomplete upload cleanly).

---

## 2. New Security Audit Regression Suite (`tests/test_security_audit_hardening.py`)

| Test | Findings Covered | Verification Summary |
|---|---|---|
| `test_sec01_scrypt_cost_bounds_and_key_file_mode` | SEC-01, SEC-08 | `server.key` & `central.db` are `0600`, `bitstreams/` & `project_artifacts/` are `0700`; tampered `scrypt` hashes with `N=2^24`, non-power-of-2 `N`, `r=99`, `p=99`, or 3-byte salt fail closed quickly. |
| `test_sec02_gateway_status_allowlist_and_terminal_immutability` | SEC-02 | Cancelled job rejects spoofed gateway overwrite to `programmed`; invalid status/`hardware_test_status` strings rejected; secondary gateway `gw-2` cannot mutate `gw-1`'s job. |
| `test_sec03_symlink_download_blocked_and_gateway_download_path_regex` | SEC-03 | `SAFE_DOWNLOAD_PATH_RE` rejects traversal, query strings, fragments, and absolute URLs; symlink inside `bitstreams_dir` pointing outside returns `404` and leaks zero bytes. |
| `test_sec04_limiter_memory_bound_server_banner_and_invalid_limits` | SEC-04, SEC-07 | `SlidingWindowLimiter` caps tracked keys at `max_keys`; `Server:` header omits `Python`; non-JSON `Content-Type` returns `415`; non-integer `?limit=` returns `400`; `%00` in `DELETE` returns `400`. |
| `test_sec05_cross_gateway_board_hijack_blocked_and_ws_key_validated` | SEC-05 | Online `gw-1` board cannot be hijacked by `gw-2` (audited as `board_hijack_blocked`); malformed `Sec-WebSocket-Key` returns `400`; unauthenticated `/ws/gateway` upgrade is rejected. |
| `test_sec06_filename_traversal_on_jobs_and_csv_leading_space_formula` | SEC-06, SEC-07 | `../evil.bit`, `dir/evil.bit`, `dir\evil.bit` in `X-Filename` return `400`; `_csv_safe()` prefixes `'`, neutralizing `"  =CMD()"`, `"+1234"`, and `"\t@evil"`. |
| `test_sec07_command_injection_selectors_and_xss_payload_safety` | SEC-07, Gateway | Shell metacharacters/traversal rejected by `validate_busdev_num`, `validate_ftdi_serial`, `validate_usb_path`; `build_openfpgaloader_command` returns fixed argv list; `<script>` project name returned as JSON with `X-Content-Type-Options: nosniff`. |
| `test_sec08_unauthenticated_and_privilege_escalation_blocked` | Auth / RBAC | Unauthenticated `GET` to `/api/v1/boards`, `/api/v1/projects`, `/api/v1/jobs`, `/api/v1/admin/dashboard`, `/api/v1/gateways` returns `401`; self-registration passing `"role": "admin"` still yields `"role": "user"`. |

---

## 3. Live Hardened Server Verification (Post-Restart)

The live development server was restarted on `https://10.240.158.21:8443` with `--with-local-gateway` using the hardened code and verified with strict TLS (`cafile=data/server/tls/lan_dev.crt`):

| Check | Result |
|---|---|
| `GET /health` | `200`, `Server: FPGA-Nexus `, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` |
| `GET /` | `200`, `Server: FPGA-Nexus `, `Cache-Control: no-cache`, CSP present, `nosniff` |
| `GET /static/{css/styles.css,js/api.js,js/admin.js,js/app.js}?v=20261223.2` | All `200`, `Server: FPGA-Nexus `, `Cache-Control: public, max-age=300`, CSP present, `nosniff` |
| Unauthenticated `GET /api/v1/{projects/test-id/artifacts,jobs/from-artifact,boards,admin/dashboard}` | All `401` |
| Gateway status (`central.db`) | `gw-local-01`: `online` |
| Live DB record integrity (read-only) | `users=3`, `projects=1`, `project_artifacts=0`, `remote_jobs=2`, `reservations=2`, `audit_log=38` |
| Runtime file/dir permissions | `600 data/gateway.db`, `600 data/server/central.db`, `700 data/server/bitstreams`, `700 data/server/project_artifacts` |

*Note: Destructive load/DoS tests were NOT executed against the live IIT LAN server.*

---

## 4. Offline Tooling Availability

The following external static/dependency scanners were **not installed** in the offline environment and therefore could not be run: `bandit`, `semgrep`, `pip-audit`, `safety`, `ruff`, `flake8`, `shellcheck`, `node`. Verification relied on full manual source review, targeted static pattern scans, Python `unittest` regression/security suites, and live HTTPS checks.
