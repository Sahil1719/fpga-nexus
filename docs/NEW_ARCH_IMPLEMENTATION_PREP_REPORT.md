# FPGA Nexus — New Architecture Implementation Preparation Report

**Date:** 2026-12-22  
**Architecture Reference:** [`FPGA_NEXUS_MAIN_ARCHITECTURE/`](../FPGA_NEXUS_MAIN_ARCHITECTURE/) (19 PDFs, 102 pages, 11 diagrams)  
**Mode:** Non-destructive preparation & live read-only/volatile-SRAM hardware revalidation. **No source files deleted, no legacy SSH components retired, no historical docs or DB logs overwritten.**

---

## Phase 1: PYNQ-Z2 Hardware Revalidation Procedure & Actual Results (2026-12-22)

### Repeatable 9-Step Validation Procedure

| # | Check | Command / Action | Actual Result (2026-12-22T10:42+05:30) | Status |
|---|---|---|---|---|
| 1 | FTDI USB device detection | `lsusb` | `Bus 001 Device 035: ID 0403:6010 Future Technology Devices International, Ltd FT2232C/D/H Dual UART/FIFO IC` | **PASS (Live)** |
| 2 | FTDI Channel A & B identification | `lsusb -t`, `ls -la /dev/ttyUSB*`, `udevadm info -q property -n /dev/ttyUSB0` & `/dev/ttyUSB1` | Bus 1 Port 10 (`480M`): `If 0` → `/dev/ttyUSB0` (`ID_USB_INTERFACE_NUM=00`, `ID_PATH=pci-0000:00:14.0-usb-0:10:1.0`, `root:plugdev`), `If 1` → `/dev/ttyUSB1` (`ID_USB_INTERFACE_NUM=01`, `ID_PATH=...:1.1`, `root:plugdev`). Serial: `ID_SERIAL=Xilinx_TUL_1234-tul` (`ID_SERIAL_SHORT=1234-tul`). | **PASS (Live)** |
| 3 | `JP4` programming mode jumper | Physical board inspection | Cannot be read over USB. Verify physically that `JP4` is set to **`JTAG`** (not `SD` / `QSPI`). | **PENDING OPERATOR CONFIRM** |
| 4 | JTAG chain detection | `openFPGALoader --detect` (no `sudo`) | `Jtag frequency : requested 6.00MHz -> real 6.00MHz`; index 0 `0x4ba00477` (`ARM cortex A9`, irlength 4); index 1 `0x3727093` (`xilinx`, `zynq`, `xc7z020`, irlength 6). | **PASS (Live)** |
| 5 | FPGA identification | `/usr/bin/python3 -m gateway.agent scan` | `usb.detected: true`, `jtag.detected: true`, `manufacturer: "xilinx"`, `family: "zynq"`, `fpga_model: "xc7z020"`, `hardware_status: "ready"`, `error: null`. | **PASS (Live)** |
| 6 | `openFPGALoader` board support | `dpkg -l openfpgaloader` & `openFPGALoader --list-boards \| grep -i pynq` | `0.12.0-1` installed at `/usr/bin/openFPGALoader`; lists `pynq_z1 ft2232` and `pynq_z2 ft2232`. | **PASS (Live)** |
| 7 | Non-root USB access | `id` + items 4 & 8 without `sudo` | `uid=1000(sahiln)` in `plugdev` (46) and `dialout` (20); `/lib/udev/rules.d/99-openfpgaloader.rules` enables non-root JTAG (`MODE="664", GROUP="plugdev"`). Zero `sudo` required. | **PASS (Live)** |
| 8 | Known-good bitstream load | `time -p openFPGALoader -b pynq_z2 projects/pynq_blink/nexus_blink.bit` (SHA-256 `7047fd14...56747`, 4,045,667 B) | `Open file DONE`, `Parse file DONE`, `Load SRAM: 100.00%`, `Done`, **`real 5.57 s`**, **`EXIT_CODE=0`**. (Did **not** touch `data/gateway.db` or `data/logs/programming.log`.) | **PASS (Live)** |
| 9 | LED0 hardware verification | Visually inspect `LD0` (`R14`) on board | Cannot be observed by software (`ADR-005`). Confirm visually whether LED0 is blinking at **~1 Hz**. | **PENDING OPERATOR CONFIRM** |

