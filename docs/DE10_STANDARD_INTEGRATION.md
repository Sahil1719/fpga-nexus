# Terasic DE10-Standard Software Integration (M25 Phase F)

> [!IMPORTANT]
> **Software ready — physical hardware validation PENDING.**
> `intel_de10_standard.enabled` remains **`False`** in `common/boards.py`, and `intel_de10_standard_manual` remains `auto_cleanup_supported=False` / `physical_validation_status=pending` in `common/baselines.py`. Do **not** claim physical DE10 integration is complete until a supervised test passes on actual hardware.

## 1. Verified Hardware Facts vs. Assumptions

| Aspect | Status | Details |
|---|---|---|
| FPGA / SoC part | **Verified** | Intel/Altera Cyclone V SE SoC `5CSXFC6D6F31C6` |
| Onboard JTAG interface | **Verified** | USB-Blaster II on micro-USB `J13` (EZ-USB FX2) |
| USB VID:PID | **Verified** | `09fb:6810` (uninitialized FX2) / `09fb:6010` (initialized after firmware load) |
| JTAG chain order | **Verified** | `@1` = `SOCVHPS` (ARM Cortex-A9 DAP, IDCODE `0x4BA00477`), `@2` = `5CSXFC6D6` (FPGA fabric, IDCODE `0x02D020DD`) |
| `MSEL[4:0]` (`SW10`) | **Verified** | 6-pos DIP switch `SW10`: `10010` = Active Serial (EPCS128 boot), `01010` = FPPx32 (HPS/microSD Linux configures FPGA) |
| `.sof` header magic | **Verified** | `b"SOF\x00"` (`53 4F 46 00`) proprietary Intel container |
| `quartus_pgm` CLI | **Verified** | `quartus_pgm -c <cable_selector> -o "p;<file.sof>@2"` (strictly volatile SRAM `@2`; `@1` `SOCVHPS` unassigned) |
| `openFPGALoader` option | **Verified (doc)** | `-c usb-blasterII` supports uncompressed `.rbf` (Cyclone V JTAG does not support compressed `.rbf`); not yet tested on gateway host |
| Exact `SW10` state of lab boards | **Pending check** | Must be physically inspected on all 4 lab boards prior to first test |
| USB-Blaster II unique serials | **Pending check** | Must be checked with `lsusb`/`udevadm` once boards are attached; software assumes serials may be absent and requires `usb_path` pinning |
| Installed `quartus_pgm` path | **Pending check** | Gateway PC toolchain installation path and udev rules (`09fb:6810`, `09fb:6010`) must be verified |

## 2. Software Integration Implemented (Offline / Mocked)

- **`common/boards.py`:** Updated `SUPPORTED_BOARDS["intel_de10_standard"]` with `5CSXFC6D6F31C6`, `0x02D020DD`, `transport="usb_blaster2"`, `programmer="quartus_pgm"`, `programmer_kind="intel_quartus_pgm"`, `jtag_misc_devices=("0x4ba00477,4,socvhps",)`, `jtag_index_chain=2`, `allowed_extensions=(".sof", ".rbf")`, `enabled=False`. Added read-only helpers `get_board_profile_any()` and `list_all_board_profiles()` without loosening `get_board_profile()`.
- **`common/bitstream.py`:** Added `validate_intel_cyclonev_sof()`, `validate_intel_cyclonev_rbf()`, and `validate_intel_cyclonev_bitstream()` (`intel_cyclonev_sof`). Checks safe containment, size bounds, SHA-256, `SOF\x00` magic, Cyclone V part prefix when present, non-blank `.rbf` header, and explicitly rejects non-volatile flash formats (`.pof`, `.jic`, `.ekp`, `.jam`, `.jbc`).
- **`gateway/hardware/detector.py`:** Added `detect_usb_blaster2()` (`09fb:6810` / `09fb:6010`, tracks `blaster_initialized`), `validate_quartus_cable()` (rejects shell metacharacters and ambiguous generic names `"DE-SoC"`, `"USB-BlasterII"`, `"USB-Blaster II"`), `usb_blaster2` matching in `device_matches_profile()`, and passive-only handling in `scan_hardware()`. Active `jtagconfig`/`quartus_pgm` probing remains safely disabled (`not_ready`) until physical validation.
- **`gateway/services/programmer.py`:** Added `build_quartus_pgm_command()` (`shell=False`, `.sof` only, strictly `@2`, validated explicit cable selector) and `IntelQuartusPgmAdapter`, wired into `FPGAProgrammer.program()` and `_verification_scope_for_profile()`.
- **`common/slot_configs.py` (DE10-01 multi-board readiness):** Generalized slot configuration catalog across all 5 board families (`pynq_z2_jtag_sram`, `ecp5_versa_jtag_sram`, `shrike_lite_cdc_sram`, `de10_standard_jtag_sram`, plus all 3 MDP profiles re-wrapped verbatim from `common/mdp_configs.py`). Adds declarative 4-slot helper `build_de10_standard_slot_definitions()` for `de10_standard_01..04` (always `enabled=False`, `programming_enabled=False`, unpinned by default, duplicate pins rejected; never auto-seeded into live DBs).
- **`server/db.py` & `server/app.py`:** Generalized `create_physical_slot()`, `update_physical_slot()`, and `_board_view()` across all 5 families using `get_slot_config()` + `get_board_profile_any()`. Enforces `409 board_family_disabled` when attempting to enable a disabled board family (`intel_de10_standard`), keeps `fpga_part="5CSXFC6D6F31C6"` accurate, and invalidates clean evidence (preserving `quarantined`/`cleanup_failed`) on identity/configuration changes. `GET /api/v1/admin/boards` and `GET /api/v1/admin/slots` expose `slot_configs` (7) alongside backward-compatible `mdp_configs` (3).
- **`gateway/hardware/inventory.py` & `gateway/services/board_manager.py`:** Generalized `validate_slot_entries()` (rejects `enabled=True` for disabled families), case-insensitive `usb_path` matching, `list_unassigned_devices()` across managed disabled families (passive collision reporting for `09fb:6810`/`6010`), `detect_usb_blaster2()` wiring in `list_local_usb_devices()` and `discover_usb_boards()`, and quarantine-preserving mirror invalidation in `apply_slot_registry()`.
- **`gateway/hardware/detector.py` & `gateway/services/programmer.py`:** Removed duplicate `usb_blaster2` branch in `scan_hardware()`; added `derive_quartus_cable_selector()` translating verified Linux bus + `usb_path` into `DE-SoC [<bus>-<port_chain>]` (refusing bare `"DE-SoC"`, `"USB-Blaster II"`, or unmapped serials); tightened `build_quartus_pgm_command()` to reject `@` in bitstream paths and enforce `profile.jtag_index_chain == 2`; enforced `board_disabled`, `slot_disabled`, `programming_method_unavailable`, `unsupported_quartus_format` (for `.rbf`), `missing_usb_selector`, and `invalid_quartus_target` cleanly inside `FPGAProgrammer.program()`.
- **`common/bitstream.py`:** Fixed `_extract_ascii_part_match()` to prefer matching Cyclone V token when multiple `5C*` tokens appear in metadata while still rejecting wrong parts (e.g. `5CSEMA5F31C6`, `5CEBA4F23C7`).
- **`common/manual_checklists.py`:** Added `de10_standard_manual_cleanup` rev `1`.
- **`tests/test_m25_de10_standard.py` & `tests/test_de10_multiboard_readiness.py`:** Mocked offline tests covering registration, capabilities, `.sof`/`.rbf`/flash refusal, command builder & `@` injection guards, 4-board USB-Blaster II discovery & ambiguity/collision fail-closed behavior, passive mode, cable derivation, per-board lock concurrency, concurrent reservations, job isolation, recovery isolation, and legacy MDP `central.db` migration idempotency.

