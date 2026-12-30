# M18 Milestone Report: Pactron / Lattice iCE40UP5K-MDP-EVN Integration

**Date:** 2026-12-29
**Board ID:** `lattice_ice40up5k_mdp` (dynamic multi-board slots `_slot2`, `_slot3`, ...)
**Hardware:** Pactron `305-PD-17-0802` / Lattice `iCE40UP5K-MDP-EVN REV D` (`4118 003`)
**Local Commit:** `6207e52981092e775c2550287a99ab7252bce073` on branch `feature/m18-lattice-ice40up5k-mdp` (based on `github-main` `953e013`; **not pushed, not merged into local `main` `37e6231`**)
**SPI Flash Safety:** Zero writes or erases performed on `U37` (`M25P80`). Every physical load used volatile CRAM (`iceprog -S`).

---

## 1. Executive Summary

Milestone M18 integrates the **Pactron 305-PD-17-0802 / Lattice iCE40UP5K-MDP-EVN Rev D** development board into FPGA Nexus alongside Xilinx PYNQ-Z2, Lattice ECP5-5G Versa, and Vicharak Shrike-lite. The board is discovered over USB (`0403:6010`, `FTDI / Dual_RS232-HS`, no `iSerial`) using physical `usb_path` pinning, validates `.bin` bitstreams with a dedicated `lattice_ice40up5k_bin` validator, and programs volatile CRAM only via `iceprog -S` on FT2232H Channel A without detaching `ftdi_sio` during idle scans.

Three physical demonstrations were run on live hardware:
1. **`U3` discrete LEDs (`D7` Red / `D2` Green)** alternating `1 Hz` blink (`Phase E`): **physically confirmed** (`D12` `DONE_C` ON and `D7`/`D2` alternating).
2. **`U3` onboard RGB LED (`D13`)** Morse **SOS** across **3 attached MDP boards** (`001:087`, `001:088`, `001:089`): **started blinking** once `J26` pins `3–4` (`VCC3V3HP` to `RGB_Anode`) were shorted.
3. **`U1` 1.54" `240×240` MIPI DSI LCD (`LH154Q01`)** **`HELLO WORLD`** test (`u1_dsi_hello.bin`, pure LPDT `3.375 Mbps`): **physically verified** on `001:102` (`rc=0`, `287.09 ms`) — user confirmed `HELLO WORLD` rendered cleanly with the expected colors and orientation.

---

## 2. Hardware Identification & Key Schematic Findings

Cross-checked against the official Lattice `iCE40UP5K-MDP-EVN` User Guide (`FPGA-EB-02007 v1.2`) and Rev C/D schematics (`iCE40UP5K_MDP_Schematic.pdf`) plus direct PCB photographs:

| Item | Verified Finding |
|---|---|
| Board Revision | `iCE40UP5K-MDP-EVN REV D Made in USA Copyright © 2017` (`4118 003`) |
| FPGAs Installed | **4× `iCE40UP5K-UWG30`** (`uwg30`, **not** SG48): `U1` Display, `U2` Audio, `U3` Sensor/RGB, `U4` Camera |
| System Clock | **`27.000 MHz`** oscillator `U14` (`ASFLMB-27.000MHZ-LC-T`) routed via `J23` pins `2–3` to ball `B3` (`Y1` 12 MHz is only for `FT2232H`) |
| USB Bridge | FTDI `FT2232H`, VID:PID `0403:6010`, `FTDI` / `Dual_RS232-HS`, **no `iSerial`** (disambiguated by physical `usb_path`) |
| Flash Device | Single `U37` (**Micron `M25P80`, 8 Mb**, per `FPGA-EB-02007-1.2` p. 5) muxed via `U41`/`U42` (`SW5`), physically isolated when `J28` is open |
| `J19` Silkscreen Trap | PCB silkscreen confirms `|| PROG FLASH`, `== PROG iCE` (UG p. 19 was a typo). Horizontal `J19` + open `J28` is direct volatile CRAM mode |
| `CDONE` Caveat | `J26` pins `7–8` (`CDONE_C` ↔ `CDONE`) are open in default state, so `iceprog` prints `cdone: high` even during `reset..`. Always check `D12` (`U3`) or `D1` (`U1`) physically |
| `D13` Power Trap | `D13` pin 1 (`RGB_ANODE`) routes through **`J26` pins `3–4`** (`VCC3V3HP`). `D13` cannot illuminate unless `J26` `3–4` are shorted |

### Verified Jumper Configurations (Schematic-Corrected; UG Table 7.2 Swaps Labels)

