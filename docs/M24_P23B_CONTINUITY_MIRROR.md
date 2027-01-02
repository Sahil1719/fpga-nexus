# M24 P2.3b: Gateway Durable Continuity Mirror & Protocol-v2 Reconciliation

**Base commit:** `59ce6ca30f6ef270f338b81d6a285864b5d432ba` (`feature/m18-lattice-ice40up5k-mdp`)
**Status:** Steps 1–5 implemented and verified (uncommitted; pending independent review and commit approval).

> [!NOTE]
> **Production defaults unchanged:** `enforce_dirty_state=False`, `enforce_dirty_state_targets=[]`, `startup_reconcile_timeout_seconds=30`, and all `7/7` baselines in `common/baselines.py` remain `auto_cleanup_supported=False` and `physical_validation_status=pending`.
> **No hardware or live-DB changes:** All verification used synthetic temporary SQLite databases and mocked USB/JTAG/CDC/SPI scanners. The live `/home/sahiln/fpga-nexus/data/gateway.db` and `central.db` were not opened or modified.

## Core Design Decisions

1. **Decision 1 — Passive-only discovery during recovery (all board families):**
   - `gateway/hardware/detector.py` (`scan_hardware(..., passive_only=True)`) uses `detect_usb` / `detect_usb_serial` only — zero `openFPGALoader --detect`, zero `mpremote exec`, zero `iceprog -t`, zero FTDI detach. Non-Boolean `passive_only` fails closed as passive.
   - `gateway/services/remote_client.py` enters `_recovery_mode = True` on every connect, sends `scan_mode="passive"` with `jtag_detected=False`, `hardware_detected=False`, `operational_status="offline"`, and exits recovery mode **only** when `server_reconciling is False` (via `registered` or `heartbeat_ack`).
   - `MDP-01` (and disabled/non-programmable `usb_spi` slots) remain permanently passive-only even after server reconciliation completes.
2. **Decision 2 — Validated-first, dirty-before-mutate:**
   - `FPGAProgrammer.program()`, `GatewayJobManager.process_next()`, and `CleanupDispatcher.dispatch()` accept `before_mutate_callback`.
   - Validation and single-device matching complete before `mark_board_dirty_local()` commits `dirty_flag=1` in `gateway.db`; any persistence failure aborts immediately *before* launching a subprocess or cleanup adapter, returning `error_code="dirty_state_persist_failed"` (`fault=True` for programming, not in `NON_FAULT_ERROR_CODES`; `status="failed"`, `dirty_flag_cleared=False`, `quarantine_required=True` for cleanup, causing the central server to quarantine the board with `maintenance_mode=1`).
   - Central `create_remote_job()` retains P2.2's atomic dirty-before-dispatch invariant; gateway-side rejection before mutation leaves central dirty (fail-closed) and reconciliation refuses to let the local mirror override central state.

## `gateway.db` Schema & Crash Durability

- **No new `central.db` migrations** (P2.3a already added `recovery_blocked`, `recovery_reason`, `last_clean_boot_id`, `last_clean_serial`, `last_clean_usb_path`, `reconciliation_state`).
- **`gateway.db` (`0o600`, WAL, `PRAGMA synchronous=FULL`, `foreign_keys=ON`, `trusted_schema=OFF`, `busy_timeout=5000`, `secure_delete=ON`):**
  - Additive `board_states` columns with fail-closed defaults: `dirty_flag=1`, `cleanup_state='unknown_dirty'`, `cleanup_cycle_id`, `last_cleaned_at`, `last_clean_job_id`, `last_clean_boot_id`, `last_clean_serial`, `last_clean_usb_path`, `clean_confirmed_by_server=0`, `mirror_boot_id`, `mirror_version=1`, `mirror_updated_at`.
  - New `gateway_meta` table storing `last_boot_id`, `last_started_at`, `mirror_schema_version='1'`, and `last_clean_shutdown` (`'0'` at boot, `'1'` on graceful stop).
  - `gateway/agent.py` generates one ephemeral raw-validated `gateway_boot_id` per process, runs `recover_interrupted_jobs_detailed()` (including stale `'queued'` rows while preserving local `status='failed'`, `error_code='gateway_restarted'`), and calls `invalidate_continuity_for_boot()` unconditionally at startup (rejecting boot-ID reuse).
  - Two-step verified-clean commit: `job_manager.record_cleanup_result()` commits `'cleaned'` (`result_acked=0`) → `board_manager.record_verified_clean_mirror()` writes `dirty_flag=0, clean_confirmed_by_server=0` → matching enriched `job_result_ack` sets `result_acked=1` and `clean_confirmed_by_server=1`.
  - Local lock guards: `mark_board_dirty_local()` refuses to overwrite `quarantined` or downgrade `cleanup_failed` and enforces exact `active_job_id` matching when set; `record_verified_clean_mirror()` refuses `quarantined` and `cleanup_failed`.

