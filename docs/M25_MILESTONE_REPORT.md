# FPGA Nexus M25 Milestone Report (Software Complete — Physical Validation Pending)

> [!IMPORTANT]
> **Status:** M25 software implementation and Terasic DE10-Standard offline software integration are **complete and verified** (`310/310` tests passing across `42` modules).
> **Physical hardware validation across all five board families remains PENDING.**
> All commits listed below are **local checkpoints** on `feature/m18-lattice-ice40up5k-mdp` ahead of `origin/main` (`f48106c6ac31d7b6d8972c31c1b2a95e7b721cf5`). **Nothing has been pushed to GitHub.**

## 1. Executive Summary & Local Commit Checkpoints

Worktree: `gh_m18_wt` (`feature/m18-lattice-ice40up5k-mdp`), branched cleanly from `f48106c6ac31d7b6d8972c31c1b2a95e7b721cf5`. The historical repository `/home/sahiln/fpga-nexus` remains untouched (`37e62316eecd6f14f62c0c4790e4b21f48ba6a47`, `156` porcelain entries).

| Phase | Milestone | Local Commit | Scope |
|---|---|---|---|
| B | M25.1 Recovery Hardening | `751e84ba71bba59bb4eec6efc8c0c68de627d5ad` | Findings A–E & G + OpenSSL 3.5.5 TLS fixture (`6 files, +156/-51`) |
| C | M25.2 Manual Governance Backend | `b678b7e182cbe520314edc4420401add9cfaa80b` | Workflow A/B tables, board fields, 7 rev-1 checklists (`3 files, +1159/-1`) |
| D | M25.3 Admin Recovery APIs | `2a25998205954d97d4c24a2899a8bfc432630939` | 8 RBAC-gated admin endpoints (`2 files, +325`) |
| E | M25.4 Frontend Integration | `5e516e9767f982558eaaf4e567a3cffe821d6192` | Recovery status, Workflow A/B UI, baselines & checklists (`4 files, +345/-3`) |
| F | Terasic DE10-Standard Software | `d0839fed06d301cc3cf590dbe7b27ae6079c426d` | Profile, `.sof`/`.rbf` validator, USB-Blaster II detector, `quartus_pgm` adapter (`5 files, +693/-7`) |
| G | Docs & Validation Runbook | *(this commit)* | `M25_MILESTONE_REPORT.md`, `DE10_STANDARD_INTEGRATION.md`, `M25_HARDWARE_VALIDATION_RUNBOOK.md`, `README.md` |

## 2. Recovery Findings Resolution Matrix (M25.1)

| Finding | Summary | Resolution | Files |
|---|---|---|---|
| **A** | Valid unacked `CLEANED` replay risked false recovery block | `reconcile_gateway_jobs()` emits `replayed_clean_job_ids`; Check #5 accepts `clean_confirmed_by_server=False` **only** when the matching `last_cleanup_job_id` was replayed and ACKed in the same handshake (without skipping Checks #1–#4). | `server/db.py`, `tests/test_m24_p23b_continuity_mirror.py`, `tests/test_m24_p23b_safety_hardening.py` |
| **B** | Local `quarantined` / `cleanup_failed` could be downgraded during restart/registry invalidation | Both `invalidate_continuity_for_boot()` and `refresh_hardware()` `invalidate_mirror` now preserve `quarantined` and `cleanup_failed` via `CASE WHEN cleanup_state IN ('quarantined', 'cleanup_failed') THEN cleanup_state ELSE 'unknown_dirty' END`. | `gateway/services/board_manager.py` |
| **C** | Timestamp validation lacked timezone-awareness and clock-skew bound | Added `MAX_CONTINUITY_CLOCK_SKEW_SECONDS = 300` and `_parse_aware_utc()` requiring timezone-aware ISO-8601 on `last_cleaned_at` (mirror + central) and `gateway_started_at`. | `server/db.py`, `server/app.py` |
| **D** | Check #2 permitted `None` for observed mirror serial / USB path | Tightened Check #2 to require exact `m_obs_ser_l == c_ser_l` (or `m_obs_path_l == c_path_l` when no serial is pinned) with no `None` wildcard. | `server/db.py` |
| **E** | Post-clean failed cleanup jobs did not block continuity preservation | Check #4 adds `post_clean_fail` query rejecting continuity whenever any later/newer cleanup row (`rowid > clean.rowid OR created_at >= last_cleaned_at`) has `status != 'cleaned'`. | `server/db.py` |
| **F** | Omitted `gateway_id` on Bearer-authenticated single-gateway socket | **Documented (no code change required):** omitted `gateway_id` is accepted on the Bearer-authenticated single-gateway WebSocket; any supplied foreign `gateway_id` is rejected. | *(design verified)* |
| **G** | Malformed `board_continuity` keys/entries were skipped or coerced per entry | `server/app.py` now rejects the entire `register` frame with `invalid_board_continuity` (`ok=False`) and audits `register_rejected` (`invalid_board_continuity_key` / `invalid_board_continuity_entry`). | `server/app.py` |
| **TLS Fixture** | OpenSSL 3.5.5 failed synthetic test leaf cert (`Missing Authority Key Identifier`) | Added `SubjectKeyIdentifier` + `AuthorityKeyIdentifier` extensions in test helpers `_make_ca()` and `_make_leaf()`. **Zero production TLS validation weakened.** | `tests/test_step_e3a_tls_validation.py` |