> **Important Multi-Board Finding:** `udevadm` showed `ID_SERIAL_SHORT=1234-tul` — the default factory TUL serial shared across PYNQ-Z2 boards. Multi-board setups must pin boards by physical USB path (`ID_PATH` / `--busdev-num`) or reprogram unique FTDI EEPROM serials.

---

## Phase 2: Gateway Programming Service Audit & Design

### Reuse vs. Modify Assessment

| File | Lines | Decision | Assessment |
|---|---|---|---|
| `common/bitstream.py` | 395 | **REUSE AS-IS** | Pure-Python Xilinx `.bit` magic, tags `a..e`, size match, `0xAA995566` sync word, `hmac.compare_digest` SHA-256, anti-traversal path containment (`data/jobs`, `projects`). |
| `common/boards.py` | 97 | **MODIFY (Phase 4)** | Keep allowlist (`pynq_z2`, `0403:6010`, `xc7z020clg400-1`); optionally add `usb_path` / `ftdi_serial` for multi-board pinning; retire SSH fields after approval. |
| `common/ws.py` | stdlib | **REUSE AS-IS** | Pure-stdlib RFC 6455 WSS client/server framing (TLS 1.2+). |
| `common/security.py` | stdlib | **REUSE AS-IS** | `scrypt` password hashing, token hashing, safe regex validators. |
| `gateway/config.py` | 38 | **REUSE + EXTEND** | Add configurable `job_artifact_retention_hours` / `cleanup_after_upload` option (currently `data/jobs/` is created on demand and never pruned). |
| `gateway/hardware/detector.py` | 114 | **MODIFY (Minor)** | Reuse `detect_usb()` / `detect_jtag()` / `scan_hardware()`. Add optional `busdev_num` / `ftdi_serial` selector, parse `ID_PATH` / serial from `udevadm` or sysfs, and keep NUL-byte stripping. |
| `gateway/services/programmer.py` | 470 | **REUSE + HARDEN** | Already handles allowlist, validation, dual lock (`threading.Lock` + `fcntl.flock`), `openFPGALoader` `shell=False`, timeout, stdout/stderr capture, `duration_ms`, JSONL audit log, and `requires_user_confirmation`. Harden: (1) use `Popen(..., start_new_session=True)` + `os.killpg` on timeout so child helpers cannot linger; (2) pass optional `--busdev-num` / `--ftdi-serial` in `build_openfpgaloader_command()`. |
| `gateway/services/job_manager.py` | 581 | **REUSE + HARDEN** | Already provides SQLite WAL persistence, FIFO queue, `recover_interrupted_jobs()`, `job_logs`, `cancel_job()` (queued only), and per-board worker threads. Add `process_job(job_id)` or dedicated worker-thread dispatch + optional `PRAGMA trusted_schema=OFF; busy_timeout=5000;` parity with `server/db.py`. |
| `gateway/services/board_manager.py` | 465 | **REUSE + HARDEN** | Clean 6-axis state model. Add separation so user-supplied validation errors (`sha256_mismatch`, `fpga_part_mismatch`) and `board_busy` do **not** flip `operational_status` into `'fault'`. |
| `gateway/services/remote_client.py` | 259 | **MODIFY (4 Bugs/Gaps)** | See concrete defects below. |
| `gateway/agent.py` | 290 | **REUSE AS-IS** | Clean CLI (`scan`, `boards`, `validate`, `program`, `jobs`, `board-status`, `run-agent`). |

### Concrete Bugs / Gaps Found in `gateway/services/remote_client.py`

1. **Concurrent `job_assign` race (`board_busy` instead of FIFO queue):** `_execute_assigned_job()` spawns a thread per `job_assign` and calls `board_manager.mark_programming_started()` **before** enqueueing in `GatewayJobManager`. Two rapid assignments trigger `BoardStateError("board_busy")` instead of queuing in FIFO order.
2. **Fault poisoning & `UnboundLocalError`:** The `finally:` block assumes `result` is always bound (crashes with `UnboundLocalError` if `submit_job()` raises an unexpected DB/OS error) and calls `mark_programming_finished(..., succeeded=False)` even for bad user `.bit` files or `board_busy`, locking the healthy board into `operational_status = 'fault'`.
3. **FIFO head mismatch & missing mid-job status relay:** Calling `process_next(board_id)` runs the oldest queued job rather than guaranteeing `job_id`, emits `"programming"` before JTAG check passes, and does not forward `on_status` callbacks via `_outbox`.
4. **No `.bit` artifact cleanup:** Downloaded `data/jobs/{job_id}.bit` files remain on disk indefinitely after completion (unlike `*.bit.part` which is cleaned on failure).