## Protocol-v2 Handshake & Five Continuity Checks

- **`register` (gateway → server):** `protocol_version: 2`, raw-validated `gateway_boot_id`, ISO-8601 `gateway_started_at`, `"continuity_mirror"` capability, bounded `board_continuity` (`<= 256` entries), `boards` (passive during recovery), `active_jobs`, `unacked_results`, `recovered_jobs`. Zero legacy fallback on `remote_client.py`.
- **Server ordering (`server/app.py`):** authenticate → validate v2 envelope & reject active-connection `boot_id` changes → `mark_gateway_online()` → `reconcile_gateway_jobs()` → `reconcile_boards_for_gateway()` → `upsert_board_status()` (strips fabricated JTAG/operational readiness when `scan_mode="passive"`) → `settle_reconciliation_if_ready()` → `registered` (`ok: true`, `protocol_version: 2`, echoed `gateway_boot_id`, `server_reconciling`, `board_reconcile_results`) → `ack_items` (`job_result_ack` enriched with `idempotency_key`, optional `cleanup_cycle_id`, `status`) → `slot_registry_sync` → safe queued dispatches.
- **`heartbeat_ack`:** echoes `server_reconciling` so connected gateways exit passive recovery once reconciliation completes.
- **Five checks (`reconcile_boards_for_gateway()` in `server/db.py`):** evaluated across both `reconciliation_state='pending'` boards (server restart) and already-`done` clean boards (gateway-only restart); gateways without `"continuity_mirror"` fall back to P2.3a fail-closed settlement; `quarantined`, `cleanup_failed`, and `maintenance_mode=1` boards stay untouched and settle to `reconciliation_state='done'`.
  1. **Gateway identity:** matching owning `gateway_id` across `boards` and `physical_slots`, capability advertised, literal `mirror_present`/`mirror_valid`/`mirror_version == 1`, no foreign `gateway_id`.
  2. **Board identity:** serial-primary (`ftdi_serial`), `usb_path` fallback, no ambiguity, raw-validated strings, matching `last_clean_*`, live USB observation, and `physical_slots` pin.
  3. **Boot continuity:** all five boot IDs (`msg`, `boards.last_clean_boot_id`, `mirror.last_clean_boot_id`, `mirror.mirror_boot_id`, `remote_jobs.gateway_boot_id`) raw-valid and identical.
  4. **Job continuity:** zero recovered/active/in-flight/issue/post-clean `program` jobs, `mirror.active_job_id is None`, matching `cleanup`/`cleaned` job with literal `verified is True`.
  5. **State consistency:** central and mirror agree with literal booleans (`dirty_flag is False`, `clean_confirmed_by_server is True`), matching `cleanup_cycle_id` / `last_clean_job_id`, valid ISO `last_cleaned_at` (clock-skew tolerant), idle `programming_state`, no `error_state`, and passive-safe USB verification (or active `operational`).
- **Carryover P2.3a guards:** raw `SAFE_BOOT_ID_RE` validation in `mark_job_dispatched()` and `reconcile_gateway_jobs()`; cleanup dispatch blocked on `quarantined`/`cleanup_failed`; `_can_skip_cleanup_locked()` requires `recovery_blocked == 0`.

## Cleanup USB Selector Precedence

- **Server (`server/app.py` + `server/db.py`):** `dispatch_job_if_connected()` forwards authoritative `physical_slots` selectors via `get_registered_board_selectors()` on `cleanup_assign` (zero fallback to live telemetry).
- **Gateway (`gateway/services/remote_client.py`):** validates all non-`None` server and local selectors with `_valid_raw_str` (malformed → `invalid_usb_selector`, `quarantined`, zero mutation); prefers valid server selectors; when absent (e.g., non-MDP boards without `physical_slots` rows), falls back to locally pinned `BoardInstance` (`ftdi_serial` primary, `usb_path` fallback); always matches read-only local USB discovery, ignores server `candidate_devices`, and requires exactly one unambiguous match.

## Step 5 Verification Results (`/usr/bin/python3`, OpenSSL 3.5.5)