## 3. Database Schema & Additive Migrations (M25.2)

Applied additively and idempotently in `server/db.py` (tested against isolated temporary databases; **live `central.db` and `gateway.db` were never touched**):

- **`boards` additive columns:**
  - `last_clean_source TEXT` (exposed to viewers via `sanitize_board_for_viewer()`; distinguishes automated cleanup vs `manual_verification`; cleared on dirty/quarantine/`recovery_blocked`).
  - `last_manual_verification_id TEXT` (internal reference; stripped from viewer payloads by `sanitize_board_for_viewer()`).
- **New table `manual_quarantine_resolutions` (Workflow A):**
  - Columns: `resolution_id` (PK), `board_id` (FK `boards`), `admin_user_id` (FK `users`), `previous_cleanup_state`, `target_cleanup_state` (`CHECK IN ('manual_maintenance', 'unknown_dirty')`), `manual_attestation_ref`, `investigation_notes`, `cleanup_cycle_id`, `created_at`.
  - Guarantees Workflow A **never** transitions a board directly to `AVAILABLE`.
- **New table `manual_cleanup_verifications` (Workflow B dual control):**
  - Columns: `verification_id` (PK), `board_id` (FK `boards`), `cleanup_cycle_id`, `checklist_id`, `checklist_revision` (`CHECK >= 1`), `operator_id` (FK `users`), `operator_performed_at`, `board_identity_ref`, `evidence_refs_json`, `evidence_sha256`, `notes`, `status` (`CHECK IN ('pending_approval', 'approved', 'rejected')`), `approver_id` (FK `users`), `approved_at`, `rejection_reason`, `created_at`.
  - Database-level invariant: `CHECK (approver_id IS NULL OR approver_id != operator_id)`.
  - Service-level enforcement in `approve_manual_cleanup_verification()`: rejects self-approval with `403 self_approval_forbidden` + audit log, and rejects stale/mismatched `cleanup_cycle_id` or board identity.
- **Versioned checklists (`common/manual_checklists.py`, all rev `1`):**
  - `pynq_z2_manual_cleanup`, `ecp5_versa_manual_cleanup`, `mdp_u3_manual_cleanup`, `mdp_u1_manual_cleanup`, `mdp_spi_flash_manual_cleanup`, `shrike_lite_manual_cleanup`, `de10_standard_manual_cleanup` (all require identity attestation and evidence SHA-256).
- **Note on `trigger_admin_cleanup()`:** respects `auto_cleanup_supported=False` and quarantine protection, and writes `reservation_id=f"admin:{new_cycle_id}"` to satisfy the existing `remote_jobs.reservation_id NOT NULL` constraint without altering legacy schema constraints.

## 4. Admin Recovery & Governance REST APIs (M25.3)

All 8 endpoints enforce admin RBAC; all 4 mutating `POST` endpoints call `check_reconciliation_gate()` (`503 startup_reconciling` during server recovery):

