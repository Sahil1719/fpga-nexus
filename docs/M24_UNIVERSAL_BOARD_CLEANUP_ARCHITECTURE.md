# M24 — Universal Automatic Board Cleanup Policy & Architecture

**Status:** **FINALIZED POLICY & DESIGN — NOT IMPLEMENTED**

**Date:** 2026-12-31 (IST)

**Companion Documents:** [M23_MDP01_SPI_FLASH_HARDWARE_REPORT.md](M23_MDP01_SPI_FLASH_HARDWARE_REPORT.md) *(intact)* · [M23_ICE40_SPI_FLASH_ADAPTER_DESIGN.md](M23_ICE40_SPI_FLASH_ADAPTER_DESIGN.md)

**Scope:** All `13` physical FPGA Nexus boards across `5` hardware families.

> [!IMPORTANT]
> **Evidence tags:** **`VERIFIED`** (confirmed in repo source, live read-only DB/config, `iceprog.c`/`--help`, or completed hardware test) · **`INFERRED`** (supported by vendor/schematic/constraint docs; physical validation required before enabling) · **`UNKNOWN`** (unverified on installed binary or physical unit; blocks auto-cleanup activation).

---

## 1. Final Cleanup Policy

1. **Zero design leakage:** Every user must receive a clean, verified board. No board may transition to `AVAILABLE` after a potentially state-changing reservation until its board-specific cleanup completes **and** `VERIFYING_CLEAN` passes.
2. **Board-specific strategies only:** No universal erase command. Each family/configuration uses its own explicitly approved baseline, erase footprint, and verification method.
3. **Fail-closed default:** New, unverified, restarted, or unreachable boards default to dirty/unknown or quarantined — never optimistically `AVAILABLE`.
4. **No false capability advertising:** Boards whose cleanup has not passed physical validation (including **Shrike Lite** and **DE10-Standard**) must advertise `auto_cleanup_supported=false`.
5. **Protected storage untouched:** Cleanup must never erase/modify FTDI identity EEPROMs (`U6` on MDP, etc.), external boot Flash on `ECP5`/`PYNQ`, HPS Linux/SD/EPCS on `DE10-Standard`, RP2040 UF2 firmware/`boot.py`/`main.py`, `SLG47910V` OTP NVM, or `MDP-01` `U37` sectors `2–15`.
6. **Exclusive identity & lock:** Every cleanup re-resolves physical board identity immediately before execution, holds the per-board lock across release/cleanup/verify, and operates strictly on its single target board.
7. **Three-way artifact separation:** Keep **(a)** immutable original forensic backups, **(b)** per-job pre-write rollback snapshots, and **(c)** approved release-cleanup baselines strictly separated. Never promote a pre-write snapshot or corrupted forensic backup to a release baseline.

---

## 2. Current Hardware Inventory & Updated Capability Matrix (`13` Physical Boards)

Verified against `common/boards.py`, `common/mdp_configs.py`, `data/slots.json`, live read-only `central.db`, and project constraint files (`2026-12-31`):

