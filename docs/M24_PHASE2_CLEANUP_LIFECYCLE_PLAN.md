# M24 Phase 2 Implementation Plan: Cleanup Lifecycle Integration

**Status:** **FINALIZED DECISIONS & DESIGN — DOCUMENTATION-ONLY PLAN (NOT IMPLEMENTED)**

**Date:** 2026-12-31 (IST)

**Base Commit:** `419a410e8d1ececfab1b3ab6c1a2db448950be4c` (`feat(m24): add universal board cleanup foundation`, pushed to `origin/main`)

**Parent Policy:** [M24_UNIVERSAL_BOARD_CLEANUP_ARCHITECTURE.md](M24_UNIVERSAL_BOARD_CLEANUP_ARCHITECTURE.md)

> [!IMPORTANT]
> **Phase 2 Scope Boundary:** Connects universal board cleanup lifecycle orchestration, dirty-state persistence, reservation/expiry/logout/disconnect handling, strict startup reconciliation, gateway job-dispatch correctness, mocked adapter execution, REST/WS contracts, and UI states. **All seven golden baselines remain `auto_cleanup_supported=False` and `physical_validation_status=pending`. Zero physical cleanup adapters are executed in Phase 2.** `DEFAULT_PLATFORM_SETTINGS["enforce_dirty_state"]` remains **`False`** throughout Phase 2 planning, mocked implementation, and hardware validation until the final production enablement gate passes.

---

## 1. Approved Architectural Decisions & Rationale

| # | Decision | Approved Design | Rationale |
|---|---|---|---|
| **1** | **Manual quarantine resolution & dual control** | Split into two distinct, non-conflated workflows: **(A) Administrative quarantine resolution** (single authorized admin; moves `QUARANTINED -> MANUAL_MAINTENANCE` or `UNKNOWN_DIRTY` via `manual_attestation_ref`, never directly `AVAILABLE`, never fabricates `remote_jobs`) and **(B) Manual cleanup verification** (separate evidence path requiring **two distinct authorized people — operator and approver, `approver_id != operator_id`**, current `cleanup_cycle_id`, physical identity verification, maintenance reference, board-specific checklist revision, timestamps, and recorded evidence). | Eliminates silent shortcuts around physical verification, enforces separation of duties for manual return-to-`AVAILABLE`, and keeps audit logs truthful. |
| **2** | **Central server restart & gateway continuity** | **Strict startup reconciliation:** do not trust persisted `AVAILABLE` alone; fail interrupted in-flight jobs to `interrupted` / uncertain (`UNKNOWN_DIRTY` or `QUARANTINED`); preserve clean evidence **only** when continuity is proven via persistent-per-process `gateway_boot_id` (survives central-server-only restarts, changes on gateway restart), fresh physical identity verification, and zero unaccounted-for mutations; block reservations until reconciliation completes. | Prevents post-crash design leakage across restarts while avoiding unnecessary invalidation when only the central server restarted and the live gateway agent never exited. |
| **3** | **Explicit logout & multi-session ownership** | Bind each new reservation to the creating session via opaque `owner_session_id` (referencing `sessions.session_id`). Migrated legacy reservations keep `owner_session_id = NULL` (never invented). **Single-session logout** (`POST /api/v1/auth/logout`) revokes that session and triggers `RELEASE_REQUESTED` **only** for reservations bound to that session (never disturbing another active session or any `owner_session_id = NULL` legacy row). **Global logout** (`POST /api/v1/auth/logout-all`) revokes all user sessions and releases all corresponding reservations, including legacy sessionless rows verified by `user_id`. Unexpected loss of a bound session keeps the `300 s` grace period; sessionless legacy rows are never attributed to unrelated sessions and expire conservatively via `expires_at` into normal `RELEASE_REQUESTED` cleanup. Concurrent logout/release remains idempotent and never runs cleanup concurrently with active programming. | Matches true session ownership across multiple browsers/devices while avoiding fabricated ownership on pre-migration rows and releasing abandoned hardware immediately on explicit sign-out. |
| **4** | **Dirty-state enforcement** | Keep `DEFAULT_PLATFORM_SETTINGS["enforce_dirty_state"] = False` globally throughout Phase 2 planning, mocked implementation, and hardware validation. Implement and test enforcement independently, plus progressive per-board / per-family rollout gates. Never allow unvalidated boards to be reserved without an explicit approved manual-maintenance procedure. | Avoids bricking live reservations (all 14 current DB rows are unverified `unknown_dirty`, 0/7 baselines physically validated) while building complete safety enforcement now. |
| **5** | **Reservation error semantics** | Preserve four distinct, non-overlapping `409` codes: `board_quarantined`, `board_maintenance`, `board_dirty`, and `board_cleaning` (see Section 8 for exact JSON contract and frontend behavior). | Gives users and admins unambiguous cause & recovery actions without hiding quarantine inside generic maintenance or unavailability. |

---

## 2. Read-Only Audit of Committed Implementation (`419a410`)

Every finding below was verified directly against `gh_m18_wt` at `419a410e8d1ececfab1b3ab6c1a2db448950be4c`:

| Component | Exact Path & Lines | Current Behavior | Phase 2 Gap / Defect Found |
|---|---|---|---|
| **Phase 1 helpers** | `server/db.py:2137`, `:2175`; `gateway/services/cleanup.py` | `mark_board_dirty()`, `set_board_cleanup_state()`, `CleanupDispatcher`, and 4 non-executing stub adapters are implemented and tested. | **Zero production call sites** exist anywhere in `server/`, `gateway/`, or `web/`. |
| **Reservation acquisition** | `server/db.py:2370-2444` (`reserve_board`) | Enforces `maintenance`, `cleaning`, `enforce_dirty_state` (default `False`), `enabled`, `programming_enabled`, user concurrency cap, and unique partial index `idx_one_active_reservation_per_board` (`WHERE status = 'active'`, `server/db.py:261-262`). | Index omits `status = 'releasing'`. `_board_view()` maps dirty manual-only boards to `maintenance`, causing `reserve_board()` to return `409 board_maintenance` instead of distinguishing `board_dirty` vs `board_maintenance` vs `board_quarantined`. |
| **Job creation & dirty tracking** | `server/db.py:2476-2567` (`create_remote_job`); `server/app.py:1163-1193`, `:1380-1409` | Validates FPGA part, active reservation ownership, `maintenance`, `enabled`, `programming_enabled`, gateway health; inserts `remote_jobs` with `status='queued'`; then calls `dispatch_job_if_connected(job)`. | Does **not** call `mark_board_dirty()`. Does **not** explicitly block `cleanup_state` in `(release_requested, cleaning, verifying_clean, cleanup_failed, quarantined)` beyond `availability not in ('reserved', 'busy')`. |
| **Job dispatch status bug** | `server/app.py:240-255` (`dispatch_job_if_connected`); `server/db.py:147,1654,2588,2754,3418` | Sends `job_assign` (always includes bitstream `download_path`) and calls `update_job_from_gateway(..., status="dispatched")`. | **Latent defect:** `"dispatched"` is absent from `ALLOWED_GATEWAY_JOB_STATUSES` (`{"validating","programming","programmed","failed","cancelled"}`), so the update silently returns early and leaves jobs in `'queued'`, even though `server/db.py:1654,2588,3418` and `web/static/js/app.js` (`:187,423,480,586,616,641,732,784,1727,1739,1772,2330`) already expect `"dispatched"`. |
| **Job transition ordering** | `server/db.py:2736-2795` (`update_job_from_gateway`) | Protects terminal states (`cancelled`, `programmed`, `failed`), but applies **no** forward-only transition validation across non-terminal states. | A delayed/reordered `"validating"` update can regress `"programming"` back to `"validating"`; no `idempotency_key` or dispatch-acknowledgement tracking exists. |
| **Reconnect queue drain** | `server/app.py:290-300`, `:1470` (`dispatch_queued_for_gateway`) | On gateway `register`, re-sends every `remote_jobs` row with `status='queued'`. | Because `"dispatched"` never persists, **already-sent jobs stay `'queued'` and can be blindly re-dispatched on reconnect!** Also lacks `cleanup_cycle_id` and `gateway_boot_id` reconciliation. |
| **Job serialization & WS updates** | `server/db.py:2681-2710` (`_job_dict`), `:1567,1598` (retention); `server/app.py:1493-1522` | `job_update` and `job_result` allow only `program` job statuses; retention purges `('programmed','failed','cancelled')` without checking `job_type`. | `_job_dict()` omits `job_type`, `cleanup_baseline_id`, `cleanup_strategy`, `cleanup_cycle_id`, `idempotency_key`, `dispatch_ack_at`. Cleanup statuses are absent. |
| **Release** | `server/db.py:2446-2474` (`release_board`); `server/app.py:810-816` | Checks owner/admin, rejects active `program` jobs, sets `reservations.status='released'`, returns `200 OK`. | **Directly frees the board without cleanup.** Does not handle `'releasing'` idempotently or enqueue a cleanup job. |
| **Admin reservation cancel** | `server/db.py:3364` (`admin_cancel_reservation`) | Checks active jobs for `reservation_id` and cancels reservation directly. | Same bypass: must route dirty boards through `RELEASE_REQUESTED` instead of freeing straight to `AVAILABLE`. |
| **Reservation expiry** | `server/db.py:1700-1718` (`expire_reservations`) | Sets `reservations.status='expired'` where `status='active' AND expires_at <= now`. | Drops expired dirty boards straight to unreserved/`AVAILABLE` (when `enforce_dirty_state=False`). Ignores in-flight jobs and never enqueues cleanup. |
| **Logout & user disconnect** | `server/app.py:780-783`; `server/db.py:207-214`, `:836-845` | `/api/v1/auth/logout` only sets `sessions.revoked=1`. `sessions` stores only `token_hash` (no opaque `session_id`, no `last_seen_at`, no user WebSocket); `reservations` has no `owner_session_id`. | Explicit logout does **not** release/clean session-bound reservations; no multi-session isolation or global logout exists; no `last_seen_at` exists to measure the `300 s` unexpected-disconnect grace window. |
| **Gateway offline / stale heartbeat** | `server/db.py:952-963`, `:995-1026`; `server/app.py:232-238`, `:1524-1528` | Marks `gateways.status='offline'` and `boards.operational_status='offline'`. | Leaves `remote_jobs` stuck non-terminal and leaves `cleanup_state` untouched (does not quarantine interrupted cleanup/programming). |
| **Server & gateway startup** | `server/main.py:145-252`; `gateway/agent.py:265`; `gateway/services/job_manager.py:166-197`; `gateway/services/board_manager.py:420-448` | `server/main.py` has **no** startup reconciliation hook. `gateway/agent.py:265` calls `job_mgr.recover_interrupted_jobs()` and discards its return count. No `gateway_boot_id` exists. `board_states` lacks dirty/cleanup mirror columns. | Neither central server nor gateway reconciles uncertain hardware state or reports recovered failures on `register`. |
| **Gateway execution** | `gateway/services/remote_client.py:235-465`; `gateway/services/programmer.py:97-105` | Single-thread per-board FIFO pipeline (`_intake_queues`, `_exec_threads`, `_active_prog_boards`). Always downloads bitstream and invokes `job_manager.submit_job()`. `JobStatus` covers `queued/validating/programming/programmed/failed`. | Does not recognize `cleanup_assign` or invoke `CleanupDispatcher`. No durable dispatch ACK or idempotency deduplication table. |
| **Frontend** | `web/static/js/api.js:114-122,372`; `web/static/js/app.js:187-209,935-1025,1727-1742,1855-1880`; `web/static/js/admin.js:728-845` | `handleRelease()` tells users *"Other users will be able to reserve it immediately."* CSS/status maps cover `available/reserved/busy/offline/unavailable/maintenance`. | Missing `cleaning`, `verifying_clean`, `cleanup_required`, `quarantined`, `manual_maintenance`, `interrupted`, `acknowledged` states; missing `202` release polling and admin quarantine/manual-verification/baseline views. |