*(Note: `FPGA-EB-02007-1.2` Table 7.2 p. 16 mistakenly labels `U1` as `Camera` and `U4` as `Display`. Verified schematics Sheets 2 & 5 and live M18 LCD output confirm **`U1` = Display** and **`U4` = Camera**. `SW5` is horizontally mounted: **`LEFT = OFF`**, **`RIGHT = ON`**.)*

| Control | `U3` CRAM + `D13` RGB LED (Recommended) | `U1` CRAM + `LH154Q01` LCD |
|---|---|---|
| `SW2` | ON (UP) | ON (UP) |
| `SW5 (2, 1)` | `ON [RIGHT], OFF [LEFT]` | `OFF [LEFT], OFF [LEFT]` |
| `SW9 (1–6)` | All OFF (DOWN; BLE isolated) | All OFF (DOWN; BLE isolated) |
| `J19` | Horizontal (`== PROG iCE`) | Horizontal (`== PROG iCE`) |
| `J28` | Open (`U37` flash isolated) | Open (`U37` flash isolated) |
| `J23` | `2–3` (`27.000 MHz` `U14`) | `2–3` (`27.000 MHz` `U14`) |
| `J17` (`U1`) | `9–10` (hold `U1` in reset) | `1–2` (`CRSTb_A`) |
| `J25` (`U2`) | `11–12` (hold `U2` in reset) | `11–12` (hold `U2` in reset) |
| `J26` (`U3`) | `1–2` (`CRSTb_C`) **and** `3–4` (`RGB_Anode`, for `D13` RGB only) | `9–10` (hold `U3` in reset) |
| `J27` (`U4`) | `9–10` (hold `U4` in reset) | `9–10` (hold `U4` in reset) |

*(Note: During the `D13` SOS test, the user confirmed `D13` began blinking with `J17: 1–2`, `J25: 1–2`, `J26: 3–4`, `J27: 1–2`, `J28: open`; `SW5` was not independently re-photographed during that run. To retain reliable `U3` reset on future `iceprog -S` runs after power-cycles, keep `J26: 1–2` shorted alongside `J26: 3–4` when using `D13`, and keep `J17: 9–10`, `J25: 11–12`, `J27: 9–10`.)*