| Board / Profile | Qty | Identity Method | Approved Cleanup Strategy | Auto-Cleanup Enabled? | Protected Regions | Verification Method | Timeout |
|---|---:|---|---|---|---|---|---:|
| **`pynq_z2`** | `1` *(+2 offline legacy DB rows)* | `0403:6010` (`Xilinx`/`TUL`, `1234-tul`; pin `usb_path` if `>1`) | **CRAM:** Load validated `pynq_z2_idle.bit` via `openFPGALoader -b pynq_z2` (PL only; **no** PS/Linux reset or power cycle). | **No — Pending Phase 5** (`INFERRED`) | PS/ARM, Linux, microSD, QSPI Flash, FTDI EEPROM | `rc=0` + post-clean `--detect` (`0x03727093`) + physical Phase 5 validation | `60 s` |
| **`intel_de10_standard`** | `4` *(not in `central.db`)* | Placeholder (`09fb:6810`, `enabled=False`, `common/boards.py:140`) | **Manual maintenance / unavailable** until programming, reset & cleanup architecture is implemented and physically tested. | **No — Manual Only** (`VERIFIED` unintegrated; `UNKNOWN` HW) | HPS Linux, SD card, EPCS/EPCQ Flash, MAC EEPROM | Manual admin attestation | N/A |
| **`lattice_ecp5_versa_01`** | `4` *(`central.db` rows: `_01`, `_slot2`–`_slot4`)* | `0403:6010` (`FTDI`/`Lattice_ECP5_5G_VERSA_Board`, unique serial) | **CRAM:** Load validated `ecp5_versa_idle.bit` via `openFPGALoader -c ft2232 --misc-device 0x00191043,8,ispclock --index-chain 0` (**avoid `REFRESH`/`-r`** — can reload SPI Flash!). | **No — Pending Phase 5** (`INFERRED`) | External SPI Flash, FTDI EEPROM, `ispClock 5406D` | `rc=0` + post-clean `--detect` (`0x81112043`) + physical Phase 5 validation | `60 s` |
| **`vicharak_shrike_lite_01`** | `1` | `2e8a:0005` (`/dev/ttyACMx` resolved from USB topology/serial) | **Separate hardware audit required (Phase 6):** inspect `shrike.reset()`, `main.py`, LittleFS, and `:nexus_active.bin` before approving deletion + reset cleanup. | **No — Pending Phase 6 Audit** (`UNKNOWN` local FW) | RP2040 UF2 firmware, `boot.py`, `main.py`, `shrike` module, `SLG47910V` **OTP NVM** | TBD after Phase 6 read-only audit | `45 s` *(est.)* |
| **`mdp-01` (`mdp_spi_flash`)** | `1` | `0403:6010`, unique serial **`MDP01SPI`** (`enabled=False`) | **SPI Flash Strategy A:** Erase **only** sectors `0–1` (`0x000000–0x01FFFF`) to `0xFF` (`iceprog -i 64 -e 131072`, pending Phase 3 live verification). No bulk erase. | **No — Pending Phase 3** (`VERIFIED` Flash HW; `UNKNOWN` `-e 131072` live run) | Sectors `2–15` (`0x020000–0x0FFFFF`, SHA-256 `5055d2b9...db4`), `U6` EEPROM | JEDEC `0x20 0x20 0x14` + full `-R 1M`: `0x000000–0x01FFFF` == `0xFF` + protected SHA-256 match | `120 s` |
| **`mdp-02` (`mdp_u3_rgb_led`)** | `1` | `0403:6010`, unique serial **`MDP02RGB`** (`enabled=True`) | **CRAM:** Load electrically validated `u3_idle.bin` via `iceprog -S` (`Ice40IceprogAdapter`, `U37` isolated by open `J28`). | **No — Pending Phase 4** (`VERIFIED` `-S` path; `INFERRED` idle `.bin`) | `U37` Flash (`J28` open), `U6` EEPROM (`MDP02RGB`) | `iceprog -S` `rc=0` + serial present + physical Phase 4 validation (`J26 7–8` caveat) | `45 s` |
| **`mdp-03` (`mdp_u1_display`)** | `1` | `0403:6010`, unique serial **`MDP03DSP`** (`enabled=True`) | **CRAM:** Load electrically validated `u1_idle.bin` via `iceprog -S` (`LH154Q01` LCD safe idle, `U37` isolated by open `J28`). | **No — Pending Phase 4** (`VERIFIED` `-S` path; `INFERRED` idle `.bin`) | `U37` Flash (`J28` open), `U6` EEPROM (`MDP03DSP`) | `iceprog -S` `rc=0` + serial present + physical Phase 4 LCD blank check (`J26 7–8` caveat) | `45 s` |

*(Legacy DB rows — `VERIFIED`: `central.db` also contains offline legacy entries `pynq_z2_slot2`, `pynq_z2_slot3`, `lattice_ice40up5k_mdp`, `_slot2`, and `_slot3` separate from the `13` physical targets.)*

---

## 3. Exact `MDP-01` SPI Flash Release-Cleanup Strategy

### Adopted Strategy: Strategy A (Erase Sectors `0–1` Only)
- **Erase range:** `0x000000–0x01FFFF` (`131,072` B = sectors `0` and `1`), returned to `0xFF`.
- **Protected range:** `0x020000–0x0FFFFF` (`917,504` B = sectors `2–15`), verified against SHA-256 **`5055d2b94e61fef9bbe615f64b36c2dde4e5b24f4649f7cf513849a50a095db4`**.
- **Prohibitions:** Never use `-b` (bulk erase), `-i 4`, `-i 32`, `-p` (automatic unprotect), or `-n`. Never restore the corrupted original `Region 0` (`orig_read1.bin`, `stored=0x1866`, `calc=0x9a8f`, `406` `0x05 0x00` page-start bytes) as a clean baseline.

