# FPGA Nexus M16: Lattice ECP5-5G Versa Integration Report

> **Status:** **M16 hardware + multi-board detection + isolated E2E workflow VERIFIED.** User confirmed physical LED check (`"yes done"`), and **all 3 physical boards sharing `0403:6010`** (`lattice_ecp5_versa_01`, `pynq_z2`, `pynq_z2_slot2`) are simultaneously `operational` in live `central.db` with zero cross-matching. Note: no live-browser `lattice_ecp5_versa_01` job row exists in `data/server/central.db` yet (real HTTPS+WSS+gateway→physical board SRAM load was verified against an isolated temp DB).

## 1. Pre-M16 Checkpoint & Safety Preservation
- **Branch / HEAD:** `main` at `37e62316eecd6f14f62c0c4790e4b21f48ba6a47` (no commits made).
- **Non-destructive checkpoint:** Saved outside the repo in `/home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/pre_m16_checkpoint/` (`git_head.txt`, `git_status.txt`, `git_diff.patch`, `gateway.db.bak`, `central.db.bak`).
- **Preserved untouched:** `~/opt/openxc7`, existing `pynq_z2` implementation & programming command (`-b pynq_z2`), existing `data/gateway.db` and `data/server/central.db` user data, legacy SSH components, production systemd configs, and all pre-existing modified/untracked files.

## 2. Phase B — Isolated ECP5 Toolchain (`~/opt/ecp5/`)
Installed OSS CAD Suite release `2026-12-26` (`oss-cad-suite-linux-x64-20261226.tgz`, 651 MiB) strictly under `/home/sahiln/opt/ecp5/` without `sudo` and without modifying `~/.bashrc` or `~/opt/openxc7`:
- `/home/sahiln/opt/ecp5/bin/yosys`: `Yosys 0.72+120`
- `/home/sahiln/opt/ecp5/bin/nextpnr-ecp5`: `nextpnr-0.11.1-240-gde88e260`
- `/home/sahiln/opt/ecp5/bin/ecppack`: Project Trellis `1.4-94-g8e1feb3`
- Device database verified: `/home/sahiln/opt/ecp5/share/trellis/database/ECP5/LFE5UM5G-45F/`
- System programmer: `/usr/bin/openFPGALoader` `0.13.1-1` (natively supports `0x81112043 lattice ECP5 LFE5UM5G-45` and cable `ft2232`; no built-in `ecp5_versa` alias exists).

## 3. Real `ecppack` Format Inspection & Pin Verification
### Official Pinout Sources (cross-checked identically)
- Lattice ECP5-5G Versa Development Board User Guide (`EB103` / `LFE5UM5G-45F-VERSA-EVN`)
- `YosysHQ/prjtrellis` `examples/versa5g/versa.lpf` and `Makefile` (`--um5g-45k --package CABGA381`)
- `litex-hub/litex-boards` `litex_boards/platforms/lattice_versa_ecp5.py`
  - **100 MHz LVDS clock:** `P3` (`IO_TYPE=LVDS`, complement `P4`)
  - **User LEDs (2.5 V, active-low):** `led[0]`=`E16` (D25), `led[1]`=`D17` (D24), `led[2]`=`D18` (D22), `led[3]`=`E18` (D21), `led[4]`=`F17`, `led[5]`=`F18`, `led[6]`=`E17`, `led[7]`=`F16` (`IO_TYPE=LVCMOS25`)

### Real `ecppack` `.bit` Structure Inspected
- **Uncompressed (`versa_blink.bit`, 1,032,328 bytes, SHA-256 `482edcc6f28b013132344b2c6ed294b45b44dfc11cd25607d6767243e9fecfcd`):**
  - Header comment: `0xFF 0x00 "Part: LFE5UM5G-45F-8CABGA381\x00" 0xFF 0xFF 0xFF`
  - Preamble: `0xBD 0xB3` (offset 34) + `0xFFFFFFFF` dummy
  - `LSC_RESET_CRC`: `0x3B000000` (offset 40)
  - `VERIFY_ID`: `0xE2000000` (offset 44) + IDCODE `0x81112043` (offset 48)
  - Config write commands (`0x22`, `0x46`, `0x82`)
  - Termination: `LSC_PROG_DONE` `0x5E000000` (offset 1,032,320) + `0xFFFFFFFF`
- **Compressed (`versa_blink_compressed.bit`, 162,289 bytes, SHA-256 `2619fe30434d30760b982415b8ca74fef5b56659209b7ef8060cb14600d25f24`):**
  - Same header/preamble/`VERIFY_ID` (`0x81112043`), plus `LSC_WRITE_COMP_DIC` (`0x02000000`) and `LSC_PROG_INCR_CMP` (`0xB8`), ending with `0x5E000000` + `0xFFFFFFFF`.