### Target Hardened Programming Service Design (Reusing Existing Modules)

```text
job_assign (WSS)
  → validate job_id & download_path allowlist
  → stream HTTPS GET /api/v1/gateway/jobs/{id}/bitstream → data/jobs/{id}.bit.part
  → verify max_bytes + SHA-256 → atomic os.replace() to data/jobs/{id}.bit
  → enqueue in GatewayJobManager (FIFO per board, validate_immediately=True)
      ↳ on user validation error: emit job_result(failed, validation_code); do NOT fault board
  → single per-board FIFO worker claims job → mark_programming_started()
      → FPGAProgrammer.program() [acquire threading.Lock + fcntl.flock]:
          1. validate board allowlist + .bit header/part/sync/SHA-256
          2. verify openFPGALoader present + live USB/JTAG scan (optional bus/serial pin)
          3. emit job_update("programming") via outbox
          4. execute openFPGALoader -b pynq_z2 <file> (shell=False, start_new_session=True, timeout killpg)
          5. capture stdout/stderr (NUL-stripped), rc, duration_ms
          6. emit programmed + requires_user_confirmation (or failed + error_code)
      → mark_programming_finished(): fault board ONLY on hardware/programmer fault (not bad user .bit)
      → remove staged data/jobs/{id}.bit (configurable retention)
      → emit board_status + job_result via single-thread WSS outbox
```

---

## Phase 3: Website → Backend → Gateway Agent → PYNQ-Z2 Integration Design

**Authentication & Transport:**
- **Browser ↔ Backend:** HTTPS (`TLS >= 1.2`), salted `scrypt` login, opaque Bearer token (SHA-256 hashed in `central.db`, held in browser `sessionStorage`), `429` sliding-window rate limits, strict CSP (`default-src 'self'`).
- **Gateway Agent ↔ Backend:** Outbound `wss://.../ws/gateway` (TLS 1.2+, pre-provisioned Bearer gateway token hashed in DB; zero inbound gateway ports) + HTTPS binary download using the same gateway Bearer token.
- **File Transfer:** Browser computes SHA-256 via Web Crypto → raw binary `POST /api/v1/jobs` with `X-Board-Id`, `X-Filename`, `X-Bitstream-SHA256`, optional `X-Project-Id` → staged as `.{job_id}.uploading.bit` → validated & atomically moved to `{job_id}.bit` → Gateway pulls raw binary from `/api/v1/gateway/jobs/{job_id}/bitstream` and re-hashes.
- **Job Status Reporting:** Gateway emits `job_update` (`validating`, `programming`) & `job_result` (`programmed`/`failed`, `hardware_test_status`, `return_code`, `stdout`, `stderr`, `duration_ms`) over WSS → persisted in `central.db` → UI polls `GET /api/v1/jobs` every 2 s while active (upgradeable to SSE/WS push later).

### Endpoint Inventory: Existing vs. Proposed vs. Deprecated

| Method & Path | Auth | Status | Purpose |
|---|---|---|---|
| `GET /health` | None | **EXISTING** | Service liveness + `build_location: host_pc_only` |
| `GET /`, `/static/*` | None | **EXISTING** | Serve zero-install `web/` SPA with CSP/security headers |
| `POST /api/v1/auth/register`, `login`, `logout`; `GET /api/v1/auth/me` | Public / User | **EXISTING** | Account lifecycle & Bearer sessions |
| `POST /api/v1/hosts/register` | User | **EXISTING** | Optional host workstation registration |
| `GET /api/v1/board-profiles` | User | **EXISTING** | Allowlisted board profiles (drop SSH fields later) |
| `GET /api/v1/boards`; `POST /api/v1/boards/{id}/reserve`, `release` | User | **EXISTING** | Inventory, 6-axis status, exclusive TTL reservations |
| `GET / POST /api/v1/projects`; `DELETE /api/v1/projects/{id}` | User | **EXISTING** | Host-built project metadata & `last_bitstream_*` links |
| `POST /api/v1/jobs`; `GET /api/v1/jobs`, `/api/v1/jobs/{id}` | User | **EXISTING** | Raw `.bit` upload, validation, dispatch, job history & detail |
| `GET /api/v1/gateway/jobs/{id}/bitstream` | Gateway | **EXISTING** | Authenticated raw binary `.bit` fetch for assigned gateway |
| `WSS /ws/gateway` | Gateway | **EXISTING** | Outbound control plane (`register`, `heartbeat`, `board_status`, `job_assign`, `job_update`, `job_result`) |
| `GET /api/v1/audit?limit=N` | Admin | **EXISTING** | Audit trail inspection |
| `POST /api/v1/jobs/{id}/cancel` | User/Admin | **PROPOSED** | Cancel a `queued` job before programming begins (propagated to gateway) |
| `GET /api/v1/jobs/{id}/logs` | User/Admin | **PROPOSED** | Dedicated structured stdout/stderr & event log endpoint for cleaner UI |
| `POST /api/v1/jobs/{id}/hardware-confirm` | User/Admin | **PROPOSED** | Record explicit operator verification (`passed_user_visual_confirmation` / `failed`) separately from `rc=0` |
| `POST /api/v1/boards/{id}/scan` | Admin | **PROPOSED** | Trigger on-demand USB/JTAG refresh over WSS |
| `GET /api/v1/gateways` | Admin | **PROPOSED** | Dedicated gateway health, heartbeat age, and attached board view |
| `GET / POST /api/v1/sessions*`, `WSS /ws/terminal` | User / Ticket | **DEPRECATED (do not delete yet)** | Legacy PYNQ Linux SSH control & terminal relay |