### `iceprog -e` Source Inspection Results
- **`VERIFIED` (upstream `YosysHQ/icestorm` `iceprog/iceprog.c` + local binary `strings`):**
  - `case 'e'` sets `erase_mode = true`, parses size with `strtol`, scales `"k"` by `1024` and `"M"` by `1024 × 1024`. Local `/home/sahiln/opt/ecp5/libexec/iceprog` contains the `-e <size in bytes>` help text and `erase 64kB sector at 0x%06X..` format string.
  - `else if (erase_mode) { file_size = erase_size; }` requires no input file.
  - Alignment formula with `rw_offset=0`, `-i 64` (`block_size=0x10000`, `block_mask=0xFFFF`):
    - `begin_addr = 0 & ~0xFFFF = 0x000000`
    - `end_addr = (0 + 131072 + 65535) & ~0xFFFF = 0x020000` (exclusive)
    - Loop issues **strictly two** `0xD8` (`FC_BE64`) erases: **`0x000000`** and **`0x010000`**.
  - `if (!erase_mode)` skips the `programming..` loop completely (zero page writes).
- **Mandatory off-by-one guard:** The builder must enforce exact integer `erase_bytes == 131072` (`"131072"` or `"128k"` validated to `131072`). Even `131073` rounds `end_addr` up to `0x030000` and would erase sector `2`!
- **Alternative fallback (only if `-e` behaves unexpectedly on installed build during Phase 3):** Erase-plus-`0xFF` (`131,072`-byte all-`0xFF` immutable artifact passed with `-i 64 -v`, same `0x000000–0x01FFFF` footprint, verified identical against `0xFF`). Decision deferred until Phase 3 physically confirms `-e 131072` on `/home/sahiln/opt/ecp5/bin/iceprog`.
- **Implementation gate (`UNKNOWN`):** No `MDP-01` cleanup erase command is implemented/enabled until Phase 3 verifies on hardware that stderr shows **only** `0x000000` and `0x010000`, zero page writes occur, and full `-R 1M` readback passes.

### Three Distinct Artifact Categories