---

## 3. Revised Universal Board Lifecycle & State-Transition Diagram

Preserves all Phase 1 `CleanupState` values (`idle`, `unknown_dirty`, `release_requested`, `cleaning`, `verifying_clean`, `cleanup_failed`, `quarantined`) and adds **`manual_maintenance`** (Decision 1A) strictly separated from `AVAILABLE`:

```mermaid
stateDiagram-v2
    [*] --> UNKNOWN_DIRTY: New/unverified board or unproven restart [dirty_flag=1]
    UNKNOWN_DIRTY --> STARTUP_RECONCILING: Server start [reservations blocked]
    STARTUP_RECONCILING --> AVAILABLE: Continuity proven [boot_id match + fresh identity + 0 mutations + prior clean cycle]
    STARTUP_RECONCILING --> UNKNOWN_DIRTY: Continuity unproven [dirty_flag=1]
    STARTUP_RECONCILING --> QUARANTINED: In-flight cleanup/Flash job interrupted [maintenance_mode=1]

    AVAILABLE --> RESERVED: reserve_board() [idle, dirty_flag=0, res=active]
    RESERVED --> PROGRAMMING: create_remote_job(program) [mark_board_dirty() SAME TXN + cycle rotated]
    PROGRAMMING --> IN_USE: job_result(programmed) [dirty_flag stays 1, res=active]
    PROGRAMMING --> RELEASE_REQUESTED: safe exit/cancel/fail/timeout + logout/expiry/disconnect
    IN_USE --> PROGRAMMING: next program job [dirty_flag stays 1]
    IN_USE --> RELEASE_REQUESTED: explicit release / explicit logout / expiry / 300s disconnect / admin-cancel

    RESERVED --> AVAILABLE: release/logout/expiry ONLY if can_skip_cleanup()==True
    RESERVED --> RELEASE_REQUESTED: release/logout/expiry if dirty_flag=1

    UNKNOWN_DIRTY --> RELEASE_REQUESTED: admin auto-cleanup trigger
    UNKNOWN_DIRTY --> MANUAL_MAINTENANCE: admin marks manual-only [dirty_flag=1]

    RELEASE_REQUESTED --> CLEANING: gateway ACK + claim cleanup [same cleanup_cycle_id, per-board FIFO lock]
    CLEANING --> VERIFYING_CLEAN: adapter completed cleanup phase [same cleanup_cycle_id]
    VERIFYING_CLEAN --> AVAILABLE: automated job_result(cleaned, verified is True, matching cycle_id) [dirty_flag=0]

    RELEASE_REQUESTED --> CLEANUP_FAILED: GW offline / auto_cleanup_disabled / no adapter / dispatch timeout
    CLEANING --> CLEANUP_FAILED: error / timeout / identity mismatch / GW disconnect / interrupted
    VERIFYING_CLEAN --> CLEANUP_FAILED: verify fail / protected SHA mismatch / non-bool verified
    CLEANUP_FAILED --> QUARANTINED: auto-quarantine [maintenance_mode=1, dirty_flag=1]

    QUARANTINED --> RELEASE_REQUESTED: admin re-run auto cleanup [new cleanup_cycle_id]
    QUARANTINED --> MANUAL_MAINTENANCE: Decision 1A single-admin resolve [manual_attestation_ref, dirty_flag=1]
    QUARANTINED --> UNKNOWN_DIRTY: Decision 1A single-admin resolve [manual_attestation_ref, dirty_flag=1]

    MANUAL_MAINTENANCE --> RELEASE_REQUESTED: admin triggers auto cleanup once validated [new cleanup_cycle_id]
    MANUAL_MAINTENANCE --> AVAILABLE: Decision 1B dual-control manual verify [operator != approver + cycle_id + checklist + evidence]
```

> [!NOTE]
> **Hard invariants:**
> - **Decision 1A** (`QUARANTINED -> MANUAL_MAINTENANCE` or `QUARANTINED -> UNKNOWN_DIRTY`) may be executed by **one** authorized admin, **never** clears `dirty_flag`, and **never** transitions to `AVAILABLE`.
> - **Decision 1B** (`MANUAL_MAINTENANCE` / `UNKNOWN_DIRTY` → `AVAILABLE` via manual evidence) requires **two distinct authorized people (`approver_id != operator_id`)**, is bound to the current `cleanup_cycle_id`, and **never** inserts or reuses a `remote_jobs` cleanup row. Automated cleanup verification remains a completely separate workflow.
> - **Startup reconciliation** completes before any `reserve_board()` call is allowed (`503 startup_reconciling`).

---

## 4. Administrative Quarantine Resolution & Manual Cleanup Verification (Decision 1)

### Workflow A — Administrative Quarantine Resolution (`QUARANTINED -> MANUAL_MAINTENANCE | UNKNOWN_DIRTY`)
**Purpose:** Allow **one** authorized administrator to clear an incident lock *for triage or moving a board into manual servicing* without claiming the hardware is clean.

- **Endpoint:** `POST /api/v1/admin/boards/{board_id}/quarantine/resolve` (admin-only; `403` for standard users).
- **Required fields:**
  - `target_state`: strictly `"manual_maintenance"` or `"unknown_dirty"` (`400` on `"idle"`/`"available"` — **forbidden!**).
  - `manual_attestation_ref`: non-empty unique ticket/incident reference (e.g., `INC-2026-0042`, validated safe string).
  - `reason`: non-empty written explanation of root cause / action taken (min 10 chars, control-stripped).
- **Effects (atomic transaction):**
  - Verifies current `cleanup_state` is `quarantined` or `cleanup_failed` and zero jobs are currently executing on `board_id`.
  - Records row in new `manual_quarantine_resolutions` table (`resolution_id`, `board_id`, `from_state`, `to_state`, `manual_attestation_ref`, `reason`, `admin_user_id`, `cleanup_cycle_id`, `resolved_at`).
  - Sets `boards.cleanup_state = target_state`, keeps **`dirty_flag = 1`**, clears `last_cleaned_at = NULL` & `last_cleanup_job_id = NULL`, rotates `cleanup_cycle_id = uuid4().hex` so no pre-quarantine job can replay.
  - For `manual_maintenance`: keeps `maintenance_mode = 1` (non-reservable, `409 board_maintenance`).
  - For `unknown_dirty`: clears quarantine `maintenance_mode` flag only if board has no separate admin maintenance lock; board remains dirty (`409 board_dirty` when `enforce_dirty_state=True`, or `409 board_maintenance` if manual-only).
  - Emits high-severity `audit_log` entry (`board_quarantine_resolved`).
- **Prohibitions:** Never sets `dirty_flag = 0`, never sets `cleanup_state = 'idle'`, never writes to `remote_jobs`.

### Workflow B — Manual Cleanup Verification (Separate Dual-Control Evidence Path)
**Purpose:** Record physically performed, checklist-driven cleanup for boards that lack automated adapters (e.g., `DE10-Standard`, `Shrike Lite` prior to Phase 6, or one-off manual recovery) without mimicking automated `remote_jobs` evidence.

