# M22 Report: Persistent USB Hardware Identity and Port-Independent Board Detection

**Milestone:** M22 (Deliverable 2: Phase 4 Tests/Bugfix + Phase P1 Read-Only Backups for `MDP-02`/`MDP-03`)  
**Date:** 2026-12-30  
**Work Type:** **Software-only + strictly read-only EEPROM backups** (zero EEPROM writes/erases, zero jumper/USB wiring changes, zero live DB/`slots.json`/service/Git mutations)  
**Gate Status:** **STOPPED AT EEPROM PROGRAMMING GATE** — all 3 backups complete, recovery readiness remains **`NOT ESTABLISHED`**.

**Repository State:**
- Working tree: `/home/sahiln/fpga-nexus` (`main` @ `37e62316eecd6f14f62c0c4790e4b21f48ba6a47`, `152` pre-existing status entries)
- GitHub `origin/main` & `github-main`: `fb31d57dc57be3db85ff9eb92f972d9e85ce9744` (includes M18–M21)

---

## 1. Live USB Descriptor Snapshot (Read-Only Sysfs, 2026-12-30 21:49 IST)

| USB Path | Live `Bus:Dev` | Previous M20 / M21 `Bus:Dev` | VID:PID | Mfg / Product | `iSerial` | Current Role (Port-Bound) |
|---|---|---|---|---|---|---|
| `1-10.1` | **`001:006`** | `001:121` → `001:124` | `0403:6010` | `FTDI` / `Dual RS232-HS` | **`<absent>`** | `mdp-03` (`mdp_u1_display`) |
| `1-8.1` | **`001:007`** | `001:120` → `001:125` | `0403:6010` | `FTDI` / `Dual RS232-HS` | **`<absent>`** | `mdp-02` (`mdp_u3_rgb_led`) |
| `1-8.3` | **`001:010`** | `001:117` | `0403:6010` | `FTDI` / `Dual RS232-HS` | **`<absent>`** | `mdp-01` (`mdp_spi_flash`, **disabled**) |

**Key observation (`VERIFIED`):** All three boards re-enumerated again (`001:117/120/121` → `001:124/125` → `001:006/007/010`), confirming why `Bus:Dev` is volatile and why unique FTDI `iSerial` values (`MDP01SPI`, `MDP02RGB`, `MDP03DSP`) are required for true port-independent identity.

---

## 2. Phase 1: Read-Only Architecture Audit (10-Question Matrix)

Inspected directly in `common/mdp_configs.py`, `common/boards.py`, `gateway/hardware/detector.py`, `gateway/hardware/inventory.py`, `gateway/config.py`, `gateway/services/board_manager.py`, `gateway/services/programmer.py`, `gateway/services/remote_client.py`, `server/app.py`, `server/db.py`, `web/static/js/admin.js`, and `tests/test_m19_mdp_slot_registry.py`.

