# FPGA Nexus — Legacy SSH Retirement Approval Report (Step D Gate — Final Review)

**Date:** 2026-12-22  
**Status:** **AWAITING EXPLICIT USER APPROVAL — NO SSH FILES, ROUTES, TABLES, UI ELEMENTS, OR NETWORKMANAGER PROFILES HAVE BEEN MODIFIED OR DELETED**  
**Rollback Checkpoints:** Git tags `pre-step-b-baseline` (`806bf91`) and `post-step-c` (`65c126c`).

---

## 1. Final Review Corrections Applied

Exhaustive dependency grepping across `common/`, `gateway/`, `host/`, `server/`, `web/`, and `tests/` identified four items tightened since the initial draft:

1. `web/index.html` `<script src="/static/js/terminal.js">` moved from line `565` to **`596`** after Step C HTML additions (also line `249` Security Posture bullet references WS terminal tickets).
2. **`web/static/css/styles.css:623–671`** contains orphaned browser terminal CSS (`.terminal-panel`, `.terminal-toolbar`, `.terminal-status-group`, `.terminal-actions`, `.terminal-mount`) to remove during Step D.
3. **`server/db.py:35,1206`** defines `SAFE_SSH_USER_RE` (only used by `create_ssh_session`), and **`server/app.py:143–146, 627`** calls `expire_ssh_sessions()`, `ssh_coordinator.sweep_idle()`, and `_sync_terminal_evictions()` inside `_sweep_loop` and `release_board`.
4. **`web/static/js/app.js:218`** calls `api.listSessions()` inside `refreshAll()`'s `Promise.all(...)` — backend `/api/v1/sessions` and frontend `app.js` **must** be updated in the same Step D commit or `refreshAll()` would throw `404`.

---

## 2. Dependency Analysis

### A. Active Core — Zero SSH Dependencies (100% Independent)

Verified via full-text grep on 2026-12-22 — **zero** imports or calls to `ssh_coordinator`, `ssh_sessions`, `terminal.js`, `/api/v1/sessions`, or `/ws/terminal`:

- `gateway/hardware/detector.py`
- `gateway/services/programmer.py` (only `start_new_session=True`, POSIX process group)
- `gateway/services/job_manager.py`
- `gateway/services/board_manager.py`
- `gateway/services/remote_client.py`
- `gateway/agent.py`, `gateway/config.py`
- `common/bitstream.py`, `common/security.py`, `common/ws.py`
- `host/client.py`

The new USB-JTAG programming pipeline operates **completely independently** of SSH, PYNQ Linux, microSD, or a second Ethernet NIC.

### B. Completely Obsolete Components (Safe to Remove After Approval)

| Component | File / Lines | External Callers |
|---|---|---|
| Gateway SSH module | `gateway/services/ssh_coordinator.py` (399 lines) | `server/app.py` (hooked), `tests/test_m10_ssh_architecture.py` |
| Browser terminal JS | `web/static/js/terminal.js` (209 lines) | `web/index.html:596`, `web/static/js/app.js:989`, `tests/test_m11_m12_web_api.py:64` |
| Terminal CSS | `web/static/css/styles.css:623–671` | `#view-terminal` markup only |
| Legacy test modules | `tests/test_m10_ssh_architecture.py` (93 lines), `tests/test_m14_sessions_terminal.py` (204 lines) | None |
| Optional OS profile | NM `fpga-nexus-boards` (`bcd1fd62-...`, `enx00e04c0f51a8`) | OS-level only (adapter unplugged) |

### C. Shared Active Files Containing Entangled SSH Hooks (Edit Atomically in Step D)