| Method & Path | Status | Purpose |
|---|---|---|
| `GET /api/v1/admin/baselines` | `200` | List the 7 golden baselines and validation states |
| `GET /api/v1/admin/manual-checklists` | `200` | List versioned manual checklists (optional `board_family` filter) |
| `GET /api/v1/admin/quarantine-resolutions` | `200` | Audit list of Workflow A resolutions (optional `board_id`, `limit`) |
| `GET /api/v1/admin/manual-cleanup-verifications` | `200` | List Workflow B records (optional `board_id`, `status`, `limit`) |
| `POST /api/v1/admin/boards/{id}/cleanup` | `202` | Trigger admin cleanup (refuses disabled baselines/quarantined boards) |
| `POST /api/v1/admin/boards/{id}/quarantine/resolve` | `200` | Workflow A resolution to `manual_maintenance` or `unknown_dirty` |
| `POST /api/v1/admin/boards/{id}/manual-cleanup-verify` | `201` | Workflow B operator submission (`pending_approval`) |
| `POST /api/v1/manual-cleanup-verifications/{id}/approve` | `200` | Workflow B independent approver decision (`approve` / `reject`; `403` on self-approval) |

## 5. Frontend Integration (M25.4)

- `web/static/js/api.js`: Added `adminListBaselines`, `adminListManualChecklists`, `adminListQuarantineResolutions`, `adminListManualVerifications`, `adminTriggerCleanup`, `adminResolveQuarantine`, `adminSubmitManualCleanup`, and `adminApproveManualCleanup`.
- `web/index.html`: Added Workflow B dual-control queue, Golden Baselines table, and Versioned Manual Checklists table inside Admin Hardware.
- `web/static/js/admin.js`: Added Recovery/Clean Source specs, Re-run Cleanup / Resolve Quarantine / Submit Manual Verify controls, and Approve/Reject buttons disabled for self-approval.
- `web/static/js/app.js`: Added `RECONCILING` and `recovery_blocked` display and reservation button guard states.
- **UI polish note:** `admin.js` currently uses `window.prompt()` dialogs for Workflow A/B submission inputs; dedicated styled modals are optional future UX polish.

## 6. Terasic DE10-Standard Software Integration (Phase F)

Software integration is documented in full in [DE10_STANDARD_INTEGRATION.md](DE10_STANDARD_INTEGRATION.md):

- **Verified offline facts:** `5CSXFC6D6F31C6`, USB-Blaster II `J13` (`09fb:6810` uninit / `09fb:6010` init), JTAG chain `@1 SOCVHPS` (`0x4BA00477`) and `@2 5CSXFC6D6` (`0x02D020DD`), `SW10 MSEL[4:0]` (`10010` AS EPCS128 / `01010` FPPx32), `.sof` magic `SOF\x00`, `quartus_pgm -c <unique_cable> -o "p;<file.sof>@2"`.
- **Implemented:** Profile metadata (`enabled=False`), `validate_intel_cyclonev_sof()` / `_rbf()` / `_bitstream()` (rejects `.pof`/`.jic`/`.ekp`/`.jam`/`.jbc`), `detect_usb_blaster2()` + `validate_quartus_cable()` (rejects ambiguous `"DE-SoC"` / shell metacharacters; passive-only safe; active probing disabled as `not_ready`), `build_quartus_pgm_command()` (`shell=False`, `@2` only) + `IntelQuartusPgmAdapter`, and `de10_standard_manual_cleanup` rev `1`.
- **Status:** **Software complete; physical hardware validation PENDING.**

## 7. Five-Family Board Capability Matrix (13 Physical Boards)