- **Endpoint:** `POST /api/v1/admin/boards/{board_id}/manual-cleanup-verify` (two-person approval: authenticated **operator** submits evidence, distinct authenticated **approver** signs off — **server verifies `approver_id != operator_id` and both hold authorized roles**).
- **Mandatory evidence fields (all rejected if missing/blank):**
  1. `cleanup_cycle_id`: must equal the board's current active `boards.cleanup_cycle_id` (`409 cleanup_job_cycle_mismatch`).
  2. `maintenance_ref`: ticket/procedure reference (`manual_attestation_ref` equivalent, unique per cycle).
  3. `physical_identity_verified`: literal `True` + recorded observed identifier (`observed_ftdi_serial` and/or `observed_usb_path` matching registered slot identity; `409 identity_mismatch` if different).
  4. `checklist_id` & `checklist_revision`: must match an approved board-specific manual cleanup checklist entry & revision (e.g., `mdp01_manual_v1` rev `1`, `de10_manual_v1` rev `1`) — stored in read-only versioned checklist catalog; free-form unversioned checklists rejected.
  5. `checklist_results`: dictionary verifying every required step in that checklist revision is literal `True` (all-pass required).
  6. `evidence_refs` & `evidence_summary`: structured summary plus off-band artifact reference/SHA-256 digests (no raw filesystem paths accepted from client).
  7. **`operator_id` & `operator_performed_at`:** authenticated operator who physically performed and verified the checklist (never spoofed from client body).
  8. **`approver_id` & `approved_at`:** **distinct** authenticated authorized approver (`403 self_approval_forbidden` if `approver_id == operator_id` — **mandatory for ALL manual cleanup verifications transitioning a board back to `AVAILABLE`**).
- **Persistence & transition (atomic):**
  - Inserts immutable record into dedicated `manual_cleanup_verifications` table (`verification_id`, `board_id`, `cleanup_cycle_id`, `maintenance_ref`, `checklist_id`, `checklist_revision`, `checklist_results_json`, `observed_serial`, `observed_usb_path`, `operator_id`, `operator_performed_at`, `approver_id`, `approved_at`, `evidence_refs_json`, `evidence_summary`, `evidence_sha256`, `status`, `verified_at`).
  - Allowed **only** from `manual_maintenance` or `unknown_dirty` (never directly from `quarantined` — must complete Workflow A first so quarantine root cause is formally resolved!).
  - Two-step draft→approve flow (`pending_approval` → `approved` via separate `POST /api/v1/admin/manual-cleanup-verifications/{verification_id}/approve`) so the operator and approver each authenticate in their own session — zero password sharing!
  - Only upon distinct approver sign-off (checking `cleanup_cycle_id` is still active!) sets `boards.cleanup_state = 'idle'`, `dirty_flag = 0`, `last_cleaned_at = now`, `last_cleanup_job_id = NULL`, **`last_clean_source = 'manual_verification'`**, **`last_manual_verification_id = verification_id`**, `maintenance_mode = 0`.
  - Updates `has_verified_clean` in `_board_view()` to accept **either** `(last_clean_source == 'automated_job' and last_cleanup_job_id is not None)` **or** `(last_clean_source == 'manual_verification' and last_manual_verification_id is not None)`. Automated `set_board_cleanup_state(..., IDLE)` remains a completely separate workflow and continues to require a real `remote_jobs` row with `verification.verified is True` — **manual verification can never weaken or substitute for automated verification checks.**
- **Prerequisite gate before enabling Workflow B in production:** Written board-specific checklists (incl. protected-region rules) must be reviewed and approved before any board receives `manual_cleanup_checklist_id` entries; `has_verified_clean` for `manual_verification` expires identically on `mark_board_dirty()` or unproven server restart.

---

## 5. Strict Central Server Startup & Gateway Continuity Reconciliation (Decision 2)

### Persistent Gateway Boot/Session Identity & Continuity Lifecycle
- **`gateway_boot_id` lifecycle:**
  - Generated as a cryptographically random `uuid.uuid4().hex` **by the `gateway.agent` process at startup** (in memory only — **never** persisted to disk).
  - **Remains stable** for the entire lifetime of that running `gateway.agent` process.
  - **Survives central-server-only restarts** because the already-running gateway agent keeps executing, detects the dropped WebSocket, reconnects, and re-sends the **same** `gateway_boot_id` in `register` / heartbeats.
  - **Changes immediately whenever the `gateway.agent` process restarts** (forcing a mismatch with `boards.last_clean_boot_id` and invalidating prior clean-state evidence unless a separate durable mechanism can independently prove continuity).
  - On `register` (WS connect), gateway sends:
    - `gateway_boot_id`
    - `gateway_started_at`
    - `recovered_jobs`: list of local jobs recovered as `interrupted` by `job_manager.recover_interrupted_jobs()` during this boot
    - `boards`: fresh hardware scan **plus** local mirror `board_states.{dirty_flag, cleanup_state, cleanup_cycle_id, active_job_id, last_clean_job_id, last_clean_boot_id}`
- Central server persists `gateways.active_boot_id` and `boards.last_clean_boot_id` (plus `boards.last_clean_serial` / `boards.last_clean_usb_path`).
- **Gateway restart rule:** If the gateway agent restarts (`new boot_id != last_clean_boot_id`) or continuity cannot be established, prior clean-state evidence **must be invalidated** (`cleanup_state='unknown_dirty'`, `dirty_flag=1`) unless a separate durable, hardware-attested mechanism (none enabled in Phase 2) independently proves continuity.

### Startup Reconciliation Algorithm (`server/main.py` before accepting HTTP reservations)
1. **Enter reconciliation gate:** Set in-memory `server.reconciling = True` (persisted startup audit row `server_startup_reconciliation_started`). While `reconciling == True`, `reserve_board()` and `create_remote_job()` return **`503 startup_reconciling`**.
2. **Interrupt all non-terminal jobs in `remote_jobs`:**
   - Any `program` job in `('queued', 'dispatched', 'acknowledged', 'validating', 'programming')`:
     - If `'queued'` (never sent to gateway — `dispatch_ack_at IS NULL` and `dispatched_at IS NULL`): mark `cancelled` (`server_restarted_before_dispatch`) — safe because command provably never left the server (still keep board dirty if already dirty).
     - If `'dispatched'`, `'acknowledged'`, `'validating'`, or `'programming'`: mark **`interrupted`** (`error_code='server_restarted_uncertain'`). Set board `dirty_flag = 1`, `cleanup_state = 'quarantined'` for non-volatile targets (`mdp_spi_flash`) or `'unknown_dirty'` for volatile CRAM targets (wait until gateway reconnect confirms!).
   - Any `cleanup` job in `('queued', 'dispatched', 'acknowledged', 'cleaning', 'verifying_clean')`:
     - If `'queued'` (never dispatched): mark `failed` (`server_restarted_before_dispatch`), board stays `unknown_dirty` (or `quarantined` if it originated from quarantine retry).
     - If `'dispatched'` or further: mark **`interrupted`** (`server_restarted_during_cleanup`), transition board to **`QUARANTINED`** (`maintenance_mode = 1`, `dirty_flag = 1`, clear `last_cleaned_at` / `last_cleanup_job_id`).
3. **Evaluate every board's clean-state continuity (fail-closed):**
   - Initially place every board in a **pending-reconciliation** flag (`boards.reconciliation_state = 'pending'`).
   - Clear `reconciliation_state = 'done'` and **preserve** `cleanup_state='idle', dirty_flag=0` **ONLY IF ALL FIVE hold** upon gateway `register`:
     1. Gateway reconnects with **`msg.gateway_boot_id == boards.last_clean_boot_id`** (exact same live gateway process — did NOT restart!).
     2. Gateway reports **zero** `recovered_jobs` and **zero** active/in-flight jobs for `board_id`.
     3. Fresh live physical identity matches recorded `last_clean_serial` / `last_clean_usb_path` (no swap/disconnect).
     4. Local gateway `board_states` mirror confirms `dirty_flag == 0`, matching `cleanup_cycle_id`, and `last_clean_job_id == central.last_cleanup_job_id`.
     5. Central DB confirms zero `remote_jobs` created for `board_id` after `boards.last_cleaned_at`.
   - **If ANY of (1)–(5) fails (or gateway does not reconnect within `startup_reconcile_timeout_seconds`, e.g., `30 s`):** set `cleanup_state = 'unknown_dirty'`, `dirty_flag = 1`, clear `last_cleaned_at`/`last_cleanup_job_id`/`last_clean_boot_id`, rotate `cleanup_cycle_id`, and mark `reconciliation_state = 'done'`.
4. **Release startup gate:** Once every board's reconciliation is settled (or timeout expires and unproven boards flip to `unknown_dirty`), clear `server.reconciling = False` and log `server_startup_reconciliation_complete` with counts (`preserved_clean`, `marked_dirty`, `quarantined`, `interrupted_jobs`).

### Gateway-Local Dirty Persistence Cooperation
- `gateway/services/board_manager.py` adds additive `board_states` columns: `dirty_flag INTEGER NOT NULL DEFAULT 1`, `cleanup_state TEXT NOT NULL DEFAULT 'unknown_dirty'`, `cleanup_cycle_id TEXT`, `active_job_id TEXT`, `last_clean_job_id TEXT`, `last_clean_boot_id TEXT`, `last_clean_serial TEXT`, `last_clean_usb_path TEXT`.
- Gateway flips `dirty_flag = 1` locally **before** invoking any mutating subprocess, and clears it locally **only** after `CleanupDispatcher` returns `CLEANED` + literal `verified is True` for the active `cleanup_cycle_id`.
- On gateway restart, `recover_interrupted_jobs()` marks every stale local non-terminal job **`interrupted`** (persisting `recovered_jobs` in SQLite so they survive multiple reconnect attempts until ACKed by central server!), forces local `dirty_flag = 1`, and reports them on `register`.

---

## 6. Release, Multi-Session Explicit Logout (Decision 3) & Unexpected Disconnect (`300 s`)