- `py_compile` (9 production + 9 test files): **`PY_COMPILE_OK`**.
- Targeted P2.3b suite (`step1_seams`, `step2_mirror`, `step3_remote_client`, `step4_server_continuity`, `continuity_mirror`, `safety_hardening`): **`50/50 OK`** (`6.682s`, `P23B_RC=0`).
- Full 39-module discovery (`unittest discover -s tests`): **`296/297 OK`** (`79.820s`).
  - **1 pre-existing unrelated error:** `tests/test_step_e3a_tls_validation.py::test_fullchain_accepted_and_missing_intermediate_rejected` failed with `ssl.SSLCertVerificationError: ... Missing Authority Key Identifier` under `OpenSSL 3.5.5 27 Jan 2026` (synthetic test CA certs omit AKI; no TLS code was modified in P2.3b).
- Platform defaults check: **`DEFAULTS_OK`** (`7/7` baselines disabled + `pending`, `enforce_dirty_state=False`, `enforce_dirty_state_targets=[]`, `startup_reconcile_timeout_seconds=30`).
- `git diff --check`: **`DIFF_CHECK_OK`**.

## Read-Only Safety Audit Findings (No Production Edits Applied)

No fail-open, SQL-injection, `shell=True`, `eval`/`exec`, or lock-order violations were found across the Steps 1–5 diff. Residual low/informational observations documented for optional follow-up:

| ID | Severity | Location | Finding |
|---|---|---|---|
| **A** | Low (Design) | `server/app.py:1788-1800`, `server/db.py:5120` | Replaying an unacked `cleaned` result applies `'cleaned'` on the server and sets `result_acked=1` on the gateway, **but** because `registered` is sent before `ack_items` and Check #5 requires `clean_confirmed_by_server is True`, both sides conservatively fail closed to `unknown_dirty` / `recovery_blocked=1`. Safe (never fails open), but forces a fresh cleanup cycle. |
| **B** | Low | `gateway/services/board_manager.py:1304-1318` | `invalidate_continuity_for_boot()` resets local `board_states.cleanup_state` to `'unknown_dirty'` even if it previously held `'quarantined'` or `'cleanup_failed'` (`dirty_flag=1` stays set and central quarantine stays locked). Preserving local lock labels across reboot is cleaner. |
| **C (Q3)** | Low | `server/db.py:5077-5085` | Check #5 rejects non-ISO/non-string `last_cleaned_at`, but Python 3.14 `datetime.fromisoformat()` accepts naive ISO timestamps (no timezone offset) and unbounded skew. |
| **D (Q1)** | Info | `server/db.py:4959-4972` | Check #2 allows `mirror.observed_ftdi_serial` / `mirror.observed_usb_path` to be `None` when `rep.usb_identity`, `boards.last_clean_*`, `mirror.last_clean_*`, and `physical_slots` all match. |
| **E (Q2)** | Info | `server/db.py:5050-5058` | Check #4 checks post-clean `job_type='program'` rows and non-terminal rows of any type, not terminal `failed` cleanup rows after `last_cleaned_at` (production failed cleanups already quarantine the board, blocking Check #5). |
| **F (Q4)** | Info | `server/db.py:4919` | Check #1 permits omitted `gateway_id` inside `board_continuity[bid]` (socket is Bearer-token authenticated); any explicit foreign `gateway_id` is rejected. |
| **G** | Low | `server/app.py:1728-1735` | Malformed `board_continuity` keys (e.g., control characters) are skipped rather than rejecting the entire `register` frame; affected boards fail closed as missing-mirror (`recovery_blocked=1`). |

## Deferred Items (Out of Scope for P2.3b)

- Manual quarantine resolution (Workflow A) and dual-control manual cleanup verification (Workflow B).
- Central `physical_slots` rows for non-MDP boards (currently handled safely by local `BoardInstance` selector fallback).
- Frontend UI visibility for `recovery_blocked`, `reconciliation_state`, `startup_reconciling`, and `scan_mode`.
- Live `MDP-01` SPI Flash programming adapter and physical validation/enablement of the `7/7` cleanup baselines.
- Enabling `enforce_dirty_state=True` or populating `enforce_dirty_state_targets`.
- Live rollout / backup-assisted migration of `/home/sahiln/fpga-nexus/data/{gateway,server/central}.db` and physical USB/power-cycle hardware validation.
- Fixing synthetic AKI extensions in `tests/test_step_e3a_tls_validation.py` for OpenSSL 3.5.5.