| Shared File | Active Functionality (KEEP) | SSH-Only Hooks (REMOVE in Step D) |
|---|---|---|
| `common/boards.py` | `SUPPORTED_BOARDS["pynq_z2"]`, `0403:6010`, `xc7z020clg400-1`, `access_modes=("jtag_sram",)` | Lines `32–37`, `65`, `67–71`, `"direct_ssh"` in line `72` |
| `server/app.py` | Auth, boards, reserve/release, scan, projects, jobs, logs, cancel, HW confirm, gateways, audit, `/ws/gateway` | Lines `33`, `103`, `109–113`, `143–144`, `146`, `167`, `169–178`, `389`, `426–434`, `627`, `646–674`, `977–1066` (`terminal_stop_events`, `_sync_terminal_evictions`) |
| `server/db.py` | `users`, `sessions` (auth!), `hosts`, `gateways`, `boards`, `reservations`, `remote_jobs`, `job_events`, `projects`, `audit_log` | Line `35` (`SAFE_SSH_USER_RE`), calls at `615` & `748`, board fields `655–658`, methods `1178–1378` (**keep `ssh_sessions` table schema at line `205` dormant** so old DBs stay readable) |
| `web/index.html` | Auth, Dashboard, Boards, Gateways (admin), Projects/Upload, Jobs/Logs/Cancel/HW-Confirm, Audit (admin) | Lines `66–67`, `141–143`, `167` wording, `171`, `181–182`, `189`, `209–211`, `235–238`, `249`, `310`, `467–552`, `596` |
| `web/static/js/api.js` | All auth, board, scan, gateway, project, job, log, cancel, HW-confirm, audit methods | Lines `175–190` (`listSessions`, `createSession`, `issueSessionTicket`, `terminateSession`) |
| `web/static/js/app.js` | Full SPA lifecycle, polling, board/job/project/audit flows | `state.sessions` (`16`), `VIEW_META.terminal` (`35`), **`api.listSessions()` (`218`)**, `hasActiveSess` (`272,275`), `ssh_status`/`ssh_supported`/`has_linux_ps` (`344,441,485,566,574,646–647`), `renderSessions`/`attachSession`/`terminateSession` (`828–972`), `new NexusTerminal` (`989`), SSH form/chip listeners (`1233–1304`) |
| `tests/test_m11_m12_web_api.py` | Asset, CSP, traversal, projects, `X-Project-Id` tests | Line `64` (`terminal.js`), lines `89` & `93` (`ssh_supported`, `ssh_status`) |
| `tests/test_security_sqli_hardening.py` | SQLi, PRAGMAs, rate limiting, security headers | Lines `108–119` (retarget bad-type/SQLi tests to `/api/v1/jobs/{id}/cancel` or `/hardware-confirm`) |

> **Note:** Do **not** confuse auth table `sessions` (`token_hash`, `authenticate_session`, `cleanup_expired_sessions`, `sessionStorage`) with deprecated `ssh_sessions`. Auth `sessions` stays 100% intact.

---

## 3. Complete 12-Step End-to-End Testing Plan (New USB-JTAG Architecture)

Target test environment: `/usr/bin/python3` (`3.12.3`), central server with TLS 1.2+, gateway agent connected outbound via `wss://.../ws/gateway`, physical PYNQ-Z2 (`0403:6010`, `JP4=JTAG`).