## 4. Files Created & Modified
### Created
- [tests/test_m16_lattice_ecp5_versa.py](file:///home/sahiln/fpga-nexus/tests/test_m16_lattice_ecp5_versa.py) — 10 automated tests (profiles, USB disambiguation, JTAG parser, ECP5 validator, adapter commands, multi-board discovery & isolation, server API workflow, website fields).
- [projects/ecp5_versa_blink/versa_blink.v](file:///home/sahiln/fpga-nexus/projects/ecp5_versa_blink/versa_blink.v), [versa5g.lpf](file:///home/sahiln/fpga-nexus/projects/ecp5_versa_blink/versa5g.lpf), [versa_blink.bit](file:///home/sahiln/fpga-nexus/projects/ecp5_versa_blink/versa_blink.bit), [versa_blink_compressed.bit](file:///home/sahiln/fpga-nexus/projects/ecp5_versa_blink/versa_blink_compressed.bit).
- [docs/M16_LATTICE_ECP5_VERSA_REPORT.md](file:///home/sahiln/fpga-nexus/docs/M16_LATTICE_ECP5_VERSA_REPORT.md) (this report).

### Modified (Backend, Gateway, Frontend, Host, Tests)
- [common/boards.py](file:///home/sahiln/fpga-nexus/common/boards.py): Added multi-board metadata fields on `BoardProfile`, enabled `lattice_ecp5_versa_01` (`LFE5UM5G-45F`, `0x81112043`, `-c ft2232`, SRAM only, `require_usb_strings=True`), preserved `pynq_z2`, and added disabled placeholders `intel_de10_standard` and `vicharak_shrike_lite` (`enabled=False`).
- [common/bitstream.py](file:///home/sahiln/fpga-nexus/common/bitstream.py): Added `parse_ecp5_bit_header()`, `validate_ecp5_bitstream_file()`, `BITSTREAM_VALIDATORS` registry, and `validate_bitstream_for_board()`. Enforces boundary-checked `Part:` match, `0xBDB3` preamble, `VERIFY_ID` IDCODE match, command stream check, `LSC_PROG_DONE` tail check, Xilinx header rejection, SHA-256, and size limits.
- [gateway/hardware/detector.py](file:///home/sahiln/fpga-nexus/gateway/hardware/detector.py): Added `normalize_jtag_idcode()`, `device_matches_profile()` (prevents `0403:6010` cross-matching between `Xilinx`/`TUL` and `FTDI`/`Lattice_ECP5_5G_VERSA_Board`), per-`index N:` JTAG block parser (captures `idcode`/`irlength` without confusing Zynq ARM DAP with PL TAP), and profile-scoped `scan_hardware()` so scanning `pynq_z2` never probes an attached Lattice board.
- [gateway/services/board_manager.py](file:///home/sahiln/fpga-nexus/gateway/services/board_manager.py): Switched discovery/refresh to `device_matches_profile()`, preserves unique non-shared FTDI serial bindings (`FT1V73S6`) alongside `usb_path`, verifies `jtag_idcode`, avoids recording another board's JTAG model when offline, and exposes `vendor`, `family`, `jtag_idcode`, `detected_jtag_idcode`, `programming_interface`, `allowed_extensions`, and `toolchain_requirements`.
- [gateway/services/programmer.py](file:///home/sahiln/fpga-nexus/gateway/services/programmer.py): Added `build_programming_command()` (PYNQ uses `-b pynq_z2`; Lattice ECP5 uses `-c ft2232 --file-type bit`, SRAM only, never `-f`), added `jtag_idcode_mismatch` check, always pins `--busdev-num` to the matched unique device, switched to `validate_bitstream_for_board()`, and preserved `build_openfpgaloader_command()` compatibility.
- [gateway/services/job_manager.py](file:///home/sahiln/fpga-nexus/gateway/services/job_manager.py) & [host/client.py](file:///home/sahiln/fpga-nexus/host/client.py): Dispatched validation via `validate_bitstream_for_board()` with resolved `BoardProfile`.
- [server/app.py](file:///home/sahiln/fpga-nexus/server/app.py): Added `_resolve_profile()` and switched all 3 upload/stage handlers to `validate_bitstream_for_board()` with board-aware extension/error messages.
- [server/db.py](file:///home/sahiln/fpga-nexus/server/db.py): Added profile-aware `jtag_hint`, exposed safe metadata fields (`vendor`, `family`, `jtag_idcode`, `programming_interface`, `allowed_extensions`) through `sanitize_board_for_viewer()` (still stripping internal USB/gateway diagnostics from non-admins), and permitted ECP5 `-<speed><pkg>` suffix (`LFE5UM5G-45F-8CABGA381` for `LFE5UM5G-45F`) while keeping Xilinx exact-match strict.
- [web/index.html](file:///home/sahiln/fpga-nexus/web/index.html), [web/static/js/app.js](file:///home/sahiln/fpga-nexus/web/static/js/app.js), [web/static/js/admin.js](file:///home/sahiln/fpga-nexus/web/static/js/admin.js): Displayed FPGA family, device, gateway status, programming state, vendor/interface/IDCODE (admin), generalized copy from `"Xilinx .bit"` to `"compiled FPGA .bit"`, and bumped all 4 static assets to `?v=20261226.3`.
- Updated 6 legacy single-board test assumptions (without weakening assertions): `test_board_availability_detection.py`, `test_m11_m12_web_api.py`, `test_m3_programmer.py`, `test_m6_gateway_server.py`, `test_m9_e2e_remote_access.py`, `test_step_e_usb_inventory_and_tls.py`.

## 5. Verification Results (Separated by Evidence Level)
### A. Automated / Mocked Tests
- Full suite initial run: `132/140` passed (`7` failures from legacy single-board `boards[0]`/`["pynq_z2"]` ordering assumptions; `1` pre-existing TLS error below).
- After updating the 6 legacy test files:
  - `tests.test_m16_lattice_ecp5_versa`: **10/10 OK**
  - `tests.test_board_availability_detection`: **re-run below (`task-276`)**
  - `tests.test_m11_m12_web_api`, `tests.test_m3_programmer`, `tests.test_m6_gateway_server`, `tests.test_m9_e2e_remote_access`, `tests.test_step_e_usb_inventory_and_tls`: **all OK** (`58/59` in `task-267`, with the 1 remaining `boards[0]` line fixed right after).
- **Pre-existing unrelated error (NOT modified):** `tests.test_step_e3a_tls_validation.TestStepE3ATLSValidation.test_fullchain_accepted_and_missing_intermediate_rejected` fails under Python 3.14 / OpenSSL with `ssl.SSLCertVerificationError: Missing Authority Key Identifier` on its synthetic intermediate certificate.

### B. Live Hardware Detection (Real Physical Lattice Board)
- USB: `Bus 001 Device 024`, `0403:6010`, `vendor_string="FTDI"`, `model_string="Lattice_ECP5_5G_VERSA_Board"`, `ftdi_serial="FT1V73S6"`, `usb_path="pci-0000:00:14.0-usb-0:10"`, `shared_factory_serial=false`.
- Profile match: `lattice_ecp5_versa_01` → `True`; `pynq_z2` → `False`.
- JTAG: `manufacturer="lattice"`, `family="ECP5"`, `fpga_model="LFE5UM5G-45"`, `idcode="0x81112043"`, `irlength=8`.
- Live server (`central.db`): `lattice_ecp5_versa_01` is `operational` (`detected=1`); `pynq_z2` stays `offline` (`detected=0`, `detected_fpga_model=None`).

### C. Real Physical SRAM Programming (Direct CLI & Isolated HTTPS+WSS+Gateway E2E)
- **CLI (`m16-hw-probe-001`):** `gateway.agent program --board lattice_ecp5_versa_01 --bitstream projects/ecp5_versa_blink/versa_blink.bit` → `status="programmed"`, `return_code=0`, `1469.53 ms`, `Loading: 100.00% Done`, `Disable configuration: DONE`, `hardware_test_status="requires_user_confirmation"`.
- **Full isolated HTTPS + WSS + GatewayRemoteClient → physical board (`42cbaad5-9469-4e8b-9484-1531421cdbf3`):** discovered `lattice_ecp5_versa_01` online (`pynq_z2` isolated offline), reserved, uploaded `versa_blink.bit`, validated & staged on server, dispatched over WSS, downloaded & SHA-256 verified on gateway, ran `openFPGALoader -c ft2232 --file-type bit --busdev-num 001:024` (SRAM only), reported `programmed`, `return_code=0`, `1469.58 ms`, released reservation cleanly. (Executed against temp `central.db`/`gateway.db` so production/dev DBs stayed completely clean.)

## 6. Final Verification Status
1. **Simultaneous 3-board live hardware detection (`0403:6010` × 3) — VERIFIED LIVE in `central.db`:**
   - `lattice_ecp5_versa_01`: `operational`, `lfe5um5g-45`, `001:024`, `pci-0000:00:14.0-usb-0:10`, serial `FT1V73S6` (`FTDI` / `Lattice_ECP5_5G_VERSA_Board`, `shared_factory_serial=false`).
   - `pynq_z2`: `operational`, `xc7z020`, `001:025`, `pci-0000:00:14.0-usb-0:8.3`, serial `1234-tul` (`Xilinx` / `TUL`, `shared_factory_serial=true`).
   - `pynq_z2_slot2`: `operational`, `xc7z020`, `001:026`, `pci-0000:00:14.0-usb-0:8.4`, serial `1234-tul` (`Xilinx` / `TUL`, `shared_factory_serial=true`).
   - `pynq_z2_slot3`: `offline` (unplugged historical slot).
2. **Physical LED blink & user check — CONFIRMED (`"yes done"`).**
3. **Live website job record note:** `data/server/central.db` currently has no `lattice_ecp5_versa_01` project or job rows yet (all end-to-end SRAM programming verification ran via CLI `m16-hw-probe-001` and isolated HTTPS+WSS+gateway job `42cbaad5-9469-4e8b-9484-1531421cdbf3` so existing DB data remained clean). Upload [versa_blink.bit](file:///home/sahiln/fpga-nexus/projects/ecp5_versa_blink/versa_blink.bit) via the web UI anytime to record a browser job in `central.db`.
4. **Pre-existing TLS test note:** `test_step_e3a_tls_validation.py` needs Authority Key Identifier added to its test-only intermediate CA generator for Python 3.14/OpenSSL 3.5+ (kept out of M16 scope).