### Session-Bound Reservation Ownership & Legacy Migration Rules
- Add opaque `sessions.session_id TEXT` (unique UUID — never expose or copy `token_hash` into `reservations` or audit logs) and `reservations.owner_session_id TEXT` (nullable **only** for pre-migration legacy rows).
- When `reserve_board()` creates a new reservation, it binds `owner_session_id = caller_session.session_id`.
- **Legacy reservation ownership (`owner_session_id IS NULL`):**
  1. **No invented session IDs:** Existing reservations migrated with `owner_session_id = NULL` **must remain `NULL`**. Migrations must never backfill or fabricate a synthetic session ID.
  2. **Single-session logout:** `POST /api/v1/auth/logout` **must not** release any reservation whose `owner_session_id` is `NULL` or cannot be matched to the caller's session.
  3. **Global logout:** `POST /api/v1/auth/logout-all` **may** release all reservations belonging to the authenticated `user_id`, including legacy sessionless rows (`owner_session_id IS NULL`), using verified `reservations.user_id == caller.user_id` ownership.
  4. **Explicit release / admin cancel:** `POST /api/v1/boards/{id}/release` and admin cancel remain valid for legacy rows via verified `user_id` ownership or admin role.
  5. **Expiry unchanged:** Reservation expiry (`expires_at <= now`) continues to trigger the normal `RELEASE_REQUESTED` cleanup lifecycle for legacy rows and **must never** return a board directly to `AVAILABLE`.

### Step-by-Step Release & Explicit Logout Workflow
1. **Authenticate & check ownership:**
   - `POST /api/v1/boards/{board_id}/release`: owner or admin (else `403 not_reservation_owner`).
   - **Single-session explicit logout (`POST /api/v1/auth/logout`):** revokes **only** the caller's session (`token_hash`) and initiates immediate `RELEASE_REQUESTED` **only** for active reservations where `owner_session_id == caller_session.session_id`. **Reservations owned by the user's other active sessions and any legacy reservations with `owner_session_id IS NULL` are untouched.**
   - **Global logout (`POST /api/v1/auth/logout-all`):** revokes **all** non-revoked sessions belonging to `user_id` and initiates immediate `RELEASE_REQUESTED` for **all** active reservations owned by that user (including legacy sessionless rows with `owner_session_id IS NULL`, verified via `user_id`).
2. **Idempotency & exclusive lock (`CentralStore._lock`):**
   - If `reservations.status == 'releasing'` or `boards.cleanup_state` is already in `('release_requested', 'cleaning', 'verifying_clean')`: **do not** spawn a second cleanup job; return `202 Accepted` with the existing `cleanup_job_id` (`idempotent: true`).
   - Concurrent/repeated `POST /logout`, `POST /logout-all`, or `POST /release` requests are strictly idempotent (zero duplicate cleanup jobs, zero errors if session already revoked).
3. **Safe handling of active `program` jobs (never run cleanup concurrently!):**
   - **On explicit `POST /release`:** if any `program` job is in `('queued','dispatched','acknowledged','validating','programming')`, return `409 board_busy` (user cancels queued job first or waits).
   - **On explicit `POST /logout` or `POST /logout-all`:**
     - If a `program` job is `'queued'` (never dispatched): atomically mark `'cancelled'` (`user_logout`), then immediately enter `RELEASE_REQUESTED`.
     - If a `program` job is `'dispatched'` or `'acknowledged'` (sent to gateway, execution not confirmed started): send `job_cancel`, set reservation to `status = 'releasing'` (`pending_cleanup_after_job = 1`), keep `dirty_flag = 1`, and wait for gateway's `cancelled`/`failed`/`interrupted` acknowledgement before dispatching cleanup!
     - If a `program` job is `'validating'` or `'programming'` (subprocess may be writing hardware): **do not abort mid-Flash/JTAG write and do not start cleanup concurrently!** Set reservation to `status = 'releasing'` (`pending_cleanup_after_job = 1`), emit `logout` audit warning, and let the sweep/completion handler start `RELEASE_REQUESTED` the moment the `program` job reaches a terminal state (`programmed`, `failed`, `cancelled`, or `interrupted`). Return `200 OK` from `/logout` (or `/logout-all`) with `releasing_boards: [...]` and `untouched_other_session_boards: [...]`.
4. **Skip vs Cleanup (fail-closed):**
   - Call `can_skip_cleanup()` (`gateway/services/cleanup.py:139`) requiring `dirty_flag == 0`, valid `last_cleaned_at` + clean evidence (`last_cleanup_job_id` or `last_manual_verification_id`), unchanged physical identity, and zero mutating jobs since clean.
   - If `True`: atomically close reservation (`status='released'`), return `200 OK` (`cleanup_required: false`).
   - If `False` (default): atomically set `reservations.status='releasing'`, rotate `boards.cleanup_cycle_id = uuid4().hex`, clear `last_cleaned_at`/`last_cleanup_job_id`/`last_manual_verification_id`/`last_clean_boot_id`, set `dirty_flag=1`, `cleanup_state='release_requested'`, insert unique `remote_jobs` row (`job_type='cleanup'`, `idempotency_key=f"cleanup:{board_id}:{cycle_id}"`), guarded by partial unique index `idx_one_active_cleanup_per_board`.
5. **Dispatch & execute:** See Section 7 for exact `cleanup_assign` → `acknowledged` → `cleaning` → `verifying_clean` → `cleaned` flow on the gateway's per-board FIFO executor lane.
6. **Verify & finalize:** Clear `dirty_flag=0` and transition to `AVAILABLE` **only** on literal `verification.verified is True` + matching `cleanup_cycle_id` + matching board identity; close reservation (`status='released'`). On any failure or timeout, transition `-> CLEANUP_FAILED -> QUARANTINED` (`maintenance_mode=1`, `dirty_flag=1`) and close the reservation so user quota isn't leaked while the board stays non-reservable.

### Unexpected Disconnect (`disconnect_cleanup_grace_seconds = 300`)
- Applies **only** to unexpected loss of a session (network drop, closed browser tab, expired session without explicit logout).
- Add additive `sessions.last_seen_at TEXT` (throttled write, max once per `15–30 s` on authenticated requests) + optional `POST /api/v1/auth/heartbeat` every `60 s` while a tab holds an active reservation.
- In `_sweep_loop()`:
  - For a reservation with `owner_session_id` set: check **that owning session's** `last_seen_at` (so an unrelated live tab in another session cannot keep an abandoned session's board locked forever). Once `revoked == 1` *(unexpected revocation, e.g., expiry)* or `now - last_seen_at > 300s` with no active `program` job, trigger `RELEASE_REQUESTED` (`trigger='session_disconnect'`, `requested_by='disconnect-grace-sweep'`).
  - For migrated legacy rows with `owner_session_id IS NULL` (**conservative, zero-attribution policy**): the per-session disconnect-grace sweep **must skip** these rows and **must never** attribute them to an unrelated active session (neither using another session's `last_seen_at` to extend/suppress grace nor tearing them down on another session's disconnect). They remain strictly bounded by their own `reservations.expires_at` TTL (or explicit user release, global `logout-all`, or admin cancel), and upon expiry **still** enter the normal `RELEASE_REQUESTED` cleanup lifecycle — never returning straight to `AVAILABLE`.