| # | Stage | Action / Endpoint | Automated Today | Live HW Verified | Pass Criteria |
|---|---|---|---|---|---|
| 1 | User login | `POST /api/v1/auth/login` (valid, wrong pw, 429 throttle) + `GET /api/v1/auth/me` | YES (`test_m8`, `test_security`) | Loopback TLS only | `200` + opaque Bearer token (stored SHA-256 hashed in DB, `sessionStorage` in browser); wrong pw → `401`; burst → `429` |
| 2 | Board availability | `GET /api/v1/boards` + admin `GET /api/v1/gateways` + `POST /api/v1/boards/pynq_z2/scan` | YES (`test_m5`, `test_m6`, `test_step_c`) | Live `gateway.agent scan` PASS | Shows `usb_detected: true`, `jtag_detected: true`, `operational_status: "operational"`, `availability: "available"`, `usb_identity.busdev_num`, zero `token_hash` leak |
| 3 | Board reservation | `POST /api/v1/boards/pynq_z2/reserve` (Alice); repeat by Bob; check expiry | YES (`test_m8`) | M9 E2E (2026-12-19) | Alice gets `200` (`reserved`); Bob gets `409 already_reserved`; partial UNIQUE index prevents double booking |
| 4 | Bitstream upload | `POST /api/v1/jobs` (`nexus_blink.bit`, `X-Bitstream-SHA256`, optional `X-Project-Id`); test bad hash/part/non-owner | YES (`test_m7`, `test_m11_m12`) | M9 E2E (2026-12-19) | Valid upload returns `202` + updates selected project `last_bitstream_*`; bad hash/wrong part/unreserved → `400`/`403` without altering project metadata |
| 5 | Gateway reception | Outbound WSS `job_assign` → HTTPS `GET /api/v1/gateway/jobs/{id}/bitstream` → `data/jobs/{id}.bit.part` → atomic rename | YES (`test_m6`, `test_step_b`, `test_step_c`) | M9 E2E (2026-12-19) | Binary bytes match exact `size_bytes` and SHA-256; rapid dual `job_assign` queues in strict FIFO with zero `board_busy` |
| 6 | Bitstream validation | Gateway `validate_bitstream_file()` (`.bit` ext, magic, tags `a..e`, `xc7z020clg400-1`, `0xAA995566`, SHA-256) | YES (`test_m3`, `test_step_b`) | M3/M4/M9 live | Invalid `.bit` rejected with explicit code; **board stays `operational`/`available`** (never poisoned into `fault`) |
| 7 | FPGA programming | Non-root `openFPGALoader -b pynq_z2 [--busdev-num BBB:DDD]` (`shell=False`, dual lock, `start_new_session=True`, `killpg` timeout) | YES (`test_m3`, `test_step_b`) | **PASS 2026-12-22** (`5.57 s`, `rc=0`) | `Load SRAM: 100.00%`, `rc=0`, `duration_ms` recorded, staged `data/jobs/{id}.bit` deleted afterward, timeout kills child PID group |
| 8 | Programming status updates | WSS `job_update` (`validating`, `programming`) + `job_result`; UI polls `GET /api/v1/jobs` every 2 s | YES (`test_step_b`, `test_step_c`) | M9 E2E + UI pending post-D | Timeline transitions `queued → dispatched → validating → programming → programmed` with `hardware_test_status: "requires_user_confirmation"` |
| 9 | Hardware verification | Operator inspects `LD0` (`R14`), calls `POST /api/v1/jobs/{id}/hardware-confirm` (`passed_user_visual_confirmation` or `hardware_test_failed`) | YES (`test_step_c`) | **LED0 ~1 Hz PASSED 2026-12-22** | Rejects non-owner (`403`), pre-programmed (`409`), bad status (`400`); updates `hardware_test_status` while keeping `status="programmed"` and `return_code=0` intact |
| 10 | Log retrieval | `GET /api/v1/jobs/{id}/logs` (owner/admin); Bob denied (`403`) | YES (`test_step_c`) | Pending live web→PYNQ run | Returns ordered `events[]`, NUL-stripped `stdout`/`stderr`, `duration_ms`, `return_code`, `verification_scope`, `error` |
| 11 | Job cancellation | `POST /api/v1/jobs/{id}/cancel` while `queued` (gw offline) or `dispatched` (gw online); reject cancel when `programmed` | YES (`test_step_b`, `test_step_c`) | M4 local cancel (`m4-cancel-001`) | Queued/dispatched job becomes `cancelled`, `.bit` artifact removed, stale gateway updates ignored; cancelling `programmed` → `409` |
| 12 | Board release | `POST /api/v1/boards/pynq_z2/release` (owner/admin); Bob denied (`403`); verify board returns to `available` | YES (`test_m8`, `test_m5`) | M9 E2E (2026-12-19) | Reservation marked `released`, another user can reserve immediately afterward; expired TTL auto-releases via sweep loop |

---

## 4. Remaining Gaps Before Production Deployment