---

## Phase 4: Architecture Cleanup Assessment & Staged SSH Retirement Plan

**Nothing below has been deleted or modified yet.**

| Target Component | Location / Lines | Incoming References | Proposed Retirement Action (Post-Approval) |
|---|---|---|---|
| `ssh_coordinator.py` | `gateway/services/ssh_coordinator.py` (399 lines) | `server/app.py` (lines 33, 103, 109, 144, 167, 867, 953); `tests/test_m10_ssh_architecture.py` | Move to `archive/deprecated_ssh/` or remove after removing `server/app.py` hooks |
| `terminal.js` | `web/static/js/terminal.js` (209 lines) | `web/index.html:565`; `web/static/js/app.js:895`; `tests/test_m11_m12_web_api.py:64` | Remove `<script>` tag, `NexusTerminal` instantiation, and asset test entry; remove file |
| `/api/v1/sessions` (+ `/{id}`, `/ticket`, `/terminate`) | `server/app.py` (GET 401–410, POST 570–601); `server/db.py` (`ssh_sessions` table 205–225, methods 972–1191, calls 552 & 684) | `web/static/js/api.js` (154–170); `app.js`; `test_m14_sessions_terminal.py`; `test_security_sqli_hardening.py:114,118` | Remove routes & UI calls; leave existing `ssh_sessions` table readable/dormant in SQLite (or drop only on new DBs) to preserve audit history without migration risk |
| `/ws/terminal` | `server/app.py` (361–363, 835–954, `terminal_stop_events`, `_sync_terminal_evictions`) | `web/static/js/terminal.js`; `tests/test_m14_sessions_terminal.py` | Remove WS route, `terminal_stop_events`, and `_sync_terminal_evictions()` calls |
| SSH board config fields | `common/boards.py:32–37,65–72`; `server/db.py:591–595`; `web/index.html` SSH panel/badges/nav; `app.js` SSH state/handlers | `test_m10_ssh_architecture.py`; `test_m11_m12_web_api.py:89,93`; `test_m14_sessions_terminal.py:193–194` | Replace `access_modes=("jtag_sram", "direct_ssh")` with `("jtag_sram",)`; remove `has_linux_ps`/`ssh_*` fields (or keep optional deprecated defaults for 1 transition step if external callers exist) |
| Legacy tests | `tests/test_m10_ssh_architecture.py` (93 lines), `tests/test_m14_sessions_terminal.py` (204 lines) | Standalone `unittest` modules | Archive or mark skipped/removed alongside the production code; replace with new-arch gateway hardening & cancellation tests |
| Unused NM profile (OS) | `fpga-nexus-boards` (`bcd1fd62-...`, `enx00e04c0f51a8`) | OS NetworkManager only (adapter currently unplugged) | Optional user-run command: `sudo nmcli connection delete fpga-nexus-boards` |

---

## Phase 5: Documentation Synchronization Summary