- Activity on the owning session within `300 s` cancels the grace countdown seamlessly (and activity on an unrelated session never extends a legacy row's `expires_at`).

---

## 7. Gateway Job-Dispatch Correctness, State Machine & Reconnect Reconciliation

> [!CAUTION]
> **Fix root cause, not symptom:** Merely adding `"dispatched"` to `ALLOWED_GATEWAY_JOB_STATUSES` (`server/db.py:147`) is **insufficient** because it would still allow out-of-order regressions, duplicate execution on reconnect, lost acknowledgements, and ambiguous recovery when the server cannot tell whether a command ran.

### Complete Remote Job State Machines (Split by `job_type`)

Both `program` and `cleanup` jobs share durable dispatch/acknowledgement mechanics and carry a unique **`idempotency_key`** (`UNIQUE` index on `remote_jobs.idempotency_key`), **`cleanup_cycle_id`** (mandatory for `cleanup`), **`dispatch_attempt_count`**, **`dispatched_at`**, **`acknowledged_at`**, **`started_at`**, and **`gateway_boot_id`**:

```mermaid
stateDiagram-v2
    state "Program Job Lifecycle (job_type='program')" as PROG {
        p_queued: queued
        p_disp: dispatched
        p_ack: acknowledged
        p_val: validating
        p_run: programming
        p_ok: programmed [terminal]
        p_fail: failed [terminal]
        p_int: interrupted [terminal]
        p_can: cancelled [terminal]
        p_queued --> p_disp: server puts job_assign on outbox [mark_board_dirty committed]
        p_queued --> p_can: cancel before send / logout / restart
        p_disp --> p_ack: gateway durable persist + job_ack
        p_disp --> p_can: cancel acked before start
        p_disp --> p_int: GW disconnect / server restart (exec unknown!)
        p_ack --> p_val: gateway starts validation
        p_ack --> p_can: cancel before validating
        p_ack --> p_int: GW disconnect / restart
        p_val --> p_run: subprocess starting [irreversible]
        p_val --> p_fail: validation error (no HW write)
        p_val --> p_int: GW disconnect / restart
        p_run --> p_ok: subprocess RC=0
        p_run --> p_fail: subprocess error / timeout
        p_run --> p_int: GW disconnect / restart mid-write
    }
```

```mermaid
stateDiagram-v2
    state "Cleanup Job Lifecycle (job_type='cleanup')" as CLN {
        c_queued: queued
        c_disp: dispatched
        c_ack: acknowledged
        c_run: cleaning
        c_ver: verifying_clean
        c_ok: cleaned [terminal - verified is True]
        c_fail: failed [terminal]
        c_ns: not_supported [terminal]
        c_q: quarantined [terminal]
        c_int: interrupted [terminal]
        c_queued --> c_disp: server sends cleanup_assign [same cycle_id]
        c_queued --> c_fail: GW offline / auto_cleanup_disabled / restart
        c_disp --> c_ack: gateway durable persist + job_ack
        c_disp --> c_int: GW disconnect / ack timeout / restart
        c_ack --> c_run: CleanupDispatcher starts [FIFO lock held]
        c_ack --> c_int: GW disconnect / restart
        c_run --> c_ver: cleanup phase succeeded; verifying
        c_run --> c_fail: adapter error / timeout
        c_run --> c_ns: stub / disabled adapter
        c_run --> c_q: identity mismatch / missing selector
        c_run --> c_int: GW disconnect / restart
        c_ver --> c_ok: literal verified is True + cycle_id match
        c_ver --> c_fail: verification failed / SHA mismatch / non-bool
        c_ver --> c_int: GW disconnect / restart
    }
```

### Explicit Legal Transition Tables (Server-Enforced)
- **`PROGRAM_JOB_TRANSITIONS`** (strictly forward-only; **never** regresses `programming -> validating` or overwrites any terminal state):
  - `queued` → `{dispatched, cancelled, interrupted}`
  - `dispatched` → `{acknowledged, cancelled, interrupted, failed}`
  - `acknowledged` → `{validating, cancelled, interrupted, failed}`
  - `validating` → `{programming, failed, interrupted}`
  - `programming` → `{programmed, failed, interrupted}`
  - Terminal `{programmed, failed, cancelled, interrupted}` → `∅` (immutable).
- **`CLEANUP_JOB_TRANSITIONS`** (strictly forward-only):
  - `queued` → `{dispatched, failed, not_supported, quarantined, interrupted}`
  - `dispatched` → `{acknowledged, failed, not_supported, quarantined, interrupted}`
  - `acknowledged` → `{cleaning, failed, not_supported, quarantined, interrupted}`
  - `cleaning` → `{verifying_clean, failed, not_supported, quarantined, interrupted}`
  - `verifying_clean` → `{cleaned, failed, quarantined, interrupted}`
  - Terminal `{cleaned, failed, not_supported, quarantined, interrupted}` → `∅` (immutable).
- **Cross-type protection:** A `program` job can never transition to `cleaning`/`verifying_clean`/`cleaned`; a `cleanup` job can never transition to `validating`/`programming`/`programmed`.
- **Legacy UI compatibility:** `web/static/js/app.js:1727,1739` already lists `"dispatched"`; extend cancel guard to `["queued","dispatched","acknowledged"]`, progress stepper to include `"acknowledged"` and terminal `"interrupted"`, and keep `"programmed"` / `"failed"` / `"cancelled"` unchanged.

### Backward Compatibility Audit (Producers, Consumers, Serializers & Tests)
Verified across `gh_m18_wt` at `419a410`:
- **Existing tests:** `tests/test_m7_host_server.py:76`, `tests/test_m9_e2e_remote_access.py:115`, and `tests/test_new_arch_step_c_api.py:215` assert the boolean `res["dispatched"]` flag — **none** assert `job["status"] == "queued"` immediately after `dispatch_job_if_connected()`. Transitioning `queued -> dispatched` cleanly preserves those tests.
- **Server producers/consumers:** `server/db.py:147` (`ALLOWED_GATEWAY_JOB_STATUSES`), `:1654` (summary count), `:2588` (`cancel_remote_job` — extend to `("queued","dispatched","acknowledged")`), `:2605` (atomic cancel `WHERE`), `:2754` (`update_job_from_gateway`), `:3418` (admin filter), `:1567,1598` (bitstream retention — must exclude `job_type='cleanup'`), and `:1356,1428,2462,3373` (active-job guards — include `'acknowledged','cleaning','verifying_clean'`).
- **Frontend (`web/static/js/app.js`):** 12 sites already list `"dispatched"` (`:187,423,480,586,616,641,732,784,1727,1739,1772,2330`); add `"acknowledged"` alongside `"dispatched"` in active/cancel checks and progress stepper, and display `"interrupted"` as a distinct warning terminal state without breaking `"programmed"`, `"failed"`, or `"cancelled"`.
- **Legacy `job_update` / `job_result` compatibility:** Existing gateway `job_update` values (`validating`, `programming`, `programmed`, `failed`, `cancelled`) remain valid inside `PROGRAM_JOB_TRANSITIONS` — no arbitrary transitions permitted.

### Approved Timeouts (Strict Separation: Mocked vs Physical)
- **Dispatch acknowledgement timeout (`dispatch_ack_timeout_seconds`):** **`15 s`**. A missed `job_ack` transitions the job to uncertain **`interrupted`** (`dispatch_ack_timeout`), keeps `dirty_flag=1`, triggers gateway reconciliation, and **never** blind-redispatches.
- **Mocked cleanup execution timeout (`mock_cleanup_timeout_seconds`):** **`30 s`**. A mocked cleanup timeout fails closed (`CLEANUP_FAILED -> QUARANTINED`, `maintenance_mode=1`, `dirty_flag=1`).
- **Physical adapter timeouts (Phases 3–6):** **No generic `30 s` timeout may be assumed safe for all FPGA families.** Every physical adapter must define and physically validate its own execution timeout and recovery procedure before `auto_cleanup_supported=True` (current design targets: `MDP-01` SPI Flash erase+1 MiB readback `120 s`, `MDP-02`/`MDP-03` CRAM `45 s`, `PYNQ-Z2`/`ECP5` `60 s`, `Shrike Lite` TBD in Phase 6).

### Durable Dispatch Acknowledgement & Idempotency Key
1. **Stable `idempotency_key`:** Generated atomically in `remote_jobs` at creation:
   - `program`: `prog:<board_id>:<job_id>`
   - `cleanup`: `cleanup:<board_id>:<cleanup_cycle_id>` (guaranteed unique per cleanup cycle!)
   - Enforced by `UNIQUE INDEX idx_remote_jobs_idempotency_key ON remote_jobs(idempotency_key)`.
2. **Protocol handshake (`job_assign` / `cleanup_assign` → durable `job_ack`):**
   - Server sets `status = 'dispatched'`, `dispatched_at = now`, `gateway_boot_id = gw.active_boot_id`, `dispatch_attempt_count += 1` **before** `outbox.put(msg)`.
   - Gateway **persists** `(job_id, idempotency_key, job_type, cleanup_cycle_id, status='acknowledged')` into SQLite `gateway.db` (`jobs` table, `UNIQUE(idempotency_key)`) **before** starting intake/execution, then sends `{"type": "job_ack", "job_id": ..., "idempotency_key": ..., "gateway_boot_id": ..., "accepted": true, "duplicate": bool}`.
   - **Duplicate dispatch prevention:** If `gateway.db` already contains `idempotency_key`:
     - **Do NOT re-execute!**
     - Reply `job_ack(duplicate=true, local_status=...)` and re-emit the stored terminal `job_result` if already finished (or current progress if still running).
   - **Missed ACK handling (`dispatch_ack_timeout_seconds = 15 s`):** If a `dispatched` job receives no `job_ack` within `15 s`, transition it to **`interrupted`** (`dispatch_ack_timeout`) and trigger gateway reconciliation — **never** blindly re-dispatch as a new command! Keep `dirty_flag=1` and quarantine cleanup / non-volatile Flash jobs.

### Reconnect Reconciliation (Replaces Blind `dispatch_queued_for_gateway()`)
On every gateway `register` (`server/app.py:1470`):
1. Gateway includes `gateway_boot_id`, `active_jobs` (currently running/acknowledged local jobs with `idempotency_key`), `unacked_results` (terminal local results not yet confirmed via `job_result_ack`), and `recovered_jobs` (marked `interrupted` during gateway boot).
2. Server replays any `unacked_results` idempotently (applying `cleanup_cycle_id` + terminal-immutability checks) and sends `job_result_ack`.
3. Server processes `recovered_jobs`: marks matching server jobs `interrupted`, keeps `dirty_flag=1`, quarantines interrupted cleanup / Flash jobs.
4. For any server job still in `('dispatched', 'acknowledged', 'validating', 'programming', 'cleaning', 'verifying_clean')`:
   - If present in gateway `active_jobs` with **same `gateway_boot_id` AND same `idempotency_key`**: keep tracking seamlessly (no duplicate dispatch!).
   - Otherwise (missing from gateway or `gateway_boot_id` changed): transition server job to **`interrupted`** (`execution_unknown_after_reconnect`), keep `dirty_flag=1`, and **quarantine** cleanup jobs or non-volatile Flash programming jobs!
5. For any server job still in `'queued'` (`dispatched_at IS NULL` — provably never sent):
   - **`program` jobs:** dispatch **only if** reservation is still `active`, board is not `releasing`/`quarantined`/`maintenance`, and `dirty_flag==1` (otherwise cancel as `stale_queued_job`).
   - **`cleanup` jobs:** dispatch **only if** `job.cleanup_cycle_id == board.cleanup_cycle_id` and `board.cleanup_state == 'release_requested'` (otherwise fail as `stale_cleanup_cycle`).

### Uncertain Execution Rule ("Did the command run?")
Whenever the central server cannot prove whether a dispatched `program` or `cleanup` command ran on hardware (lost WS before `job_ack`, crash mid-`programming`, missing `active_jobs` entry on reconnect, or `server_restarted` after `dispatched_at`):
- **Never** assume it did not run.
- **Never** blindly re-enqueue a new mutating job with a new `idempotency_key`.
- Mark the job **`interrupted`**, preserve **`dirty_flag = 1`**, and:
  - For **cleanup jobs** or **non-volatile Flash (`mdp_spi_flash`)**: immediately **`QUARANTINED`** (`maintenance_mode = 1`).
  - For **volatile CRAM programming jobs**: mark **`UNKNOWN_DIRTY`** (or `QUARANTINED` if active cleanup was pending), requiring verified cleanup before `AVAILABLE`.

---

## 8. Progressive Dirty-State Enforcement & Reservation Error Semantics (Decisions 4 & 5)

### Progressive Per-Board / Per-Family Enforcement Rollout (Decision 4)
- Keep global `DEFAULT_PLATFORM_SETTINGS["enforce_dirty_state"] = False` throughout Phase 2 planning, mocked implementation, and hardware validation.
- Add declarative per-family/per-board enforcement configuration (e.g., `platform_settings["enforce_dirty_state_targets"]`: list of enabled `board_family` / `board_id` scopes, default `[]`), evaluated as:
  `effective_enforce = bool(settings["enforce_dirty_state"]) or (board_id in targets) or (board_family in targets)`
- **Phase-by-phase enablement:**
  1. **Phase 2 (mocked):** Global `False`, targets `[]`. Tests exercise `True` and scoped targets independently in isolated temp DBs.
  2. **Phase 3 (`MDP-01`):** Enable on `mdp-01` **only after** live `iceprog -i 64 -e 131072` verification passes and `mdp_spi_flash_u37_erase_s0_s1` flips to `auto_cleanup_supported=True, physical_validation_status='passed'`.
  3. **Phase 4 (`MDP-02`/`MDP-03`):** Enable per board (`mdp-02`, `mdp-03`) **only after** idle CRAM bitstreams pass electrical & visual tests. **Does NOT enable `PYNQ-Z2`, `ECP5-5G Versa`, `Shrike Lite`, or `DE10-Standard`.**
  4. **Phase 5 (`PYNQ-Z2`, `ECP5-5G Versa`):** Enable per family/slot after physical verification.
  5. **Phase 6 (`Shrike Lite`, `DE10-Standard`):** Remain manual-only until separate hardware audit/integration passes.
- **Final global production enablement gate (`enforce_dirty_state = True`):** Requires **all** enabled/reservable boards to have **either** (a) `auto_cleanup_supported=True` + `physical_validation_status='passed'` **or** (b) an explicitly approved, versioned manual-maintenance checklist + operator sign-off — plus zero unvalidated reservable boards and operator approval of the cutover runbook.

### Reservation Error Codes, API Structure & Frontend Behavior (Decision 5)

Every `409 Conflict` from `POST /api/v1/boards/{board_id}/reserve` uses the existing JSON envelope `{"error": {"code": ..., "message": ..., "board_state": ...}}` (standard user messages remain free of USB paths, serials, or internal job/cycle IDs):

| HTTP & `error.code` | Exact Trigger | User Message & Reserve Button | Admin Portal Display & Action |
|---|---|---|---|
| **`409 board_quarantined`** | `cleanup_state in ('cleanup_failed', 'quarantined')` | *"Board is quarantined pending administrator investigation."* Button: **Quarantined** (disabled). | Red `QUARANTINED` badge + `cleanup_error` + **Re-run Cleanup** and **Resolve Quarantine (Workflow A)** buttons. |
| **`409 board_maintenance`** | Manual maintenance flag, `cleanup_state == 'manual_maintenance'`, or effective dirty-state enforcement on a board with `auto_cleanup_supported=False` | *"Board requires manual maintenance before it can be reserved."* Button: **Maintenance** (disabled). | Amber `MAINTENANCE` badge + `manual_attestation_ref` + checklist status + **Manual Cleanup Verify (Workflow B)**. |
| **`409 board_dirty`** | Effective dirty-state enforcement active, board has `auto_cleanup_supported=True`, and `dirty_flag=1` / `cleanup_state == 'unknown_dirty'` | *"Board requires cleanup verification before reservation."* Button: **Cleanup Required** (disabled). | Amber `CLEANUP REQUIRED` badge + `dirty_flag=true` + **Run Cleanup** button. |
| **`409 board_cleaning`** | `cleanup_state in ('release_requested', 'cleaning', 'verifying_clean')` or `reservations.status == 'releasing'` | *"Automatic cleanup is in progress. Please check back shortly."* Button: **Cleaning…** (disabled) + faster polling. | Blue `CLEANING` / `VERIFYING CLEAN` badge + active `cleanup_job_id` & `cleanup_cycle_id` + live progress. |

*`_board_view()` precedence fix:* evaluate in strict order: **(1)** `startup_reconciling` (`503`) → **(2)** `quarantined`/`cleanup_failed` (`board_quarantined`) → **(3)** `cleaning`/`verifying_clean`/`release_requested` (`board_cleaning`) → **(4)** explicit admin `maintenance_mode` or `manual_maintenance` (`board_maintenance`) → **(5)** `effective_enforce and not has_verified_clean`: if `not auto_cleanup_supported` → `board_maintenance`, else → `board_dirty`!

---

## 9. Updated Mocked Adapter Strategy & Inventory Preservation

- **Inventory unchanged (`13` physical boards / `5` families):** `1 × PYNQ-Z2`, `4 × DE10-Standard`, `4 × ECP5-5G Versa`, `1 × Shrike Lite`, `3 × iCE40UP5K-MDP-EVN Rev D` (`MDP-01`/`MDP01SPI`, `MDP-02`/`MDP02RGB`, `MDP-03`/`MDP03DSP`).
- **Baselines unchanged (`7/7`):** All 7 entries in `common/baselines.py` stay `auto_cleanup_supported=False` and `physical_validation_status=pending`.
- **Production default:** `default_cleanup_adapters()` stays the 4 non-executing stub adapters (`ManualMaintenance`, `SpiFlashRange`, `CramIdle`, `McuFsPlusIdle`) returning `NOT_SUPPORTED`, `dirty_flag_cleared=False`, `quarantine_required=True`.
- **Test-only injection seam:** Optional `cleanup_dispatcher` / `baseline_registry` constructor args on `GatewayRemoteClient` and `NexusServer` (default `None` → stub dispatcher + fail-closed registry). Zero env vars, HTTP flags, or query parameters may bypass `auto_cleanup_supported=False` in production.

---

## 10. Updated API, Database & Frontend Change Inventory

### Database Changes (Additive — **Not Applied Yet**)
- **`server/db.py` (`central.db`):**
  - `reservations`: allow `status='releasing'`, add `owner_session_id TEXT` (nullable for migrated legacy rows only — **must stay `NULL` on migration, never backfilled with an invented session ID**) and `pending_cleanup_after_job INTEGER NOT NULL DEFAULT 0`; recreate `idx_one_active_reservation_per_board` on `WHERE status IN ('active', 'releasing')`.
  - `remote_jobs`: add `idempotency_key TEXT` (`UNIQUE` partial/full index once backfilled), `dispatched_at TEXT`, `acknowledged_at TEXT`, `started_at TEXT`, `gateway_boot_id TEXT`, `dispatch_attempt_count INTEGER NOT NULL DEFAULT 0`; add `idx_one_active_cleanup_per_board` on `(board_id) WHERE job_type='cleanup' AND status IN ('queued','dispatched','acknowledged','cleaning','verifying_clean')`.
  - `boards`: add `last_clean_source TEXT` (`'automated_job' | 'manual_verification'`), `last_manual_verification_id TEXT`, `last_clean_boot_id TEXT`, `last_clean_serial TEXT`, `last_clean_usb_path TEXT`, `reconciliation_state TEXT NOT NULL DEFAULT 'done'`.
  - `sessions`: add `session_id TEXT` (unique opaque UUID, backfilled on migration) and `last_seen_at TEXT` (backfilled from `created_at`).
  - `gateways`: add `active_boot_id TEXT`.
  - `platform_settings`: add `enforce_dirty_state_targets` (default `[]`; keep `enforce_dirty_state` default **`False`**), `dispatch_ack_timeout_seconds` (`15`), `mock_cleanup_timeout_seconds` (`30`), `startup_reconcile_timeout_seconds` (`30`).
  - New table `manual_quarantine_resolutions` (Workflow A single-admin audit trail, no `remote_jobs` writes).
  - New table `manual_cleanup_verifications` (Workflow B dual-control evidence trail recording `operator_id`, `operator_performed_at`, `approver_id`, `approved_at`, `status` [`pending_approval | approved`], `cleanup_cycle_id`, `checklist_id`, `checklist_revision`, `evidence_refs_json`, `evidence_sha256`).
- **`gateway/services/board_manager.py` & `job_manager.py` (`gateway.db`):**
  - `board_states`: add `dirty_flag`, `cleanup_state`, `cleanup_cycle_id`, `active_job_id`, `last_clean_job_id`, `last_clean_boot_id`, `last_clean_serial`, `last_clean_usb_path`.
  - `jobs`: add `idempotency_key TEXT` (`UNIQUE`), `job_type TEXT DEFAULT 'program'`, `cleanup_cycle_id TEXT`, `result_acked INTEGER NOT NULL DEFAULT 0`, `gateway_boot_id TEXT`.

### REST API Changes
- `POST /api/v1/boards/{id}/release` → `200` (clean skip / no active res) or `202` (`{board, cleanup_job_id, cleanup_required: true, idempotent: bool}`).
- `POST /api/v1/auth/logout` → revokes **only** caller's session, triggers immediate release-cleanup for active reservations bound to `owner_session_id == caller.session_id` (leaves other sessions' reservations and `owner_session_id IS NULL` legacy rows untouched), returns `{status, releasing_boards, untouched_other_session_boards}`.
- `POST /api/v1/auth/logout-all` → revokes **all** sessions for `user_id` and initiates immediate release-cleanup for all corresponding active reservations (including legacy `owner_session_id IS NULL` rows, verified by `user_id`).
- `POST /api/v1/auth/heartbeat` *(optional)* → refreshes `sessions.last_seen_at` (returns `{ok: true, grace_seconds: 300}`).
- `GET /api/v1/admin/baselines` → read-only `list_baselines()`.
- `GET /api/v1/admin/manual-checklists` → approved versioned manual cleanup checklists (read-only).
- `POST /api/v1/admin/boards/{id}/cleanup` → starts fresh automated cleanup cycle (`202` or `409`).
- `POST /api/v1/admin/boards/{id}/quarantine/resolve` → **Decision 1A** (single admin; `manual_maintenance` or `unknown_dirty` only; never `AVAILABLE`).
- `POST /api/v1/admin/boards/{id}/manual-cleanup-verify` → **Decision 1B** step 1 (operator submits checklist/evidence tied to current `cleanup_cycle_id`, creates `pending_approval` record).
- `POST /api/v1/admin/manual-cleanup-verifications/{verification_id}/approve` → **Decision 1B** step 2 (distinct authorized approver, rejects `approver_id == operator_id` with `403 self_approval_forbidden`, transitions board to `AVAILABLE` only if `cleanup_cycle_id` still matches).

