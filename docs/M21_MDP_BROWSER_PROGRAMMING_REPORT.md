# M21 Milestone Report: MDP Browser-Dispatched Programming Integration

**Date:** 2026-12-30  
**Repository:** `/home/sahiln/fpga-nexus` (`main` @ `37e62316eecd6f14f62c0c4790e4b21f48ba6a47`, **no Git commit/push performed**)  
**Status:** **COMPLETE — 3 / 3 Browser-Dispatched End-to-End Physical Tests PASSED**  
**SPI Flash Safety:** Zero SPI Flash or EEPROM operations. **`mdp-01` (`0:8.3`) stayed `DISABLED` with `0` jobs submitted and both FTDI interfaces untouched.**

---

## 1. Architecture & Implementation Changes

M21 reused the existing M19 configuration-aware slot registry, backend RBAC/reservation/validation APIs, WebSocket `slot_registry_sync`, and `Ice40IceprogAdapter` (`iceprog -d d:BUS/DEV -I A -S`). Only **one targeted runtime fix** and **one new M21 test** were needed:

| File | Change |
|---|---|
| [gateway/hardware/inventory.py](file:///home/sahiln/fpga-nexus/gateway/hardware/inventory.py#L334-L348) | Updated `list_unassigned_devices()` to match disabled registered slots too, so disabled `mdp-01` (`0:8.3`) is not re-surfaced as unassigned in the Admin Portal (prevents accidental reassignment). Duplicate/collision checks remain active. |
| [tests/test_m19_mdp_slot_registry.py](file:///home/sahiln/fpga-nexus/tests/test_m19_mdp_slot_registry.py#L854-L961) | Added `test_m21_registered_unserialized_slots_disabled_mdp01_and_exact_commands` covering disabled `mdp-01` hidden from unassigned and refused (`slot_disabled`), exact `iceprog -d d:001/120 -I A -S` and `d:001/121 -I A -S` argv generation, unknown FTDI device reported unassigned (`unregistered_usb_path`), and duplicate `usb_path` fail-closed (`ambiguous_usb_device`). |
| `data/slots.json` (`0600`) | Automatically synced over WebSocket `slot_registry_sync` (`slot_count=3`, `outcome=ok`). |

Unrelated board profiles (`pynq_z2`, `lattice_ecp5_versa_01`, `vicharak_shrike_lite_01`, disabled placeholders), `common/boards.py`, `common/mdp_configs.py`, `gateway/services/programmer.py`, `server/app.py`, `server/db.py`, and frontend JS were **not modified** in M21.

---

## 2. Registered Physical Slots (`central.db` `physical_slots` + `data/slots.json`)

| Slot ID | Configuration Profile | `usb_path` | M20 `Bus:Dev` → M21 Live `Bus:Dev` | `enabled` | `programming_enabled` | `configuration_verified` | Target / Mode |
|---|---|---|---|---|---|---|---|
| **`mdp-01`** | `mdp_spi_flash` (`u37_m25p80`, `U3` boot target) | `pci-0000:00:14.0-usb-0:8.3` | `001:117` *(untouched)* | **`false`** | **`false`** | `false` | **DISABLED / Discovery-Only** |
| **`mdp-02`** | `mdp_u3_rgb_led` (`u3`) | `pci-0000:00:14.0-usb-0:8.1` | `001:120` → **`001:125`** *(auto-resolved)* | `true` | `true` | `false` *(pending `J17/J25/J27` photo)* | `iceprog_cram_s` (`-S`) |
| **`mdp-03`** | `mdp_u1_display` (`u1`) | `pci-0000:00:14.0-usb-0:10.1` | `001:121` → **`001:124`** *(auto-resolved)* | `true` | `true` | `true` | `iceprog_cram_s` (`-S`) |

- **`unassigned_devices`:** `[]` (all 3 attached `0403:6010` units cleanly accounted for).
- **Live services restarted cleanly:** Central server PID `611104` (`https://10.240.158.21:8443`, `/health` → `200 ok`, unauth `/api/v1/boards` and `/api/v1/admin/slots` → `401`), Gateway agent PID `611249` (`gw-local-01`).
- **Pre-M19 stale DB rows preserved:** `lattice_ice40up5k_mdp`, `_slot2`, and `_slot3` remain `offline` since `09:16:16Z` (not deleted to preserve historical job FK references).

---

## 3. End-to-End Flow & Live USB Revalidation

```text
Browser (Arctic White UI, https://10.240.158.21:8443)
  → Reserve mdp-02 / mdp-03 (RBAC + 1-reservation-per-user + slot_disabled/prog_enabled guards)
  → Upload .bin artifact (server validates lattice_ice40up5k_bin header, bounds, SHA-256)
  → Submit job (X-Board/board_id = mdp-02 or mdp-03)
  → WebSocket dispatch to gw-local-01
  → Gateway acquires per-board lock, re-scans live USB by registered usb_path
  → Fails closed on missing/ambiguous match; resolves live Bus:Dev (001:125 / 001:124)
  → Ice40IceprogAdapter runs: /home/sahiln/opt/ecp5/bin/iceprog -d d:<BBB>/<DDD> -I A -S <staged.bin>
  → Job result, adapter-accurate verification_scope, and stderr streamed back to server & UI
```

**Re-enumeration proof:** At `18:46 IST`, both `mdp-02` (`001:120 → 001:125`) and `mdp-03` (`001:121 → 001:124`) shifted `Bus:Dev`. Because slots bind to physical `usb_path` and revalidate immediately before programming, every browser job targeted the exact right physical board without manual updates or guessing.

---

## 4. Browser-Dispatched Physical Test Results (Tests A, B, C)

| Test | Job ID | Slot / Profile / Live `Bus:Dev` | Bitstream & SHA-256 | Command / Adapter / `rc` / Duration | Gateway Log (`stderr`) | Physical Verification |
|---|---|---|---|---|---|---|
| **TEST A** | `460691ca-d4ef-473b-9b73-7dfe912b5230` | `mdp-02` · `mdp_u3_rgb_led` · `0:8.1` (`001:125`) | `u3_led_blink.bin` (`104,090` B) · `bc93f851...83b963e` | `ice40_iceprog` (`iceprog -d d:001/125 -I A -S`) · **`rc=0`** · `517.2 ms` | `init..` / `cdone: high` / `reset..` / `cdone: high` / `programming..` / `cdone: high` / `Bye.` | **PASS** (operator confirmed `yes`) |
| **TEST B** | `cee53f65-ed12-4445-b38e-d2ff8a1fd579` | `mdp-02` · `mdp_u3_rgb_led` · `0:8.1` (`001:125`) | `u3_d13_sos_v2.bin` (`104,090` B) · `5459d1d4...27bdfa` | `ice40_iceprog` (`iceprog -d d:001/125 -I A -S`) · **`rc=0`** · `351.08 ms` | Same clean `init..` → `Bye.` | **PASS** (operator confirmed `yes`) |
| **TEST C** | `6f07c9c2-9df1-4b76-94cd-5e6d047cf5f1` | `mdp-03` · `mdp_u1_display` · `0:10.1` (`001:124`) | `u1_dsi_hello.bin` (`104,090` B) · `e3643035...12a0c7d` | `ice40_iceprog` (`iceprog -d d:001/124 -I A -S`) · **`rc=0`** · `342.29 ms` | Same clean `init..` → `Bye.` | **PASS** (operator confirmed `yes`) |

- **`verification_scope` returned on all 3 jobs:** `"iceprog -S volatile CRAM load exit status only; CRAM is not read back, and FTDI CDONE reflects U3 CDONE_C only when J26 7-8 are bridged"`.
- **`mdp-01` untouched proof:** `SELECT COUNT(*) FROM remote_jobs WHERE board_id = 'mdp-01'` → **`0`**. Post-run `/dev/serial/by-path/` confirms both `0:8.3:1.0` (`ttyUSB4`) and `0:8.3:1.1` (`ttyUSB5`) remain bound to `ftdi_sio`. (`mdp-02` Ch. A and `mdp-03` Ch. A detached as expected; Ch. B remained bound.)
- **Clone-DB live check:** `reserve_board("mdp-01")` returned **`slot_disabled`**; concurrent second reservation by same user enforced (`Maximum concurrent reservations reached (1)`).

---

## 5. Regression & Security Test Results

- **M19 + M21 + M18 focused run:** **`21/21 OK`** (`1.971 s`).
- **Full regression suite (25 modules: `m19` incl. M21, `m18`, `m17`, `m16`, `m3`–`m9`, `board_availability_detection`, `new_arch_gateway_hardening`, `step_e_usb_inventory_and_tls`, `m11_m12_web_api`, `new_arch_step_c_api`, `portal_rbac_and_admin`, `project_bitstream_library`, `ui_refinements_and_local_gw`, `security_audit_hardening`, `security_sqli_hardening`, `step_e3b_tls_hardening`, `step_e_bitstream_retention`, `step_e_runtime_config`, `step_e_token_management`):** **`162/162 OK`** (`53.682 s`).
- **Isolated pre-existing TLS test (untouched):** `tests.test_step_e3a_tls_validation` → **`4 pass / 1 error`** (`3.499 s`; `Missing Authority Key Identifier` under Python 3.14 / OpenSSL 3.5+).

---

## 6. Remaining Limitations & Cosmetic Items

1. **No unique FTDI `iSerial`:** Moving any MDP board to a different USB port invalidates its `usb_path` binding (slot goes offline; new port reports unassigned) until an approved EEPROM serial milestone.
2. **No electronic jumper sensing (`electronic_jumper_sense=False`):** Software cannot verify `SW5`, `J19`, `J28`, or `J26` positions; `mdp-02` remains `configuration_verified=false` pending a photo record of `J17/J25/J27`.
3. **Minor cosmetic strings (non-blocking):** `server/db.py` `status_reason` still reads `"Gateway healthy, USB-JTAG detected, identity verified"` on `usb_spi` slots; `common/mdp_configs.py:69` (`W5`) and `common/boards.py:235` (`W7`) wording notes remain deferred; new `mdp_configs.py` fields are not yet rendered in `web/static/js/admin.js` (`W4`); `verification_scope` always mentions `J26 7-8` even for `U1` (`mdp-03`).
4. **Channel A `ftdi_sio` detach:** Expected after `iceprog -S`; USB replug or `SW2` power-cycle restores `ttyUSB*` and clears volatile CRAM.
5. **Pre-existing TLS dev cert:** `data/server/tls/lan_dev.crt` expires `2027-01-21` (~21.8 days).

---

## 7. Rollback Instructions

Checkpoint preserved at [m21_pre_change/](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/m21_pre_change) (`SHA256SUMS.txt` verified):
1. Stop live server (PID `611104`) and gateway agent (PID `611249`).
2. Restore `central.db`, `gateway.db`, and `slots.json` from `m21_pre_change/` (remove `-wal`/`-shm` before replacing DBs; keep `0600`).
3. Restore `gateway/hardware/inventory.py` from `m21_pre_change/code_snapshot.tar.gz` if reverting the disabled-slot `list_unassigned_devices()` fix.
4. Restart server and gateway.
5. For volatile FPGA rollback, toggle `SW2` OFF→ON or replug USB on `mdp-02`/`mdp-03`.