## 3. Multi-Board Addressing Plan (4 Identical DE10-Standard Boards)

- Slot IDs: `de10_standard_01` through `de10_standard_04` (template via `build_de10_standard_slot_definitions()`, `configuration_profile="de10_standard_jtag_sram"`).
- Because all 4 boards share `09fb:6810`/`09fb:6010`, never address by VID:PID or bare `"DE-SoC"`.
- Pin each slot in `physical_slots` / `slots.json` with a unique USB serial (if present) or stable physical PCI/USB port path (`usb_path`). `derive_quartus_cable_selector()` maps verified Linux bus + `usb_path` into `DE-SoC [<bus>-<port_chain>]` (e.g. `DE-SoC [1-5.1]`), or uses an explicit validated cable selector from `jtagconfig`.
- Any 0-match, >1-match, duplicate serial, or duplicate `usb_path` condition fails closed (`usb_mismatch` / `ambiguous_usb_device` / `duplicate_serial` / `duplicate_usb_path`).
- Unserialized fallback slots never steal a device reporting a non-empty USB serial (`unregistered_serial`).

## 4. Exact Connections & Prerequisites for the First Supervised DE10 Test

1. **Power:** Connect the official **12V DC** center-positive barrel power supply to the DE10-Standard (leave power switch **OFF** while wiring).
2. **Programming cable:** Connect a data-capable **micro-USB cable** from the Gateway PC USB port to **`J13` (USB-Blaster II)** on **one isolated DE10-Standard board only** (keep the other 3 DE10 boards unplugged for Test #1).
3. **Do NOT connect (Test #1):** Do not modify HPS microSD card, do not connect HPS USB-UART until needed for read-only observation, do not load `.pof`/`.jic` files, and do not touch `EPCS128`.
4. **Physical switch verification (read-only visual check):**
   - Record physical board label (`DE10-01`).
   - Record `SW10` `MSEL[4:0]` exact 6-position dip-switch setting (confirm `10010` AS or `01010` FPPx32; do not change while powered).
5. **Gateway PC prerequisites:**
   - Install udev rules allowing non-root access to `09fb:6810` and `09fb:6010`.
   - Confirm `quartus_pgm` and `jtagconfig` versions (or `openFPGALoader --list-cables` if testing `.rbf`).
   - Turn power **ON** and run read-only `lsusb`, `udevadm info`, and `jtagconfig` first (confirming `@1 SOCVHPS 4BA00477` and `@2 5CSXFC6D6 02D020DD`) **before** authorizing any `.sof @2` volatile SRAM test.
6. **Rollback:** Because volatile `.sof @2` SRAM programming does not alter `EPCS128` or HPS microSD, power-cycling the board returns it cleanly to its factory boot image.