### WebSocket Protocol (`/ws/gateway`)
- **Server → Gateway:** `job_assign` (adds `idempotency_key`, `job_type='program'`), `cleanup_assign` (`job_id`, `idempotency_key`, `board_id`, `job_type='cleanup'`, `cleanup_cycle_id`, `baseline_id`, `cleanup_strategy`, `trigger`, `timeout_seconds`, `ftdi_serial`, `usb_path`), `job_result_ack`.
- **Gateway → Server:** `register` (adds `gateway_boot_id`, `gateway_started_at`, `active_jobs`, `unacked_results`, `recovered_jobs`), `job_ack` (durable SQLite acknowledgement with `duplicate` flag), `job_update` (split valid states), `job_result` (adds `cleanup_cycle_id`, `idempotency_key`, `verification`, `board_identity`).

### Frontend Changes (`web/static/js/{api,app,admin}.js`, CSS/HTML)
- `api.js`: handle `202` on `releaseBoard()`, add `logoutAll()`, `adminListBaselines()`, `adminListChecklists()`, `adminRunCleanup()`, `adminResolveQuarantine()`, `adminSubmitManualCleanup()`, `adminApproveManualCleanup()`, optional `sessionHeartbeat()`.
- `app.js`: update `handleRelease()` copy (remove *"immediately"*), update logout confirmation warning when current-session reservations exist (plus optional **Log Out All Sessions** control), extend job stepper (`queued -> dispatched -> acknowledged -> validating -> programming -> programmed` + `interrupted`), map all 4 Decision-5 reservation error codes to crisp user messages, enable faster polling while any board is `cleaning`.
- `admin.js`: show `cleanup_state`, `dirty_flag`, `last_clean_source`, `cleanup_cycle_id`, `cleanup_error`, `reconciliation_state`, and `gateway_boot_id` mismatch alerts; add **Re-run Cleanup**, **Resolve Quarantine (Workflow A, single admin)**, **Manual Cleanup Verify (Workflow B, operator submit + distinct approver sign-off)** checklist UI, and read-only **Baselines** table.

