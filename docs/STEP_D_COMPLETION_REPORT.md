# FPGA Nexus — Step D Completion Report (Atomic SSH Retirement)

**Date:** 2026-12-22  
**Rollback Checkpoints:**
- Pre-Step-D: `ec2da23` (Git tag `pre-step-d-baseline`)
- Prior milestones: `65c126c` (`post-step-c`), `806bf91` (`pre-step-b-baseline`)

**Outcome:** **COMPLETE — 69/69 automated tests PASS + live post-Step-D TLS+WSS+PYNQ-Z2 E2E 8/8 checks PASS.**

---

## 1. Deleted Files (4 Obsolete SSH/Terminal Files)

| Deleted File | Former Purpose | Lines |
|---|---|---|
| `gateway/services/ssh_coordinator.py` | Legacy PYNQ Linux SSH policy, `MockBoardSSHSession`, `OpenSSHBoardSession` stub | 399 |
| `web/static/js/terminal.js` | Legacy browser WebSocket terminal widget (`NexusTerminal`) | 209 |
| `tests/test_m10_ssh_architecture.py` | Standalone tests for retired M10 SSH coordinator | 93 |
| `tests/test_m14_sessions_terminal.py` | Standalone tests for retired M14 `/api/v1/sessions*` & `/ws/terminal` | 204 |

*(All four remain recoverable via `git checkout pre-step-d-baseline -- <path>`.)*

## 2. Modified Files (Atomic Retirement + 1 Bug Fix)

| File | Exact Changes |
|---|---|
| `common/boards.py` | Removed `has_linux_ps`, `ssh_supported`, `ssh_default_port`, `ssh_default_user`, `ssh_status`, and `"direct_ssh"` from `access_modes`; kept `access_modes=("jtag_sram",)` and updated notes for FT2232H Channel A USB-JTAG. |
| `server/db.py` | Removed `SAFE_SSH_USER_RE`, `terminate_board_ssh_sessions` calls in `expire_reservations()` & `release_board()`, SSH keys in `_board_view()`, and all SSH methods (`_ssh_session_dict`..`expire_ssh_sessions`). **Preserved auth `sessions` table AND dormant `ssh_sessions` schema verbatim.** |
| `server/app.py` | Removed `SSHCoordinator` import/init, `terminal_stop_events`, `_sync_terminal_evictions`, `expire_ssh_sessions()` sweep call, `/ws/terminal`, `_handle_terminal_ws()`, and `/api/v1/sessions*` routes. **Also fixed a real Step C defect:** removed misplaced `m_scan`, `m_jcancel`, and `m_jhw` POST handlers from `do_GET` (now strictly `POST`-only inside `do_POST`). |
| `web/index.html` | Replaced `"SSH: Mock Mode"` / `"PYNQ Linux SSH"` notices with `"USB-JTAG Mode"` / `"Direct USB-JTAG Control"`, removed SSH nav tab, `#view-terminal`, `Linux PS` / `SSH Status` table columns, and `<script src="/static/js/terminal.js">`; replaced 4th KPI/snapshot with `Saved Projects`. |
| `web/static/js/api.js` | Removed `listSessions`, `createSession`, `issueSessionTicket`, `terminateSession`. |
| `web/static/js/app.js` | Removed `state.sessions`, `VIEW_META.terminal`, **`api.listSessions()` inside `refreshAll()`**, `hasActiveSess` in `startPolling()`, `renderSessions`, `attachSession`, `terminateSession`, `new NexusTerminal`, SSH selectors/listeners; added `usb_identity.busdev_num` display and `Saved Projects` dashboard snapshot. |
| `web/static/css/styles.css` | Removed orphaned `.terminal-*`, `.chip-bar`, `.cmd-chip`, `.term-cursor`, and `.ansi-*` rules (lines 623–671). |
| `tests/test_m11_m12_web_api.py` | Removed `terminal.js` static check; updated assertions to verify `access_modes == ["jtag_sram"]`, `ssh_supported` absent, `ssh_status` absent. |
| `tests/test_security_sqli_hardening.py` | Replaced retired `/api/v1/sessions` bad-user/bool-TTL assertions with `POST /api/v1/sessions -> 404` and SQLi check against `POST /api/v1/jobs/{id}/hardware-confirm -> 404`. |