- **Updated (preserving history):** [docs/PROJECT_STATUS.md](PROJECT_STATUS.md) — added New-Architecture M1–M8 table, cross-links to `FPGA_NEXUS_MAIN_ARCHITECTURE/`, marked M10/M14/M15 deprecated without deleting rows/links, updated live 2026-12-22 hardware results.
- **Updated (preserving history):** [docs/ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) — marked ADR-014 & ADR-015 `SUPERSEDED by ADR-016` while keeping original text intact; added ADR-016 (Direct USB-JTAG), ADR-017 (Non-root `plugdev` + USB physical path pinning), and ADR-018 (Proposed gateway hardening & staged SSH retirement).
- **Created:** This report (`docs/NEW_ARCH_IMPLEMENTATION_PREP_REPORT.md`).
- **Untouched:** All historical PDFs (`docs/FPGA_Nexus_PYNQ_Z2_*.pdf`, `docs/milestone-reports/*.pdf`), `docs/M15_HARDWARE_INTEGRATION_CHECKLIST.md`, `docs/NETWORK_AND_SSH_ARCHITECTURE.md`, `data/`, and all source code.

---

## Final Readiness Summary (Before Any Destructive Change)

1. **Existing architecture status:** Core USB-JTAG pipeline (M0–M9), web console (M11–M13), and security hardening are operational (66/66 tests PASS 2026-12-20; live non-root SRAM load verified 2026-12-22 at `5.57 s`, `rc=0`). Legacy SSH/Ethernet code (M10, M14, M15a) remains present and fail-closed.
2. **Reusable source files:** `common/bitstream.py`, `common/security.py`, `common/ws.py`, `gateway/agent.py`, `gateway/config.py`, `host/client.py`, `server/main.py`, `web/static/js/api.js` (non-SSH methods), and `web/static/css/styles.css`.
3. **Files requiring modification:** `gateway/services/remote_client.py` (4 defects), `gateway/services/programmer.py` (`killpg` + USB selector), `gateway/services/job_manager.py` (targeted job execution + PRAGMAs), `gateway/services/board_manager.py` (no fault on user `.bit` error), `gateway/hardware/detector.py` (USB path/serial selector), `common/boards.py`, `server/app.py`, `server/db.py`, `web/index.html`, `web/static/js/app.js`, and tests.
4. **Files proposed for retirement (awaiting approval):** `gateway/services/ssh_coordinator.py`, `web/static/js/terminal.js`, `tests/test_m10_ssh_architecture.py`, `tests/test_m14_sessions_terminal.py` (plus `/api/v1/sessions*`, `/ws/terminal`, SSH fields/UI).
5. **Hardware dependencies:** PYNQ-Z2 (`0403:6010`) connected on Bus 1 Port 10; operator confirmation still needed for physical `JP4=JTAG` and LED0 ~1 Hz blink. Multi-board expansion requires USB port-path pinning or EEPROM serial programming + powered USB hub. No microSD, PYNQ Linux, or second NIC required.
6. **Implementation sequence:**
   - **Step A:** Operator confirms `JP4=JTAG` and LED0 ~1 Hz blink.
   - **Step B:** Harden `remote_client.py`, `programmer.py`, `job_manager.py`, `board_manager.py`, and `detector.py` + add regression tests (concurrent `job_assign`, user `.bit` non-fault, timeout `killpg`, `.bit` cleanup).
   - **Step C:** Implement proposed endpoints (`cancel`, `logs`, `hardware-confirm`, `scan`, `gateways`) and update UI to use them cleanly (removing `"SSH: Mock Mode"` noise).
   - **Step D (only after approval):** Initialize `.git` (optional backup/checkpoint!) and retire legacy SSH components + update tests + run full regression + live E2E test over TLS with physical PYNQ-Z2.
   - **Step E:** Add hardened non-root `systemd` unit, CA-issued multi-machine TLS certs, and final validation.
7. **Risks & rollback strategy:**
   - *Risk:* `.git` is not currently initialized, so deleting SSH files without a snapshot makes rollback harder. **Mitigation:** Create a timestamped backup archive or initialize `.git` + baseline commit **before** any deletion/edit.
   - *Risk:* Removing `ssh_sessions` table or columns from existing `central.db` breaks audit history. **Mitigation:** Keep existing SQLite rows dormant; drop only route handlers/UI.
   - *Risk:* Editing `server/app.py` / `web/` regresses existing upload/reservation flows. **Mitigation:** Re-run full `/usr/bin/python3 -m unittest` suite plus live HTTPS+WSS PYNQ-Z2 E2E after each step.
   - *Rollback:* Restore modified/retired files from the pre-change `.git` commit or tarball; keep `docs/` historical PDFs and `data/logs/` untouched.