---

## 11. Failure-Mode & Recovery Matrix

| Scenario | State & Job Outcome | Reservation | Recovery | Reservable? |
|---|---|---|---|---|
| **Normal expiry (dirty)** | `RELEASE_REQUESTED` → `cleanup` job (`reservation_expiry`) | `active -> releasing` (then `expired`) | Verified cleanup → `AVAILABLE` | **NO** |
| **Normal expiry (clean skip)** | Stays `idle`, `dirty_flag=0` (`can_skip_cleanup()==True`) | `active -> expired` | Immediate `AVAILABLE` | Yes |
| **Explicit logout (single session, idle dirty)** | Immediate `RELEASE_REQUESTED` for that session's reservations only (no `300 s` wait; other active sessions and `owner_session_id IS NULL` legacy rows untouched) | `active -> releasing` (caller session only) | Verified cleanup → `AVAILABLE` | **NO** |
| **Global logout (`logout-all`)** | Revokes all user sessions; immediate `RELEASE_REQUESTED` for all corresponding reservations (incl. legacy `owner_session_id IS NULL` rows via verified `user_id`) | All user `active -> releasing` | Verified cleanup → `AVAILABLE` | **NO** |
| **Explicit logout (`programming` active)** | Job finishes safely or queued job cancelled; then `RELEASE_REQUESTED` | `active -> releasing` (`pending_cleanup_after_job=1`) | Sweep queues cleanup after terminal `program` result | **NO** |
| **Unexpected session loss > `300 s` (bound session)** | `RELEASE_REQUESTED` (`session_disconnect`) checked per owning session's `last_seen_at` | `active -> releasing` | Activity on that session inside `300 s` cancels trigger | **NO** |
| **Legacy sessionless reservation (`owner_session_id IS NULL`) — unexpected disconnect** | Conservative zero-attribution policy: disconnect sweep skips row (never attributed to unrelated active session); terminates on `expires_at`, explicit release, `logout-all`, or admin cancel | Stays `active` until `expires_at` / explicit action; never directly `AVAILABLE` | Expiry enters normal `RELEASE_REQUESTED` cleanup lifecycle | **NO** |
| **Duplicate `job_assign`/`cleanup_assign`** | Gateway finds `idempotency_key` in SQLite; replies `job_ack(duplicate=true)`, **zero** re-execution | Unchanged | Re-emits stored status/result | **NO** (if active) |
| **Out-of-order `job_update`** (e.g., `validating` after `programming`) | Rejected by forward-only transition table; audit logged | Unchanged | Continues tracking forward state | **NO** |
| **Dispatch ACK timeout (`15 s`)** | Job → uncertain `interrupted` (`dispatch_ack_timeout`); gateway reconciliation triggered, **no blind redispatch**; `dirty_flag=1`; cleanup/Flash → `QUARANTINED` | `releasing -> released/expired` | Admin investigates / fresh cycle | **NO** |
| **Mocked cleanup timeout (`30 s`)** | Fails closed: `CLEANUP_FAILED -> QUARANTINED` (`maintenance_mode=1`, `dirty_flag=1`); physical adapters define separate per-family timeouts in Phases 3–6 | Closed (quota freed) | Admin investigates / fresh cycle | **NO** |
| **GW disconnect during `CLEANING`/`VERIFYING_CLEAN`** | Job → `interrupted`; board → `QUARANTINED` | `releasing -> released/expired` | Reconnect + Workflow A or fresh cleanup | **NO** |
| **GW restart** | New `gateway_boot_id`; `recovered_jobs` marked `interrupted` locally & reported on `register`; prior clean evidence invalidated server-side | Handled safely | Fresh scan + cleanup / Workflow A+B | **NO** |
| **Central server restart only (live GW survives)** | Same `gateway_boot_id` on reconnect, 0 `recovered_jobs`, identity match, matching local clean mirror, 0 post-clean jobs | Restored | Clean evidence **preserved** | Yes (if clean) |
| **Central server restart (continuity unproven)** | `503 startup_reconciling` until done; in-flight jobs `interrupted`; board → `UNKNOWN_DIRTY` (or `QUARANTINED` if cleanup/Flash interrupted) | Preserved non-available | Verified cleanup before `AVAILABLE` | **NO** |
| **Cleanup error / protected SHA mismatch** | Kill subprocess group; `CLEANUP_FAILED -> QUARANTINED` (`maintenance_mode=1`) | Closed (quota freed) | Logs retained; `MDP-01` stops for archival restore `f2fd2fa7...050b` | **NO** |
| **Identity mismatch / missing selector / ambiguous USB** | `CleanupDispatcher` returns `QUARANTINED` | Closed | Fix USB/serial ambiguity + fresh cycle | **NO** |
| **Stale `cleanup_cycle_id` / non-bool `verified`** | Rejected (`cleanup_job_cycle_mismatch` / `cleanup_unverified`); board stays dirty/quarantined | Unchanged | Fresh cleanup cycle | **NO** |
| **Admin resolves quarantine (Workflow A, single admin)** | `QUARANTINED -> MANUAL_MAINTENANCE | UNKNOWN_DIRTY` (`dirty_flag=1`, `manual_attestation_ref`) | Unchanged | Still requires automated cleanup or dual-control Workflow B | **NO** |
| **Manual cleanup self-approval attempt (Workflow B)** | Rejected `403 self_approval_forbidden` (`approver_id == operator_id`) | Unchanged | Distinct authorized approver required | **NO** |

---

## 12. File-by-File Implementation Plan

1. **`common/baselines.py`** *(unchanged defaults!)* — Optionally add read-only approved manual checklist catalog (`common/manual_checklists.py`) keeping all 7 baseline profiles `auto_cleanup_supported=False` and `pending`.
2. **`server/db.py`** — Additive schema migrations (`reservations.owner_session_id` left `NULL` on legacy rows with no invented session ID, `reservations.pending_cleanup_after_job`, updated unique index, `remote_jobs.{idempotency_key,dispatched_at,acknowledged_at,started_at,gateway_boot_id,dispatch_attempt_count}` + active-cleanup index, `boards.{last_clean_source,last_manual_verification_id,last_clean_boot_id,last_clean_serial,last_clean_usb_path,reconciliation_state}`, `sessions.{session_id,last_seen_at}`, `gateways.active_boot_id`, `platform_settings.enforce_dirty_state_targets`, `manual_quarantine_resolutions`, `manual_cleanup_verifications`). Implement split `PROGRAM_JOB_TRANSITIONS` / `CLEANUP_JOB_TRANSITIONS` (fixes `"dispatched"` bug), `mark_board_dirty()` inside `create_remote_job()`, idempotent `release_board()`, `handle_explicit_logout_releases()`, `expire_reservations()`, `expire_disconnected_reservations()`, `admin_cancel_reservation()`, `recover_on_server_startup()`, `reconcile_gateway_register()`, `resolve_quarantine()` (Workflow A), `verify_manual_cleanup()` (Workflow B), and exact Decision-5 error-code precedence in `_board_view()`/`reserve_board()`.
3. **`server/app.py` & `server/main.py`** — Run `recover_on_server_startup()` before serving reservations (`503 startup_reconciling` gate); add `dispatch_cleanup_if_connected()`, `job_ack` handler, safe reconnect reconciliation (replacing blind `dispatch_queued_for_gateway()`), `dispatch_ack_timeout` sweep, disconnect-grace sweep, updated `/release` (`202`) & `/logout` routes, new `/admin/boards/{id}/cleanup`, `/admin/boards/{id}/quarantine/resolve`, `/admin/boards/{id}/manual-cleanup-verify`, `/admin/baselines`, `/admin/manual-checklists`, and optional `/auth/heartbeat`.
4. **`gateway/agent.py`, `gateway/services/{board_manager,job_manager,remote_client}.py`** — Ephemeral `gateway_boot_id`, additive `gateway.db` mirror/idempotency columns, durable `job_ack` deduplication, `unacked_results` & `recovered_jobs` reporting on `register`, `cleanup_assign` on existing per-board FIFO executor lane with injected `CleanupDispatcher` (defaulting to stub adapters).
5. **`web/static/js/{api,app,admin}.js`, CSS/HTML** — Decision-5 error handling, `202` release + logout modal wording, extended job progress stepper (`acknowledged`, `interrupted`), cleaning polling, Admin Portal Workflow A/B UI & baselines view.
6. **`tests/test_m24_phase2_cleanup_lifecycle.py`** — Full mocked test suite covering Section 13 (zero hardware calls).