## 3. Preserved Components & Verification

- **Auth `sessions` table (`server/db.py:98`):** Intact; login, `/api/v1/auth/me`, bearer token hashing, and logout revocation verified live (`401` after logout).
- **Historical `ssh_sessions` table (`server/db.py:204`):** Kept dormant — `data/server/central.db` still contains all 11 tables including `sessions` (1 row) and `ssh_sessions` (0 rows).
- **Data & logs untouched:** `git status --short data/ docs/milestone-reports/` returned empty.
- **Historical documentation & PDFs untouched:** All M3–M15a PDFs, `M15_HARDWARE_INTEGRATION_CHECKLIST.md`, `NETWORK_AND_SSH_ARCHITECTURE.md`, and handover PDFs preserved.
- **OS networking untouched:** `enp1s0` (`10.240.158.21/23`), `net.ipv4.ip_forward = 0`, and NetworkManager profile `fpga-nexus-boards` (`bcd1fd62-00d2-4ac8-8f77-9a7c3cdaafa6`, `enx00e04c0f51a8`) were **not** modified.
- **Reference sweep:** Only remaining `"ssh"` strings across `common/`, `gateway/`, `host/`, `server/`, `web/`, and `tests/` are the dormant `ssh_sessions` SQLite schema, one `"Zero SD card, PYNQ Linux, or SSH needed"` label, and negative assertions (`assertNotIn` / `404`).
- **Frontend DOM sweep:** `CLEAN web/` and `JS-referenced IDs missing from index.html: []`.

## 4. Test & Live Verification Results

### A. Full Automated Regression Suite
Command: `/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v`  
Result: **`Ran 69 tests in 75.119s — OK`** *(down from 79 strictly by removing the 10 standalone SSH tests: 5 in `test_m10` + 5 in `test_m14`; all 69 active tests pass).*

### B. Live Post-Step-D TLS + WSS + Physical PYNQ-Z2 E2E Smoke Test (Temp DB — `data/` Untouched)
1. **Login / Bearer auth:** `LOGIN/AUTH OK: student token_len=43`
2. **Retired route check:** `GET /api/v1/sessions -> 404 OK`
3. **USB-JTAG detection:** `pynq_z2 operational available ['jtag_sram'] {'busdev_num': '001:036', 'usb_path': 'pci-0000:00:14.0-usb-0:10', 'ftdi_serial': '1234-tul', 'shared_factory_serial': True}`
4. **Physical SRAM programming:** `nexus_blink.bit` → `programmed`, `rc=0`, `hw_test=requires_user_confirmation`
5. **Structured logs:** `duration_ms=5929.36`, `Load SRAM: 100.00%`, events `['queued', 'dispatched', 'validating', 'validating', 'validating', 'programming', 'programmed']` *(minor note: 3 `validating` log lines emitted by intake/claim/programmer — harmless cosmetic duplication)*
6. **Artifact cleanup:** Staged gateway `data/jobs/{job_id}.bit` removed automatically
7. **Board release:** `availability='available'`
8. **Logout revocation:** `GET /api/v1/auth/me -> 401 OK`

*(Note: `busdev_num` incremented from `001:035` to `001:036` across USB re-enumeration while `usb_path` stayed `pci-0000:00:14.0-usb-0:10` — confirming physical USB port path pinning is essential for multi-board setups.)*

## 5. Remaining Work (Step E — Awaiting Further Instructions)

- Optional NetworkManager cleanup (`sudo nmcli connection delete fpga-nexus-boards`) — **not performed**.
- Hardened non-root `systemd` unit for `gateway.agent run-agent` using `--token-file` / `EnvironmentFile` (avoiding CLI `--token` in `ps`).
- Separate-machine deployment with CA-issued TLS certificates.
- Server-side `data/server/bitstreams/` retention cleanup policy.
- Persisted `board_id → usb_path` mapping table for multi-board deployments.
- `host/client.py` CLI parity for `--project-id`, `cancel`, `logs`, and `hardware-confirm`.
- Real browser visual screenshot verification & automated SQLite online backups.