1. **Legacy SSH retirement (Step D — awaiting approval):** Codebase still exposes `/api/v1/sessions*`, `/ws/terminal`, `"SSH: Mock Mode"` UI badges, and SSH fields in `common/boards.py`.
2. **Real-machine multi-host deployment & CA TLS:** All server/gateway E2E runs so far used `127.0.0.1` loopback with self-signed TLS certs; separate-machine LAN/campus CA-signed certs and DNS hostnames are not yet configured.
3. **24/7 Gateway `systemd` service:** `gateway.agent run-agent` runs manually today; needs a hardened non-root `systemd` unit (`User=`, `SupplementaryGroups=plugdev`, `NoNewPrivileges=true`, `Restart=on-failure`, token loaded from `EnvironmentFile` with `0600` perms — not CLI `--token` visible in `ps`!).
4. **Server-side `.bit` retention cleanup:** Gateway cleans `data/jobs/{id}.bit` after completion, but central server `data/server/bitstreams/` still grows unbounded.
5. **Post-Step-D live browser→PYNQ-Z2 E2E run & GUI screenshots:** Re-run Steps 1–12 through the actual web UI against the attached PYNQ-Z2 (`0403:6010`) and capture desktop/mobile screenshots (no Chromium/Playwright currently installed).
6. **Multi-board USB identity persistence:** `ID_SERIAL_SHORT=1234-tul` is shared across TUL PYNQ-Z2 boards; gateway config/admin provisioning does not yet persist a board-to-`usb_path` mapping table (needs config file or DB column before attaching 2+ PYNQ-Z2 boards).
7. **Live `job_cancel` race & CLI parity:** `host/client.py` does not yet expose `--project-id`, `cancel`, `logs`, or `hardware-confirm`; additionally, `server/app.py` could return `gateway_offline` vs `cancelled` clarity when cancelling a job already claimed mid-JTAG.
8. **Token passing on gateway CLI:** `gateway.agent run-agent --token <val>` exposes bearer tokens in process listings (`ps`); add `--token-file` or `FPGA_NEXUS_GATEWAY_TOKEN` env-var support before production.
9. **Optional OS hygiene:** Unused NetworkManager profile `fpga-nexus-boards` (`bcd1fd62-00d2-4ac8-8f77-9a7c3cdaafa6`) remains configured for the unplugged RTL8153 adapter (do not modify until explicitly approved).
10. **Backup & monitoring:** Automated SQLite online backup (`.backup`) for `central.db`/`gateway.db` and `verilator` host-sim availability check if needed.

---

## 5. Step D Execution & Rollback Summary (Awaiting Approval)

- **Atomic Step D sequence:** Update `server/app.py`, `server/db.py` (keep `ssh_sessions` table dormant), `common/boards.py`, `web/index.html`, `web/static/js/api.js`, `web/static/js/app.js` (incl. `api.listSessions()` at line `218`), `web/static/css/styles.css:623–671`, delete `gateway/services/ssh_coordinator.py`, `web/static/js/terminal.js`, `tests/test_m10_ssh_architecture.py`, `tests/test_m14_sessions_terminal.py`, update `test_m11_m12_web_api.py` & `test_security_sqli_hardening.py` → run full `/usr/bin/python3 -m unittest` suite → run live Steps 1–12 check on PYNQ-Z2 → update docs & PDFs → commit/tag `post-step-d`.
- **Rollback:** `git revert <step-d-commit>` or `git checkout post-step-c -- <path>` restores every file instantaneously; existing `data/` DBs and `docs/milestone-reports/` PDFs are never altered.

### Explicit Approval Needed
- [ ] Approve retiring the SSH files, routes, hooks, CSS, UI, and standalone tests listed in Section 2 (keeping `ssh_sessions` SQLite table dormant and all historical docs untouched).
- [ ] *(Optional, separate)* Approve deleting the unused Ubuntu NetworkManager profile `fpga-nexus-boards` (`sudo nmcli connection delete fpga-nexus-boards`).