| Category | Role | Lifetime / Access | Can Become Next User's Baseline? |
|---|---|---|---|
| **Original forensic backup** | Disaster & forensic recovery (`orig_read1.bin`, `read2.bin`, `archive_copy3.bin`, `f2fd2fa7...050b`) | Permanent, off-repo `0400`/`0600` | **NEVER** (`Region 0` CRC-corrupted) |
| **Per-job pre-write snapshot** | Rollback if *that specific write* fails (`<jobs_dir>/<job_id>/pre_write_1m.bin`) | Per-job, `0600`, retention-managed | **NEVER** (may hold prior user's design) |
| **Approved release-cleanup baseline** | Erase spec `0x000000–0x01FFFF` + protected SHA-256 `5055d2b9...db4` (or immutable versioned golden `.bin`/`.bit`) | Admin-managed, read-only, SHA-256/CRC-pinned | **YES** (sole source) |

---

## 4. CRAM Cleanup Validation Requirements (Safe Electrical States — Not Blind All-Hi-Z)

> [!WARNING]
> **Do NOT assume an all-Hi-Z design is automatically safe.** Every idle bitstream candidate must be audited against its schematic and constraint file to prevent floating-input shoot-through, active-low LED ghosting, back-powering, LCD bias damage, or interfering with PS/Linux/shared buses.

Verified constraint baselines from `projects/` (each requires physical validation before enabling auto-cleanup):

| Board | Known Constrained Pins (`VERIFIED` from repo) | Required Safe-Idle Design Audit (`INFERRED` — Verify in Phase 4/5) |
|---|---|---|
| **`MDP-02` (`U3`)** | `B3` (`27 MHz` clk), `B1` (`D7` red LED, active-low `3.3 V` via `470 Ω`), `F2` (`D2` green LED, active-low `3.3 V` via `470 Ω`), `C5/B5/A5` (`D13` RGB, common-anode `VCC3V3HP` via `J26 3–4`) | Open-drain `1'bz` on `B1`/`F2` prevents back-powering `VCCIO` while keeping `D7`/`D2` OFF (`u3_led_blink.v`); confirm `C5/B5/A5` high/`Z` keeps `D13` dark; verify unused shared nets (`UART_*`, `PB1`) do not conflict. `U37` stays isolated (`J28` open). |
| **`MDP-03` (`U1`)** | `B3` (`27 MHz` clk), LP `E4/D5/F5/E5`, HS `C3/F4/B1/F2` → `LH154Q01` MIPI DSI LCD via `J2` | **`UNKNOWN`:** Confirm whether `LH154Q01` requires **LP-11 (`1`/`1`) idle**, **ULPS**, display-OFF command before idle, or `Hi-Z` to avoid panel artifacts/leakage. Measure/inspect LCD blank state during Phase 4. |
| **`PYNQ-Z2` (`XC7Z020`)** | `H16` (`125 MHz` PL clk), `R14` (`LD0` active-high), `M20` (`SW0` input) | Drive user LEDs (`LD0–LD3`) explicitly `0` (OFF); leave external headers/Pmod/Arduino/RPi inputs cleanly unused without output contention; **never** assert PS reset or drive MIO/PS/EMIO signals so **PS/Linux operation stays uninterrupted** (`JP4=JTAG`). |
| **`ECP5-5G Versa`** | `P3` (`100 MHz` LVDS clk), `led[0..7]` (`E16..F16`, `LVCMOS25`), `disp[0..13]` + `dp` (`M20..R17, U1`, `LVCMOS25`) | Confirm active-low vs active-high polarity of `led[0..7]` and 14-segment `disp` so all segments/LEDs are genuinely **OFF** in the idle `.bit`. **Do NOT use `REFRESH`/`-r`** because it can reload external SPI Flash if populated. |

**Artifact governance for all idle images:** Versioned (e.g., `u3_idle_v1.bin`, `pynq_z2_idle_v1.bit`), stored outside user-uploadable `projects/` in a read-only `baselines/` directory, immutable, SHA-256 verified before every cleanup run, and CRC-16-CCITT validated for iCE40 (`34675da`).

---

## 5. Shrike Lite & DE10-Standard — Separate Audit Requirements

### Shrike Lite (`vicharak_shrike_lite_01`)
- **Upstream documentation finding (`INFERRED` from `github.com/vicharak-in/shrike`, NOT yet verified on local unit):**
  - `shrike.reset()` toggles the RP2040↔`SLG47910V` **EN/PWR** control lines (normally run right before `shrike.flash()`).
  - Repo code (`gateway/services/programmer.py:354-360`, `VERIFIED`) uploads `:nexus_active.bin` to **RP2040 LittleFS** and executes `shrike.flash('nexus_active.bin')` into volatile `SLG47910V` SRAM.
- **Required Phase 6 read-only local audit (`UNKNOWN` until performed on connected unit):**
  1. Read-only inspection of LittleFS root listing (`mpremote fs ls :`) — verify whether `main.py`, `boot.py`, or stray `.bin` files exist and whether `main.py` auto-flashes any file on reset.
  2. Inspect exact `shrike` module version and `shrike.reset()` behavior on the installed MicroPython UF2.
  3. Confirm whether deleting `:nexus_active.bin` + calling `shrike.reset()` reliably clears `SLG47910V` outputs and leaves `REPL` responsive **without** touching `SLG47910V` **OTP NVM** or RP2040 firmware.
  4. Verify unique USB serial vs `usb_path` pinning.
- **Policy:** `auto_cleanup_supported = false` until the Phase 6 read-only audit and physical verification pass.

### Terasic DE10-Standard (`intel_de10_standard`, `4` boards)
- **`VERIFIED`:** Currently a disabled placeholder (`enabled=False`, `bitstream_validator="intel_sof_unimplemented"`, `programmer="quartus_pgm"`, absent from `central.db`).
- **Policy:** Keep strictly in **manual maintenance / unavailable** state (`auto_cleanup_supported = false`). No cleanup claims until USB-Blaster II discovery, unique per-board serial pinning, HPS-safe reset/cleanup (never power-cycling HPS Linux/SD/EPCS), Quartus validation, and physical tests are complete.

---

## 6. Golden Baseline Registry Design (`common/baselines.py`)

Immutable registry keyed by `(board_family, configuration_profile)` (optional per-slot override only by admin). Each entry defines:
- `baseline_id`, `version`, `board_family`, `configuration_profile`, `programming_method`
- `cleanup_strategy` (`flash_erase_range | load_golden_idle_cram | mcu_fs_delete_plus_idle | manual_maintenance`)
- `baseline_type` (`erased_user_sectors | golden_idle_bitstream | none`)
- `auto_cleanup_supported` (`bool`, **default `False`** until physical validation passes)
- `physical_validation_status` (`pending | passed | failed`) + `validated_at` / `validation_ref`
- `golden_artifact_path`, `golden_artifact_sha256`, `crc_validation_required` (`bool`)
- `permitted_erase_ranges` (exact byte bounds + `sector_size_kb`, e.g., `0x000000..0x020000`, `64`)
- `protected_flash_regions` (exact byte bounds + `label` + optional `expected_sha256`, e.g., `0x020000..0x100000` → `5055d2b9...db4`)
- `expected_jedec_id`, `require_unique_serial`, `verification_method`, `required_reset_procedure`, `cleanup_timeout_seconds`, `recovery_procedure`

**Integrity rule:** At gateway startup and before every cleanup run, reject any baseline whose artifact file is missing, symlinked, writable outside admin control, fails SHA-256, or fails format/CRC validation → quarantine affected board rather than falling back silently.

---

## 7. Dirty-State Persistence Rules (Fail-Closed)

Persisted in `central.db` (`boards` table) and mirrored in gateway `BoardManager`:

| Rule | Exact Behavior |
|---|---|
| **New / unverified board** | Initializes with `dirty_flag = 1`, `cleanup_state = 'unknown_dirty'` (requires verified cleanup or admin attestation before first user reservation). |
| **Before any mutating op** | Set `dirty_flag = 1` and commit to DB **before** dispatching `job_assign` (`program`) or invoking the programmer subprocess. |
| **Timeouts / failures / drops** | Job timeout, `programming_failed`, `programming_timeout`, gateway disconnect, or partial Flash write **never** clear `dirty_flag`. |
| **Server / gateway restart** | On server startup (or gateway reconnect where prior state cannot be cryptographically/hardware-verified), invalidate prior clean verification: set `dirty_flag = 1` (fail-closed) on every board. |
| **When `dirty_flag` clears to `0`** | **Only** after `VERIFYING_CLEAN` passes with unchanged board identity (`ftdi_serial` / pinned `usb_path`), matching baseline ID/SHA-256, and recorded `last_cleaned_at` + `last_cleanup_job_id`. |
| **Skip-cleanup condition (`dirty_flag == 0`)** | Allowed **only** when **all** hold: `dirty_flag == 0`, valid `last_cleaned_at`/`last_cleanup_job_id` evidence exists, physical board identity is unchanged, and zero potentially state-changing jobs were dispatched since that clean evidence. Otherwise cleanup runs unconditionally. |

---

## 8. Universal Reservation & Release Lifecycle

```mermaid
stateDiagram-v2
    [*] --> AVAILABLE
    AVAILABLE --> RESERVED: reserve_board() [requires cleanup_state==idle & dirty_flag==0]
    RESERVED --> PROGRAMMING: submit mutating job [sets dirty_flag=1 BEFORE exec]
    PROGRAMMING --> IN_USE: programmed
    PROGRAMMING --> RELEASE_REQUESTED: failure/timeout/cancel/release/expiry
    IN_USE --> PROGRAMMING: subsequent job [dirty_flag stays 1]
    IN_USE --> RELEASE_REQUESTED: explicit release / expiry / disconnect grace elapsed
    RESERVED --> AVAILABLE: release ONLY if dirty_flag==0 + valid clean evidence
    RESERVED --> RELEASE_REQUESTED: release if dirty_flag==1
    RELEASE_REQUESTED --> CLEANING: lock acquired + live identity re-resolved
    CLEANING --> VERIFYING_CLEAN: cleanup cmd RC=0
    VERIFYING_CLEAN --> AVAILABLE: verified clean [dirty_flag=0]
    CLEANING --> CLEANUP_FAILED: error / timeout / GW lost
    VERIFYING_CLEAN --> CLEANUP_FAILED: verify fail / protected SHA mismatch
    CLEANUP_FAILED --> QUARANTINED_MAINTENANCE: auto-quarantine [maintenance_mode=1]
    QUARANTINED_MAINTENANCE --> RELEASE_REQUESTED: admin re-run cleanup
    QUARANTINED_MAINTENANCE --> AVAILABLE: admin verified recovery/attestation
```

### Mandatory Trigger Handling
- **Explicit release:** Verify owner or admin; if a `program` job is active, cancel it cleanly or wait for safe completion (`SIGTERM → SIGKILL` / return `409` if uninterruptible mid-Flash write!) before entering `CLEANING`. Set reservation `status = 'releasing'` (blocks new reservations via unique index).
- **Reservation expiry:** `expire_reservations()` **never** sets a board `AVAILABLE`; it transitions `status = 'releasing'`, `cleanup_state = 'release_requested'`, and enqueues cleanup (`requested_by = 'expiry-sweep'`).
- **User session loss:** Wait for a configurable **disconnect grace period** (e.g., `disconnect_cleanup_grace_seconds`, default `300 s`, bounded by reservation TTL) so brief network blips do not wipe active work; once elapsed with no reconnect, transition to `RELEASE_REQUESTED`.
- **Job timeout / programming failure:** Keep `dirty_flag = 1`, hold lock until subprocess exits cleanly, and require cleanup (or immediate quarantine if SPI Flash write timed out mid-erase).
- **Gateway unreachable / WS disconnect:** Keep `cleanup_state` intact and place board in **`QUARANTINED / MAINTENANCE`** (`gateway_unreachable_dirty`) — **never** drop back to `AVAILABLE` until the gateway reconnects and verifies clean state.

---

## 9. Failure / Quarantine Behavior & Cross-Board Isolation

- **No blind retry loops:** On cleanup failure/timeout, terminate the subprocess group, retain `0600` logs + pre/post readback artifacts outside HTTP dirs, set `cleanup_state = 'quarantined'` + `maintenance_mode = 1` + structured `cleanup_error_json`, emit high-severity audit event, and notify Admin Portal.
- **Admin recovery actions:** `POST /api/v1/admin/boards/{id}/cleanup` (re-run verified cleanup) and `POST /api/v1/admin/boards/{id}/quarantine/clear` (requires written note + audit log; checks baseline status).
- **Cross-board isolation (`13` physical boards):**
  - `MDP-01` (`MDP01SPI`), `MDP-02` (`MDP02RGB`), `MDP-03` (`MDP03DSP`): unique EEPROM serials + per-slot `acquire_board_lock()` + explicit `configuration_profile` dispatch.
  - `4 × ECP5-5G Versa`: unique FTDI serial + `--busdev-num` + `--misc-device 0x00191043,8,ispclock --index-chain 0`.
  - `4 × DE10-Standard`: quarantined/manual until unique USB-Blaster II addressing exists.
  - `1 × PYNQ-Z2`: `usb_path` pin required if `>1` shared-`1234-tul` board attached; PS/Linux untouched.
  - `1 × Shrike Lite`: topology/serial-resolved `/dev/ttyACMx`; no OTP NVM/UF2 access.
  - Re-resolve live USB address immediately before cleanup; reject `0` or `>1` matches (`usb_mismatch` / `ambiguous_usb_device`).

---

## 10. Backend, API, Gateway & Test Summary *(Planned — Not Implemented)*

- **DB (`server/db.py`, additive):** `boards.{cleanup_state, dirty_flag, last_cleaned_at, last_cleanup_job_id, cleanup_error_json}`, `reservations.status='releasing'`, `remote_jobs.{job_type, cleanup_baseline_id, cleanup_strategy}`, `platform_settings.disconnect_cleanup_grace_seconds`.
- **API (`server/app.py`):** Upgrade `POST /api/v1/boards/{id}/release` (`202 Accepted` when cleanup queued); add admin-only `POST /api/v1/admin/boards/{id}/cleanup`, `POST /api/v1/admin/boards/{id}/quarantine/clear`, and `GET /api/v1/admin/baselines`. Sanitize user-facing responses (no USB/Flash internals).
- **Gateway (`remote_client.py`, `job_manager.py`, `board_manager.py`, `programmer.py`):** Handle `job_type="cleanup"` under `acquire_board_lock()`, preserve `dirty_flag`/`cleanup_state` across `refresh_hardware()`, fail-safe quarantine on `recover_interrupted_jobs()`, and record full cleanup audit metadata (`actor`, `trigger`, `baseline_id`, `artifact_sha256`, `jedec_id`, `expected/actual_erased_sectors`, `readback_sha256`, `protected_region_ok`, `return_code`, `timed_out`, `duration_ms`).
- **Testing:** Mocked unit tests covering every transition, `dirty_flag` restart/failure/skip rules, expiry/disconnect grace, concurrent reserve blocking (`409`), tampered artifact rejection, `-e 131072` off-by-one guard, protected-region mismatch, and `13`-board isolation — followed by gated per-board physical validation before setting `auto_cleanup_supported=true`.

---

## 11. Approved 6-Phase Rollout Order & Implementation Dependencies

| Phase | Scope | Exit Gate Before Next Phase |
|---|---|---|
| **Phase 1** | **Baseline registry (`common/baselines.py`) & universal cleanup interfaces** (additive DB fields, lifecycle enums, `CleanupRequest`, API/WS contract, `dirty_flag` persistence; all boards `auto_cleanup_supported=false`) | Code review + schema migration dry-run on DB copies |
| **Phase 2** | **Mocked cleanup adapters & lifecycle tests** (all transitions, expiry/grace/restart/quarantine, tamper guards, isolation, `iceprog_cram_s` non-regression) | Full regression suite passes (excl. pre-existing TLS AKI issue) |
| **Phase 3** | **`MDP-01` SPI cleanup implementation & controlled physical verification** (verify local `iceprog -i 64 -e 131072` zero-write footprint, `0x000000–0x01FFFF` == `0xFF`, `0x020000–0x0FFFFF` == `5055d2b9...db4`, cold boot idle, failure/quarantine path) | Explicit operator approval + physical PASS before enabling `mdp-01` |
| **Phase 4** | **`MDP-02` / `MDP-03` CRAM idle cleanup & physical verification** (electrical audit & build of `u3_idle.bin`, `u1_idle.bin` incl. `LH154Q01` LP-11/Hi-Z check, CRC-16 + SHA-256 pinning, live LED/LCD blank test) | Physical PASS on both boards individually |
| **Phase 5** | **`PYNQ-Z2` & `ECP5-5G Versa` cleanup & physical verification** (build `pynq_z2_idle.bit` preserving PS/Linux & `ecp5_versa_idle.bit` without `REFRESH`; test isolation across all 4 Versa boards) | Physical PASS per board model/slot |
| **Phase 6** | **`Shrike Lite` & `DE10-Standard` support** (Shrike read-only `shrike.reset()`/`main.py`/LittleFS/`:nexus_active.bin` audit first; DE10 full programming/HPS-safe integration milestone) | Separate hardware audit & explicit approval per board |

*Rule:* **No board enables `auto_cleanup_supported=true` until its own physical validation phase passes.**

---

## 12. Finalized Decisions & Remaining Hardware Questions

**Approved decisions (`2026-12-31`):**
- **`disconnect_cleanup_grace_seconds = 300`** (`5 min` default). Explicit user release triggers cleanup immediately; temporary session/network disconnect waits `300 s`; reservation expiry initiates cleanup (never straight to `AVAILABLE`); gateway offline quarantines until cleanup can be verified.
- **Dirty-state policy approved:** default dirty on new/unverified/restart/interruption; mark dirty *before* mutating operations; clear only after verified cleanup with unchanged hardware identity.
- **Design directions approved (pending per-board physical verification):** `MDP-01` Strategy A (`131,072` B exact erase of sectors `0–1`, protected SHA-256 `5055d2b9...db4`, no bulk erase), `MDP-02`/`MDP-03`/`PYNQ-Z2`/`ECP5-5G Versa` safe idle bitstreams (no `ECP5` `REFRESH`, preserve `PYNQ` PS/Linux), `Shrike Lite` & `DE10-Standard` manual maintenance pending audits.

**Remaining hardware questions:**
1. **Installed `iceprog` `-e 131072` live check (Phase 3):** Confirm installed `/home/sahiln/opt/ecp5/libexec/iceprog` performs strictly two `0xD8` erases and zero page writes (else fall back to erase-plus-`131,072`-byte-`0xFF` image).
2. **`MDP-03` `LH154Q01` safe-idle electrical state (Phase 4):** Confirm LP-11 idle vs display-OFF sequence vs Hi-Z prevents phantom glow or panel leakage.
3. **`ECP5-5G Versa` LED/7-seg polarity (Phase 5):** Verify exact idle output level keeping `led[0..7]` and `disp[0..13]`/`dp` dark.
4. **`Shrike Lite` local firmware audit (Phase 6):** Confirm installed `shrike.reset()`, presence/contents of `main.py`, and whether RP2040 exposes a unique USB serial.