> **M19.4 / M19.6 Cross-Reference Note (2026-12-30):**
> - **`SW5` orientation (rotated 90°):** `1` (top-left) and `2` (bottom-left) mark **`LEFT = OFF`** (toward `U30` BLE antenna); **`RIGHT = ON`** (toward `ON` silkscreen). *(The pre-M18 inspection report's line 15 wording `"SW5-2 (top) ON, SW5-1 (bottom) OFF"` swapped top/bottom labels, though `SW5-2=ON` and `SW5-1=OFF` remain accurate.)*
> - **Manufacturer documentation discrepancies:** `UG p. 19` bullet 1 swaps `J19` Vertical/Horizontal; Schematic Sheet 6 / `Fig A.6` draws `J19` `==`/`||` icons rotated 90° (pin-pair text is right); `UG Table 7.2` (p. 16) swaps `Camera` (`U1`) and `Display` (`U4`) labels; `UG Fig 7.1` (p. 15) writes `"UI"` and labels `J28: 1–2` for Flash on a CRAM diagram.
> - **Three-board follow-up:** See [M19_4_MDP_JUMPER_CONFIGURATION_AUDIT.md](file:///home/sahiln/fpga-nexus/docs/M19_4_MDP_JUMPER_CONFIGURATION_AUDIT.md) for `MDP-01` (`U37 Micron M25P80`, 8 Mb; intended boot target `U3`; `J26 3–4` only needed if a `U3` image drives `D13` RGB; programming disabled), `MDP-02` (operator-reported corrections, pending independent hardware verification), `MDP-03` (historical `U1` Display evidence preserved; pending physical `SW5` LEFT check & USB-port correlation), and remaining software-only notes (`W4`, `W5`, `W7`; electronic jumper sensing unavailable).

---

## 3. Isolated Toolchain (`~/opt/ecp5/`)

No new packages were installed. The existing OSS CAD Suite under `/home/sahiln/opt/ecp5/` already ships the full iCE40 flow:
- `Yosys 0.72+120` (`synth_ice40`)
- `nextpnr-ice40` (`--up5k --package uwg30 --freq 27`)
- `icetime` (`-d up5k -c 27`)
- `icepack` / `icebox_explain`
- `iceprog` (`/home/sahiln/opt/ecp5/bin/iceprog`)

> **Safety reminder:** Never add `~/opt/ecp5/bin` to `PATH`, because its `lsusb` wrapper shadows `/usr/bin/lsusb`. Always invoke iCE40/ECP5 tools by absolute path.

---

## 4. Shared `0403:6010` USB Disambiguation

Three distinct board families now share VID:PID `0403:6010`:

| Board Profile | `vendor_string` | `model_string` | Serial | Disambiguation |
|---|---|---|---|---|
| `pynq_z2` | `Xilinx` | `TUL` | `1234-tul` (shared) | Vendor/model + `usb_path` |
| `lattice_ecp5_versa_01` | `FTDI` | `Lattice_ECP5_5G_VERSA_Board` | Unique (`FT1V7xxx`) | Vendor/model + serial + `usb_path` |
| `lattice_ice40up5k_mdp` | `FTDI` | `Dual_RS232-HS` | None (empty `iSerial`) | Vendor/model + `usb_path` |

Unpinned ambiguous discovery with multiple MDP boards fails closed (`not_ready`, `ambiguous_usb_device`, `iceprog` not executed). `BoardManager.discover_usb_boards()` skips missing or duplicate `usb_path` entries instead of guessing.

---

## 5. FPGA Nexus Software Integration (Commit `6207e52`)

Staged and committed locally on `feature/m18-lattice-ice40up5k-mdp` (based on `github-main` `953e01384476adacb5892b490ae951f31cc4f6f3`; **15 files changed, 883 insertions(+), 30 deletions(-)**):

| File | Summary of Change |
|---|---|
| `common/boards.py` | Added `lattice_ice40up5k_mdp` (`iCE40UP5K-UWG30`, `usb_spi`, `jtag_required=False`, `ice40_iceprog`, `.bin`, `sram` mode). |
| `common/bitstream.py` | Added `parse_ice40_bin_header()`, `validate_ice40_bitstream_file()`, and `BITSTREAM_VALIDATORS["lattice_ice40up5k_bin"]` (100–120 KB bounds, `0x7EAA997E` sync, `0x5100` CRAM header, `0x010600` wakeup trailer, rejects ForgeFPGA/ECP5/Xilinx, SHA-256 check, `allowed_extensions` forwarding). |
| `gateway/hardware/detector.py` | Added `DEFAULT_ICEPROG_PATH`, `find_iceprog_executable()`, `build_iceprog_device_arg()` (validated `d:BBB/DDD` or `s:0x0403:0x6010:<serial>`), and `usb_spi` branch in `scan_hardware()` (skips `openFPGALoader`, leaves `ftdi_sio` bound on idle scan, fails closed on ambiguity). |
| `gateway/services/programmer.py` | Added `build_iceprog_command()` (enforces `-S` volatile CRAM only), `Ice40IceprogAdapter`, `_ICE40_ADAPTER`, and `_verification_scope_for_profile()` so job metadata accurately identifies `iceprog -S`, `mpremote`/`shrike.flash()`, or `openFPGALoader`. |
| `gateway/services/board_manager.py` | Added `usb_spi`-specific status reasons (`available`, missing programmer, unplugged). |
| `server/db.py` | Added `usb_spi` offline status string. |
| `web/static/js/admin.js` | Displays `SPI` probe badge for `transport === "usb_spi"` (`REPL` for `usb_cdc`, `JTAG` otherwise). |
| `web/index.html` | Bumped static asset cache-bust query strings from `20261226.4` to `20261229.1`. |
| `projects/ice40up5k_mdp_blink/*` | Added verified `u3_led_blink.v`, `u3_mdp.pcf`, and `u3_led_blink.bin` (`104,090` B). |
| `tests/test_m18_lattice_ice40up5k_mdp.py` | 8 tests covering profile isolation, `0403:6010` disambiguation, validator cross-format/truncation/SHA-256 guards, `iceprog` command/injection guards, `usb_spi` scan skipping `openFPGALoader`, adapter success/exit-code/timeout propagation, `verification_scope`, and ambiguous multiple-MDP fail-closed handling. |
| `tests/test_m3_programmer.py`, `test_m6_gateway_server.py`, `test_step_e_usb_inventory_and_tls.py` | Updated hardcoded board allowlist assertions to include `lattice_ice40up5k_mdp`. |

---

## 6. Hardware Verification Log (Volatile CRAM Only)

| Test / Demo | Target & Pins | Build Stats & SHA-256 | Programming Result | Verification Level |
|---|---|---|---|---|
| Phase D read-only probe | `001:079` (`FT2232H` Ch. A) | `iceprog -d d:001/079 -t` | `rc=0`, `flash ID: 0xFF 0xFF 0xFF 0xFF` (`U37` isolated) | Physical probe |
| Phase E `U3` LED blink (`u3_led_blink.bin`) | `U3`: `clk=B3`, `D7=B1`, `D2=F2` (open-drain `1 Hz`) | `38/5280` LC, `75.13 MHz` / `74.79 MHz`, `104,090` B, `bc93f851...83b963e` | `iceprog -S`, `rc=0` | **Physically verified** (`D12` ON, `D7`/`D2` blinking) |
| `U3` `D13` RGB SOS v1 (`u3_d13_sos.bin`) | `U3`: `clk=B3`, `R=B5` (`6 mA` half), `G=A5`, `B=C5` | `46/5280` LC, `SB_RGBA_DRV 1/1`, `75.13 MHz`, `104,090` B, `96de9b64...786730f1` | `rc=0` (`001:084–086`, ~`297 ms` each) | Programmed (`J26: 3–4` was open) |
| `U3` `D13` RGB SOS v2 (`u3_d13_sos_v2.bin`) | `U3`: `clk=B3`, `R=B5`, `G=A5`, `B=C5` (White, `8 mA` full) | `46/5280` LC, `SB_RGBA_DRV 1/1`, `73.65 MHz` / `71.06 MHz`, `104,090` B, `5459d1d4...27bdfa` | `rc=0` (`001:087–089`, `296–298 ms` each) | **Physically blinking** after `J26: 3–4` shorted |
| `U1` MIPI DSI `HELLO WORLD` (`u1_dsi_hello.bin`) | `U1`: `clk=B3`; LP `E4/D5/F5/E5`; HS `C3/F4/B1/F2` (Hi-Z) | `667/5280` LC (`12%`), `37.91 MHz` / `36.43 MHz`, `104,090` B, `e3643035...12a0c7d` | `rc=0` (`001:102`, `287.09 ms`) | **Physically verified** (`HELLO WORLD`, colors & orientation confirmed) |

### MIPI DSI LPDT Implementation Note (`u1_dsi_hello.v`)
- Pure Low-Power Data Transmission (`LPDT`, escape command `0x87`, `T_lpx = 4` clocks = `148.1 ns` ≈ `3.375 Mbps`).
- Bit-serial CRC-16-CCITT (`0x8408` reflected, init `0xFFFF`, verified against `"123456789"` → `0x6F91`) and 24-bit Hamming ECC (`24/24` unique single-bit syndromes).
- Sends `SWRESET` (`0x01`), `SLPOUT` (`0x11`), `COLMOD=0x77` (RGB888), `MADCTL=0x00`, `CASET`/`RASET` (`0..239`), `NORON` (`0x13`), `DISPON` (`0x29`), and 240 rows (`0x2C`/`0x3C`) with 2-stage pipelined `5×7` scaled (`6×`) font rendering.

---

## 7. Automated Test Results (`/usr/bin/python3`)

- **`tests.test_m18_lattice_ice40up5k_mdp`:** `8/8 OK` (`0.011 s`)
- **Core regression suite (12 modules: `m17`, `m16`, `m3`–`m9`, `board_availability_detection`, `new_arch_gateway_hardening`, `step_e_usb_inventory_and_tls`):** `82/82 OK` (`17.956 s`)
- **Additional web/API regression suite (5 modules: `m11_m12_web_api`, `new_arch_step_c_api`, `portal_rbac_and_admin`, `project_bitstream_library`, `ui_refinements_and_local_gw`):** `31/31 OK` (`22.552 s`)
- **Total passing across 18 modules:** **`121/121 OK`**
- **Isolated `tests.test_step_e3a_tls_validation` (untouched):** `5 tests, FAILED (errors=1)` — pre-existing Python 3.14 / OpenSSL 3.5+ `Missing Authority Key Identifier` error in `test_fullchain_accepted_and_missing_intermediate_rejected`.

---

## 8. Preserved State & Remaining Open Items

- **Preserved:** local `main` (`37e62316eecd6f14f62c0c4790e4b21f48ba6a47`), `github-main` / `origin/main` (`953e01384476adacb5892b490ae951f31cc4f6f3`), runtime databases (`data/gateway.db`, `data/server/central.db`), `pre_m18_checkpoint/` backups, historical documentation, and `tests/test_step_e3a_tls_validation.py`.
- **Open / Pending:**
  1. Browser-dispatched end-to-end programming test for `lattice_ice40up5k_mdp` (live runs in this report used `FPGAProgrammer` + `data/locks/` directly).
  2. Optional confirmation to amend the local commit author (`FPGA Nexus Local <local@fpga-nexus.invalid>`) and push `feature/m18-lattice-ice40up5k-mdp` to GitHub.
  3. Optional copy of the `D13` SOS (`m18_d13_sos/`) and `U1` `HELLO WORLD` (`m18_u1_hello/`) scratch designs into `projects/` if you want them tracked in the repository.