---

## 13. Testing Strategy

1. Successful mocked cleanup (`AVAILABLE -> RESERVED -> PROGRAMMING -> IN_USE -> RELEASE_REQUESTED -> CLEANING -> VERIFYING_CLEAN -> AVAILABLE`).
2. **Failed cleanup, mocked cleanup timeout (`30 s`), protected SHA mismatch** → `CLEANUP_FAILED -> QUARANTINED` (reservation closed, board non-reservable; physical adapters keep separate per-family timeout requirements).
3. **Duplicate Release & concurrent Logout idempotency** (`idx_one_active_cleanup_per_board`, single `cleanup_job_id`, zero errors on already-revoked session).
4. **Multi-session explicit Logout & Global Logout:** single-session logout releases **only** reservations bound to `owner_session_id` immediately (zero `300 s` wait) while leaving another active session's reservations and any `owner_session_id IS NULL` legacy reservation untouched; `logout-all` revokes all user sessions and releases all reservations (incl. legacy `NULL` rows verified by `user_id`); queued `program` cancelled; active `programming` finishes before cleanup begins (never concurrent).
5. **Unexpected session disconnect grace (`300 s`) & legacy sessionless migration/expiry:** measured per owning session's `last_seen_at` (unrelated live session does not mask dead session); activity inside `300 s` keeps reservation; > `300 s` triggers `RELEASE_REQUESTED`. **Legacy migration regression:** pre-migration reservations keep `owner_session_id IS NULL` (never assigned a fabricated session ID); disconnect sweep skips them without attributing them to an unrelated active session; `logout` leaves them untouched while `logout-all` releases them via `user_id`; reaching `expires_at` still triggers the normal `RELEASE_REQUESTED` cleanup lifecycle and never returns the board directly to `AVAILABLE`.
6. **Concurrent reservations during `releasing`/`cleaning`/`verifying_clean`** rejected (`409 board_cleaning`).
7. **Job-dispatch correctness & compatibility:** regression test walking `queued -> dispatched -> acknowledged -> validating -> programming -> programmed` (and cleanup `queued -> dispatched -> acknowledged -> cleaning -> verifying_clean -> cleaned`); out-of-order regression rejected; duplicate `job_assign`/`cleanup_assign` with same `idempotency_key` deduplicated without re-running; `15 s` missed `job_ack` transitions to `interrupted` + gateway reconciliation (no blind redispatch); idempotent replay of `unacked_results` on reconnect; existing `tests/test_m7_host_server.py`, `test_m9_e2e_remote_access.py`, and `test_new_arch_step_c_api.py` pass unchanged.
8. **Startup & gateway continuity reconciliation:** `503 startup_reconciling` before completion; **central-server-only restart** with surviving gateway (`same gateway_boot_id` + 0 recovered jobs + identity match + local mirror match + 0 post-clean jobs) preserves clean evidence; **gateway restart** (new `gateway_boot_id`) or unproven continuity invalidates clean evidence to `UNKNOWN_DIRTY`; in-flight cleanup/Flash marked `interrupted` + `QUARANTINED`.
9. **Decision 1A & 1B dual control:** Workflow A (single admin) never clears `dirty_flag`, never makes board `AVAILABLE`, never inserts `remote_jobs`; Workflow B rejects missing checklist/wrong revision/wrong `cleanup_cycle_id`/identity mismatch/direct-from-`quarantined`/self-approval (`approver_id == operator_id` → `403 self_approval_forbidden`), records both distinct `operator_id` and `approver_id` in `manual_cleanup_verifications`, and transitions to `AVAILABLE` only upon distinct approver sign-off without touching `remote_jobs`.
10. **Decision 4 & 5:** Global `enforce_dirty_state=False` preserves legacy behavior; scoped `enforce_dirty_state_targets` enforces only targeted board/family; verify exact `409` codes `board_quarantined`, `board_maintenance`, `board_dirty`, `board_cleaning` and sanitized viewer responses.
11. Stale `cleanup_cycle_id`, non-literal-Boolean `verified`, missing/conflicting/ambiguous USB identity all rejected.
12. Default production stub dispatcher & 7/7 disabled baselines fail closed to `QUARANTINED` with zero hardware execution.
13. Full regression suite (`M16`, `M17`, `M18`, `M19`, `M23`, `M24 Phase 1`, `discover -s tests`) + temp-copy `central.db` migration dry-run + JS syntax check + `git diff --check`.

---

## 14. Revised Implementation Milestones & Approval Gates

| Milestone | Scope | Exit Gate |
|---|---|---|
| **P2.1** | `server/db.py` additive migrations (temp-copy dry-run), split `PROGRAM_JOB_TRANSITIONS` / `CLEANUP_JOB_TRANSITIONS` (fixes `"dispatched"` bug), `idempotency_key`, `mark_board_dirty()` inside `create_remote_job()`, Decision-5 precedence, scoped `enforce_dirty_state_targets`. | Temp-copy `central.db` migration passes + `P2.1` unit tests pass. |
| **P2.2** | `release_board()`, `handle_explicit_logout_releases()` (Decision 3), `expire_reservations()`, `300 s` disconnect-grace sweep, Workflow A (`resolve_quarantine`) & Workflow B (`verify_manual_cleanup` + checklist catalog, Decision 1). | Release/logout/expiry/grace/Workflow-A/B tests pass. |
| **P2.3** | Strict startup reconciliation (`gateway_boot_id`, `503 startup_reconciling` gate, Decision 2), `mark_gateway_offline()`/`expire_stale_gateways()` quarantine hooks, `job_ack` + safe reconnect reconciliation in `server/app.py` & `server/main.py`. | Dispatch correctness, ACK timeout, reconnect, and restart reconciliation tests pass. |
| **P2.4** | Gateway `gateway_boot_id`, local `board_states` mirror, SQLite `idempotency_key` dedup, `unacked_results`/`recovered_jobs`, `cleanup_assign` on per-board FIFO executor lane with injected `CleanupDispatcher`. | Gateway mocked end-to-end tests pass (zero hardware calls). |
| **P2.5** | Frontend (`api.js`, `app.js`, `admin.js`, CSS/HTML): Decision-5 UX, `202` release + logout modal, extended job stepper (`acknowledged`/`interrupted`), Admin Portal Workflow A/B & baselines table. | JS syntax check + UI checks; verify zero hardware identity leaks to standard users. |
| **P2.6** | Full Phase 2 review + regression suite (`M16`–`M24`, `discover -s tests`) + `git diff --check`. | Separate approval required before commit/push, Phase 3 hardware work, or enabling `enforce_dirty_state`. |
| **Prod Gate** | Progressive per-board/family `enforce_dirty_state_targets` (Phases 3–6), then global `enforce_dirty_state=True`. | Every reservable board physically validated or covered by approved manual checklist. |

---

## 15. Finalized Implementation Parameters (All Open Items Resolved)

| Parameter / Rule | Finalized Value |
|---|---|
| **Workflow A (quarantine resolution)** | Single authorized administrator; output strictly `MANUAL_MAINTENANCE` or `UNKNOWN_DIRTY` (never `AVAILABLE`). |
| **Workflow B (manual cleanup verification)** | Mandatory **dual control** for all manual transitions back to `AVAILABLE` (`approver_id != operator_id`, both recorded in `manual_cleanup_verifications`). |
| **Dispatch ACK timeout** | **`15 s`** (missed ACK → uncertain `interrupted` + reconciliation, never blind redispatch). |
| **Mocked cleanup execution timeout** | **`30 s`** (fails closed to `QUARANTINED`; physical adapters must define individual per-family timeouts before enablement). |
| **Startup reconciliation wait** | **`30 s`** (unproven boards flip to `UNKNOWN_DIRTY` at timeout). |
| **Unexpected session disconnect grace** | **`300 s`** (per owning session `last_seen_at`; explicit logout bypasses grace immediately). |
| **Multi-session logout** | New reservations bound via opaque `owner_session_id`; legacy rows stay `NULL` (never invented). `/logout` releases only that session's reservations (skips `NULL`/other sessions); `/logout-all` revokes all sessions and releases all user reservations (incl. legacy `NULL` via `user_id`). |
| **Legacy sessionless disconnect** | Conservative zero-attribution policy: skipped by per-session `300 s` disconnect sweep (never tied to unrelated active sessions); bounded by `expires_at` into normal `RELEASE_REQUESTED` cleanup (never directly `AVAILABLE`). |
| **Global `enforce_dirty_state`** | **`False`** throughout Phase 2 and hardware validation (progressive enablement via `enforce_dirty_state_targets`). |

*(No open design decisions remain. Ready for explicit `P2.1` implementation approval whenever requested.)*
