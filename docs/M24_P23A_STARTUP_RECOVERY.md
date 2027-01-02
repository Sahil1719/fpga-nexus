# M24 P2.3a: Central Server Startup Recovery & Reconciliation Gate

**Base commit:** `7509ccd85375f89aa9c47e70fb6dc30ce78cd222` (`feature/m18-lattice-ice40up5k-mdp`)
**Scope:** Central server startup recovery, global `503 startup_reconciling` gate, Option B `recovery_blocked` contract, reconciliation timeout, and strict `CLEANED` clearing validation.

> [!NOTE]
> **Defaults unchanged:** `enforce_dirty_state=False`, `enforce_dirty_state_targets=[]`, and all `7/7` baselines in `common/baselines.py` remain `auto_cleanup_supported=False` and `physical_validation_status=pending`.
> **Superseded deferral note:** Gateway-local `board_states` continuity mirror, passive recovery discovery (all families; `MDP-01` permanently passive), `interrupted`/stale-queued recovery, and the 5-check clean-state preservation path are implemented in uncommitted P2.3b — see [M24_P23B_CONTINUITY_MIRROR.md](M24_P23B_CONTINUITY_MIRROR.md).
> **Deferred to future milestone:** Manual quarantine resolution (Workflow A) and dual-control manual cleanup verification (Workflow B).

## Legacy vs Recovery-Blocked `UNKNOWN_DIRTY` (Option B)

| State | Columns | Reservation & Programming Behavior |
|---|---|---|
| **Legacy `UNKNOWN_DIRTY`** | `cleanup_state='unknown_dirty'`, `dirty_flag=1`, `recovery_blocked=0` | Preserves exact P2.2 / Phase 1 semantics: gated by `enforce_dirty_state` and `enforce_dirty_state_targets`. |
| **Recovery-blocked `UNKNOWN_DIRTY`** | `cleanup_state='unknown_dirty'`, `dirty_flag=1`, `recovery_blocked=1`, `recovery_reason=<sanitized>` | **Unconditionally non-reservable and non-programmable** (`409 board_dirty`, or `409 board_maintenance` when `auto_cleanup_supported=False`), regardless of `enforce_dirty_state=False` and `enforce_dirty_state_targets=[]`. Existing reservations cannot bypass the programming guard. |

## Strict Clearing Rule for `recovery_blocked`

`recovery_blocked` is cleared (`0`, `recovery_reason=NULL`) **only** inside `update_job_from_gateway()` on `status='cleaned'` when **all** of the following are genuinely present and valid:
1. Literal Boolean `result.verification.verified is True`.
2. Exact match on `board_id`, `gateway_id`, and `cleanup_cycle_id == boards.cleanup_cycle_id`.
3. Non-empty `remote_jobs.gateway_boot_id` matching `gateways.active_boot_id` (and matching `result.gateway_boot_id` if provided).
4. Non-empty `result.board_identity` (`ftdi_serial` and/or `usb_path`).
5. Any selector pinned in `physical_slots` (`ftdi_serial`, or `usb_path` if serial is unpinned) matches case-insensitively.

If evidence is missing or invalid, `update_job_from_gateway()` rejects `CLEANED` (returns `False`, transitions the job to `failed` with `error_code='cleanup_identity_invalid'`), quarantines the board with cycle rotation (`close_reservation=False`, never setting `idle` or `dirty_flag=0`, never updating `last_cleaned_*`), keeps `recovery_blocked` intact, and audits `cleanup_missing_identity_evidence`.

## Post-Audit Safety Hardening (F1–F10)

- **F1 / F9:** Invalid `CLEANED` identity/boot/pin evidence fails closed without touching clean markers or closing releasing reservations; `set_board_cleanup_state(..., IDLE)` rejects `recovery_blocked=1` with `409 recovery_blocked`.
- **F2:** `_quarantine_board_locked()` always rotates `cleanup_cycle_id`; `CLEANED` rejects `quarantined`, `cleanup_failed`, and `maintenance_mode=1` boards (`cleanup_board_locked`).
- **F3:** Startup reconciliation gates `/scan`, job cancel, admin reservation cancel, maintenance, and admin slot mutations (`503 startup_reconciling`); `logout`/`logout_all` revoke sessions only and defer reservation/cleanup mutations; `list_boards()`/`get_board()`/`list_gateways()` skip expiry side effects while reconciling; pre-register WS `heartbeat` does not mark gateways online and pre-register `board_status` is ignored.
- **F4:** `SAFE_BOOT_ID_RE` rejects control-char/empty/invalid `gateway_boot_id` on `register` and `mark_gateway_online()`; silent boot-ID change on an active connection is rejected (`boot_id_change_on_active_connection`); reconnect boot-ID changes are audited.
- **F5:** `upsert_board_status()` blocks cross-gateway ownership takeover even when the owning gateway is offline; explicit `admin_reassign_board_gateway()` requires admin authorization, idle board, and completed reconciliation.
- **F6:** `recover_interrupted_jobs_on_startup()` interrupts anomalous `queued` jobs with `dispatched_at IS NOT NULL` and recovers orphaned `programming_state='programming'` boards fail-closed.
- **F7 / F8:** `mark_job_dispatched()` enforces `reconciliation_state!='pending'` and (for program jobs) `recovery_blocked=0`; `dispatch_job_if_connected()` re-checks `is_reconciling()` inside `_gw_lock`; `begin_startup_reconciliation()` wraps pre-recovery `audit()` inside the fail-closed `try/except`.
- **F10:** Rejected stale-cycle/locked/invalid-identity `CLEANED` results transition to `failed`, return `False`, never trigger `dispatch_pending_cleanups()`, and never receive `job_result_ack` matching `'cleaned'` (over WS or reconnect `unacked_results`).

## Startup & Quarantine Settlement

- `server/main.py` constructs `NexusServer(..., startup_reconciling=True)` and calls `begin_startup_reconciliation()` before serving traffic. Any failure rolls back SQLite, keeps `server.reconciling=True`, audits `startup_reconciliation_failed`, and exits non-zero.
- Existing `QUARANTINED`, `CLEANUP_FAILED`, and `maintenance_mode=1` boards — plus boards newly quarantined during startup recovery (unsent `queued` cleanup, in-flight cleanup, `mdp_spi_flash` programming, or `pending_cleanup_after_job=1`) — keep their protections intact and are settled immediately to `reconciliation_state='done'`.
- Only eligible non-quarantined, non-maintenance boards enter `reconciliation_state='pending'`. In P2.3a, gateway `register` (requiring non-empty `gateway_boot_id`) and the `startup_reconcile_timeout_seconds` (`30 s`) sweep settle every `'pending'` board fail-closed to `UNKNOWN_DIRTY` with `recovery_blocked=1`.
- While reconciling, `/health` reports `reconciling` and `pending_boards`; reserve/release/submit endpoints return `503 startup_reconciling`; `list_safe_queued_jobs_for_gateway()` returns `[]`; zero `job_assign`/`cleanup_assign` messages are dispatched.