| # | Audit Question | Status | Verified Implementation Evidence |
|---|---|---|---|
| 1 | Does serial-first matching already exist? | **YES (`VERIFIED`)** | `gateway/hardware/inventory.py:290-332` (`match_device_to_slot()`): when `inst.ftdi_serial` is set, matches **exclusively** by case-insensitive `ftdi_serial`. `board_manager.py:730-733` and `programmer.py:854-863` ignore `usb_path` when `ftdi_serial` is assigned. `programmer.py:939` prefers `s:0x0403:0x6010:<serial>` over `d:BBB/DDD`. |
| 2 | Does USB-path matching work as fallback? | **YES (`VERIFIED`)** | When `inst.ftdi_serial` is empty/null, `match_device_to_slot()` matches `usb_path` **and** requires `ftdi_serial` on the live device to be empty (prevents stealing serialized boards plugged into an old port). |
| 3 | How are serial numbers stored in physical slot configs? | **YES (`VERIFIED`)** | `server/db.py:351-356`: `physical_slots.ftdi_serial` with partial unique index `idx_physical_slots_gw_serial` on `(gateway_id, LOWER(ftdi_serial)) WHERE ftdi_serial IS NOT NULL`, plus `idx_physical_slots_gw_usb_path`. Synced to `data/slots.json` (`0600`) via WebSocket `slot_registry_sync`. |
| 4 | Does the gateway detect FTDI `iSerial` values? | **YES (`VERIFIED`)** | `gateway/hardware/detector.py:270-298,339`: `_read_udev_usb_props()` reads `ID_SERIAL_SHORT` from `udevadm info` and sets `ftdi_serial` (plus flags `shared_factory_serial` for PYNQ's `1234-tul`). **Note (`INFERRED`):** live Linux `udev` emission of `MDP01SPI`/`MDP02RGB`/`MDP03DSP` is untested until EEPROM programming occurs. |
| 5 | How are duplicate or missing serial numbers handled? | **YES (`VERIFIED`)** | Duplicate `ftdi_serial` in DB raises `409 duplicate_serial` (`server/db.py:1197,1299`). Live duplicate serials return `ambiguous_usb_device` in `match_device_to_slot()`, `list_unassigned_devices()` (`reason="duplicate_serial"`), `board_manager.refresh_hardware()`, and `programmer._check_hardware_compatibility()`. Missing serial falls back to `usb_path` if pinned, else fails closed. |
| 6 | Can two identical FTDI boards be distinguished? | **CONDITIONAL (`VERIFIED`)** | **With unique `iSerial`:** YES, on any USB port. **Without `iSerial`:** only by distinct registered `usb_path`; never by enumeration order. |
| 7 | How does the Admin Portal display board identity? | **YES (`VERIFIED`)** | `web/static/js/admin.js:785-789,931-949,1036-1044`: displays `Serial`, `USB` path, `last_seen_usb_path`, `last_seen_busdev`, `Config Profile`, `Capabilities`, `Methods`, `Jumper Sensor: None (manual attestation)`, `Enabled`/`Disabled`, `Manually Verified`/`Unverified`, and Unassigned table (`serial`, `usb_path`, `busdev_num`, `reason`). |
| 8 | What happens when a board moves to a new USB port? | **YES (`VERIFIED`)** | **With `iSerial`:** slot follows the board automatically and updates `last_seen_usb_path` / `last_seen_busdev`. **Without `iSerial`:** old slot goes offline, new port appears under Unassigned (`unregistered_usb_path`). |
| 9 | What happens when two boards are swapped? | **CONDITIONAL (`VERIFIED`)** | **With unique `iSerial`:** both resolve accurately to their true slots. **Without `iSerial`:** software **cannot** detect a swap between two registered `usb_path` ports (M21 limitation). |
| 10 | Does the current implementation fail closed on ambiguity? | **YES (`VERIFIED`)** | `scan_hardware()` (`detector.py:619-626`), `match_device_to_slot()`, `board_manager.refresh_hardware()`, and `programmer._check_hardware_compatibility()` all reject `>1` matches with `ambiguous_usb_device` before calling `iceprog`. Unpinned slots skip scanning (`board_manager.py:736-742`). |

### Identified Gaps (Do Not Rewrite Working Code)

| Gap ID | Severity | Description | Planned Action |
|---|---|---|---|
| **G1** | ~~Medium~~ **CLOSED (`3/3`)** | `udev` `ID_SERIAL_SHORT` **verified live** on all three boards: `MDP-01` (`MDP01SPI`, `1-8.3`, `001:011`), `MDP-02` (`MDP02RGB`, `1-8.1`, `001:013`), `MDP-03` (`MDP03DSP`, `1-10.1`, `001:015`). | Ready for Phase 6 multi-board port-swap test & `physical_slots.ftdi_serial` registration (separate approval). |
| **G2** | Medium | ~~Missing tests for simultaneous serialized swap, conflicting `ftdi_serial` vs `usb_path`, and disabled `mdp-01` with `MDP01SPI`~~ | **CLOSED in Phase 4** — added 3 tests; caught and fixed explicit conflicting `usb_path` bug in `gateway/services/programmer.py` (`+4` lines). |
| **G3** | Low | `web/static/js/admin.js` does not yet render the four M19.4 `common/mdp_configs.py` fields (`flash_device`, `intended_boot_target`, `sw5_orientation`, `config_verification_basis`) (`W4`). | Optional UI polish in a future scoped task. |
| **G4** | Low | `server/db.py` `physical_slots` does not reject `enabled=True` for `mdp_spi_flash` (though `programming_enabled=False` still prevents reservation/programming). | Keep `mdp-01` `enabled=False`; optional server guard later. |
| **G5** | Low | Minor wording drift: `common/mdp_configs.py:69` (`W5`), `common/boards.py:235` (`W7`), `server/db.py` `USB-JTAG` label on `usb_spi`, and `verification_scope` citing `J26 7-8` for `U1`. | Optional wording cleanup later. |
| **G6** | **BLOCKING** | ~~`MDP-02` and `MDP-03` had no Step P1 EEPROM backup~~ **All 3 boards now backed up (`0xFF × 256`).** **External recovery equipment (XGecu T48 + SOT-23-6→DIP-8 adapter + rework technician) is still NOT confirmed.** | Recovery readiness = **`NOT ESTABLISHED`**. Gate stays closed. |

---

## 3. Summary of Verified vs. Inferred vs. Unknown

- **VERIFIED:** Serial-first architecture, DB uniqueness indexes, `data/slots.json` sync, Admin Portal identity display, fail-closed ambiguity handling (including explicit conflicting `usb_path` fix in `programmer.py`), `U6` schematic (`93LC56BT-I/OT`, Sheet 11), **all three `U6` EEPROMs factory blank (`0xFF × 256`, SHA-256 `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`)**, `MDP-01` preview `MDP01SPI` (`f24732bb...6307`, checksum `0x3723`), installed `libftdi1 1.6~rc1-1build1` / `gcc` / `pkg-config`, and live re-enumeration with empty `iSerial`.
- **INFERRED:** Linux `udevadm` will expose `ID_SERIAL_SHORT=MDP01SPI` (and `MDP02RGB`/`MDP03DSP`) cleanly after EEPROM write + USB replug.
- **UNKNOWN:** Physical availability of XGecu T48 + SOT-23-6→DIP-8 adapter + rework technician; whether in-circuit `U6` recovery works safely without removing `U6`.

---

## 4. Linked M22 Documents

- [M22_PROGRESS_LOG.md](file:///home/sahiln/fpga-nexus/docs/M22_PROGRESS_LOG.md)
- [M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md](file:///home/sahiln/fpga-nexus/docs/M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md)
- [M22_TEST_EVIDENCE.md](file:///home/sahiln/fpga-nexus/docs/M22_TEST_EVIDENCE.md)

## 5. M22.3 Programming Method Summary (2026-12-30)

- **ECP5 vs. MDP clarified:** ECP5-5G Versa shipped with factory-programmed FTDI serials (`FT1V73S6`); we only programmed ECP5 **FPGA SRAM** via `openFPGALoader`, never its FTDI EEPROM. MDP shipped with factory-blank `U6` EEPROMs (`0xFF × 256`).
- **USB in-circuit programming is supported:** `EP_CS`/`EP_CLK`/`EP_DI` are strictly isolated on Sheet 11 between `U9` (`FT2232H`) and `U6` (`93LC56BT-I/OT`). **`libftdi1 1.6~rc1-1build1` (already installed)** is the recommended method — **no external programmer or chip removal is needed for normal USB programming.**
- **External recovery role:** **XGecu T48 + SOT-23-6→DIP-8 + rework** is strictly a **worst-case brick-recovery precaution** (not a programming tool). **M22 COMPLETE (`3/3` Serialized, Registered & Live Port-Swap Verified):** `MDP-01` = **`MDP01SPI`** (`0:10.1`, `001:016`, `DISABLED`), `MDP-02` = **`MDP02RGB`** (`0:8.3`, `001:018`, `AVAILABLE`), `MDP-03` = **`MDP03DSP`** (`0:8.1`, `001:017`, `AVAILABLE`), `unassigned_devices: []`, `DB_SLOTS_JSON_CONSISTENT=True`. See Sections 10–13 of [M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md](file:///home/sahiln/fpga-nexus/docs/M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md). Git remains uncommitted pending approval.