| Family (Physical Qty) | `board_id` | Enabled | Transport / Programmer | IDCODE / Extensions | Baseline(s) (`auto_cleanup_supported` / `status`) | Checklist (rev 1) |
|---|---|---|---|---|---|---|
| **PYNQ-Z2** (×1) | `pynq_z2` | `True` | `usb_jtag` / `openFPGALoader` | `0x03727093` / `.bit` | `pynq_z2_idle` (`False` / `pending`) | `pynq_z2_manual_cleanup` |
| **Lattice ECP5-5G Versa** (×4) | `lattice_ecp5_versa_01` | `True` | `usb_jtag` / `openFPGALoader` | `0x81112043` / `.bit` | `lattice_ecp5_versa_idle` (`False` / `pending`) | `ecp5_versa_manual_cleanup` |
| **Lattice iCE40UP5K-MDP** (×3) | `lattice_ice40up5k_mdp` | `True` *(MDP-01 passive)* | `usb_spi` / `iceprog` | N/A / `.bin` | `mdp_u3_rgb_led_idle`, `mdp_u1_display_idle`, `mdp_spi_flash_u37_erase_s0_s1` (all `False` / `pending`) | `mdp_u3_manual_cleanup`, `mdp_u1_manual_cleanup`, `mdp_spi_flash_manual_cleanup` |
| **Terasic DE10-Standard** (×4) | `intel_de10_standard` | **`False`** | `usb_blaster2` / `quartus_pgm` | `0x02D020DD` / `.sof`, `.rbf` | `intel_de10_standard_manual` (`False` / `pending`) | `de10_standard_manual_cleanup` |
| **Vicharak Shrike-lite** (×1) | `vicharak_shrike_lite_01` | `True` | `usb_cdc` / `mpremote` | N/A / `.bin` | `vicharak_shrike_lite_manual` (`False` / `pending`) | `shrike_lite_manual_cleanup` |

*Note: Historical `pynq_z2_slot2` / `pynq_z2_slot3` database records do not represent additional physical PYNQ-Z2 boards. Total physical lab inventory is **13 boards across 5 families**.*

## 8. Final Verification Results (Phase H)

Executed offline with zero hardware access and isolated temporary SQLite databases:

- **Full test suite (`unittest discover -s tests`):** **`Ran 310 tests in 82.917s — OK` (`DISCOVER_RC=0`, `42` test modules, `0` failures, `0` errors)** — up from `296/297` at P2.3b (`f48106c`).
- **Focused phase runs:** Phase B `74/74 OK`, Phase C `39/39 OK`, Phase D `22/22 OK`, Phase E `14/14 OK` + `NODE_CHECK_OK`, Phase F `76/76 OK`.
- **Static checks:** `compileall -q common gateway server tests` → `COMPILEALL_OK`; `node --check web/static/js/{api,app,admin}.js` → `NODE_CHECK_OK`; `git diff --check` → `DIFF_CHECK_OK`.
- **Global safety invariants (`ALL_INVARIANTS_OK`):**
  - `len(DEFAULT_BASELINE_REGISTRY) == 7`, all `auto_cleanup_supported=False` & `physical_validation_status=pending`.
  - `enforce_dirty_state=False`, `enforce_dirty_state_targets=[]`, `startup_reconcile_timeout_seconds=30`.
  - `SUPPORTED_BOARDS['intel_de10_standard'].enabled is False`.
  - `'dirty_state_persist_failed' not in NON_FAULT_ERROR_CODES`.
- **Benign test log noise:** Expected `BrokenPipeError` socket teardown traces and Python 3.14 `ResourceWarning` / `DeprecationWarning` (`ssl.TLSVersion.TLSv1_1`) in mock TLS tests.

## 9. Outstanding Issues, Technical Risks & Next Steps

1. **Physical validation pending (all 5 families):** Follow [M25_HARDWARE_VALIDATION_RUNBOOK.md](M25_HARDWARE_VALIDATION_RUNBOOK.md) one isolated board at a time before enabling any baseline or `enforce_dirty_state`.
2. **Non-MDP `physical_slots` generalization:** Active `physical_slots` in `central.db` remains MDP-only; generalize slot pinning for the 4 DE10-Standard, 4 ECP5-5G Versa, and 1 PYNQ-Z2 before multi-board production rollout.
3. **Live DB migration:** Active `/home/sahiln/fpga-nexus/data/gateway.db` runs in WAL mode (~4.1 MB `-wal`). Stop services cleanly and back up via SQLite `.backup()` (`0600`) with dry-run migration before deploying past `f48106c`.
4. **DE10 host prerequisites:** Verify `quartus_pgm`/`jtagconfig` installation, udev rules (`09fb:6810`/`6010`), `SW10` states, and USB-Blaster II serial availability on all 4 physical boards.
5. **Shrike-lite firmware audit:** Audit `shrike.reset()`, `main.py`, and LittleFS artifacts before drafting an idle bitstream.
6. **Admin UI modal polish:** Replace `window.prompt()` inputs in `admin.js` with styled modals as an optional UX improvement.
7. **Git publication gate:** All M25 commits remain local pending explicit user approval to push to `origin/main`.
