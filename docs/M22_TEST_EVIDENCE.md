# M22 Test Evidence Log

**Policy:** Clearly separate **historical** evidence (M18–M21) from **newly executed M22** tests. Never present historical results as newly run M22 tests.

---

## 1. Newly Executed M22 Evidence

### M22.1 / M22.2 Read-Only Checks (2026-12-30, 21:49 IST)
- **Mode:** Read-only (no unit tests executed in M22.1/M22.2; zero files in code/tests modified).
- **Commands executed & verified results:**
  - `git branch -vv` / `git log -n 3 --oneline origin/main`: `origin/main` = `github-main` = `fb31d57`; local `main` = `37e6231` (152 status entries).
  - Tool audit: `ftdi_eeprom` missing; `libftdi1-2` / `libftdi1-dev` / `libftdi1-doc` `1.6~rc1-1build1`, `gcc`, `pkg-config`, `/usr/bin/lsusb` present.
  - `sha256sum scratch/mdp_eeprom_backups/*.bin`:
    - `mdp-01_orig_eeprom.bin`: `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546` (`256` B, all-`0xFF`, matches `mdp-01_orig_state.json`).
    - `mdp-01_preview_MDP01SPI.bin`: `f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307` (`256` B, checksum `0x3723`, matches `mdp-01_orig_state.json`).
  - Live `/usr/bin/lsusb -d 0403:` + sysfs read:
    - `1-10.1`: `001:006`, `0403:6010`, `FTDI` / `Dual RS232-HS`, `ser='<absent>'`
    - `1-8.1`: `001:007`, `0403:6010`, `FTDI` / `Dual RS232-HS`, `ser='<absent>'`
    - `1-8.3`: `001:010`, `0403:6010`, `FTDI` / `Dual RS232-HS`, `ser='<absent>'`

### M22 Continuation: Phase 4 Tests + Bugfix & Phase P1 Backups (`MDP-02`, `MDP-03`) (2026-12-30, 21:52–21:53 IST)

- **Code changes (software-only, uncommitted):**
  - `tests/test_m19_mdp_slot_registry.py` (`+184` lines): added `test_m22_simultaneous_swap_of_two_serialized_boards`, `test_m22_conflicting_ftdi_serial_and_usb_path_mappings`, and `test_m22_mdp01_remains_disabled_with_unique_serial`.
  - `gateway/services/programmer.py` (`+4` lines): fixed real bug caught by `test_m22_conflicting_ftdi_serial_and_usb_path_mappings` — explicit `request.usb_path` overrides are now enforced in `_check_hardware_compatibility()` and step 6 even when a slot carries `ftdi_serial` (`usb_mismatch` on conflict), while normal port-independent serial-first moves stay unaffected (`sel_usb_path` is `None` when `request.usb_path is None`).
- **Initial test run (before bugfix):** `23 pass / 1 FAIL` (`test_m22_conflicting_ftdi_serial_and_usb_path_mappings`: expected `'failed'`, got `'programmed'`).
- **Post-fix test run (`/usr/bin/python3 -m unittest`):**
  - Targeted (`test_m19_mdp_slot_registry` `16` + `test_m18_lattice_ice40up5k_mdp` `8`): **`Ran 24 tests in 1.983s — OK`**.
  - Broader regression (23 modules: `m17`, `m16`, `m3`–`m9`, `board_availability_detection`, `new_arch_gateway_hardening`, `step_e_usb_inventory_and_tls`, `m11_m12_web_api`, `new_arch_step_c_api`, `portal_rbac_and_admin`, `project_bitstream_library`, `ui_refinements_and_local_gw`, `security_audit_hardening`, `security_sqli_hardening`, `step_e3b_tls_hardening`, `step_e_bitstream_retention`, `step_e_runtime_config`, `step_e_token_management`): **`Ran 141 tests in 51.738s — OK`**.
  - **Combined passing total:** **`165/165 OK`** (`0` failures, `0` errors).
- **Phase P1 read-only EEPROM backup runs (`scratch/ftdi_eeprom_mgr/mdp_eeprom_ro_dump`):**
  - `gcc -O2 -Wall -Wextra mdp_eeprom_ro_dump.c $(pkg-config --cflags --libs libftdi1) -o mdp_eeprom_ro_dump` → `COMPILED_OK` (zero warnings).
  - Precheck: `MDP-01(1-8.3)=001:010`, `MDP-02(1-8.1)=001:007`, `MDP-03(1-10.1)=001:006`.
  - `mdp_eeprom_ro_dump 1 7 .../mdp-02_orig_eeprom.bin` → `DUMP_OK bus=001 dev=007 bytes=256 all_ff=1 all_00=0 stored_ck=0xffff calc_ck=0xaaaa` (`0600`, SHA-256 `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`).
  - `mdp_eeprom_ro_dump 1 6 .../mdp-03_orig_eeprom.bin` → `DUMP_OK bus=001 dev=006 bytes=256 all_ff=1 all_00=0 stored_ck=0xffff calc_ck=0xaaaa` (`0600`, SHA-256 `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`).
  - Offline Python decode verified both originals untouched (`SHA-256` re-checked), generated `_orig_decode.txt`, `_orig_eeprom.sha256`, and `_orig_state.json` (`0600`).
  - Post-check: `ftdi_sio` auto-reattached on `ttyUSB0` (`1-10.1:1.0`) and `ttyUSB2` (`1-8.1:1.0`); `MDP-01` (`ttyUSB4`/`ttyUSB5`) untouched; `lsusb -v` unchanged on `001:006` and `001:007` (`iSerial 0`, `0403:6010`, `7.00`, `FTDI` / `Dual RS232-HS`, `500mA`).

---

## 2. Historical Software Test Coverage (Preserved Reference — NOT Re-Run in M22)

*Source: M21 (`docs/M21_MDP_BROWSER_PROGRAMMING_REPORT.md`) and GitHub push `fb31d57` (`2026-12-30`).*

- **M21 full regression suite (25 modules, working tree):** **`162/162 OK`** (`53.682 s`).
- **Pre-push clean worktree (`gh_m18_wt`, `fb31d57`):** **`45/45 OK`** (`10.812 s` across `m19`, `m18`, `m16`, `m17`, `portal_rbac_and_admin`).
- **Pre-existing isolated TLS test (untouched):** `tests.test_step_e3a_tls_validation` → **`4 pass / 1 error`** (`Missing Authority Key Identifier`, Python 3.14 / OpenSSL 3.5+).

### Existing M19/M21 Serial-First Coverage vs. M22 Phase 4 Gaps

| Scenario | Covered Already? | Test Location |
|---|---|---|
| Serial-first matching & board moved to new USB port | YES (historical) | `tests/test_m19_mdp_slot_registry.py:161` (`test_serial_first_follows_board_across_changed_usb_ports`) |
| USB-path fallback & no stealing of serialized device | YES (historical) | `tests/test_m19_mdp_slot_registry.py:220` (`test_usb_path_fallback_port_change_and_no_serial_stealing`) |
| Missing serial / empty registry / no enumeration guessing | YES (historical) | `tests/test_m19_mdp_slot_registry.py:510` |
| Duplicate serial / ambiguous fail-closed | YES (historical) | `tests/test_m19_mdp_slot_registry.py:146,252` |
| Disabled `mdp-01` hidden from unassigned & blocked | YES (historical) | `tests/test_m19_mdp_slot_registry.py:854` (`test_m21_*`) |
| **Two serialized boards swapped simultaneously across ports** | **PASS (M22 Phase 4)** | `tests/test_m19_mdp_slot_registry.py` (`test_m22_simultaneous_swap_of_two_serialized_boards`) |
| **Conflicting `ftdi_serial` vs. `usb_path` mappings** | **PASS (M22 Phase 4 — bug fixed)** | `tests/test_m19_mdp_slot_registry.py` (`test_m22_conflicting_ftdi_serial_and_usb_path_mappings`) |
| **Disabled `mdp-01` with unique `MDP01SPI` serial stays non-programmable** | **PASS (M22 Phase 4)** | `tests/test_m19_mdp_slot_registry.py` (`test_m22_mdp01_remains_disabled_with_unique_serial`) |

---

## 3. Historical Physical Hardware Tests (NOT Re-Run in M22)

- **M20 direct `iceprog -S`:** 3/3 passed (`MDP-02` `u3_led_blink.bin`, `MDP-02` `u3_d13_sos_v2.bin`, `MDP-03` `u1_dsi_hello.bin`; `MDP-01` excluded).
- **M21 browser-dispatched:** 3/3 passed (`460691ca...`, `cee53f65...`, `6f07c9c2...`; `mdp-01` `0` jobs).
- **M22 physical EEPROM / port-swap tests:** **NOT RUN** (blocked at Phase 5 EEPROM programming gate).

### M22.3 Read-Only Method Investigation Evidence (2026-12-30, 22:02 IST)
- Checked `/usr/include/libftdi1/ftdi.h`: confirmed `ftdi_read_eeprom`, `ftdi_write_eeprom`, `ftdi_erase_eeprom`, `ftdi_read_eeprom_location`, `ftdi_write_eeprom_location`, `ftdi_eeprom_initdefaults`, `ftdi_eeprom_build`, `ftdi_eeprom_decode`, `ftdi_get_eeprom_buf`, `ftdi_set_eeprom_buf`.
- Checked `apt-cache policy ftdi-eeprom`: candidate `1.6~rc1-1build1` in Ubuntu `resolute/universe`, not installed.
- Checked D2XX / `FT_Prog` / `wine`: none installed.
- Verified `docs/M16_LATTICE_ECP5_VERSA_REPORT.md`: `FT1V73S6` was factory-present on `Lattice_ECP5_5G_VERSA_Board`; M16 only ran `openFPGALoader` SRAM loads.
- Verified `ug.txt` schematic grep: `EP_DI`, `EP_CLK`, `EP_CS`, `EEDATA`, `EECLK`, `EECS`, `93LC56` appear only on Sheet 11 (`U9` ↔ `U6`).

### M22.4 Pilot Writer Offline & Safety-Gate Tests (2026-12-30, 22:05 IST)
- `gcc -O2 -Wall -Wextra mdp_eeprom_write_pilot.c $(pkg-config --cflags --libs libftdi1 libusb-1.0) -o mdp_eeprom_write_pilot` → `COMPILED_OK` (zero warnings).
- `--offline-validate` (`MDP01SPI`): `ORIG_SHA256=3d6876a0...4546`, `IMG_SHA256=f24732bb...6307`, `VID=0x0403 PID=0x6010 bcdDevice=0x0700 bmAttr=0x80 MaxPower=500mA chip=0x56`, `FTDI` / `Dual RS232-HS` / `MDP01SPI`, `stored=0x3723 calc=0x3723`, `DIFF_SUMMARY: changed_bytes=256/256 changed_words=128/128`, `OFFLINE_VALIDATE_OK` (zero USB calls, zero writes).
- Negative gate tests (`4/4 PASS`): wrong `--serial WRONG999` rejected; wrong `--expected-img-sha` rejected; `--apply-write` without `--confirm-serial` rejected; `--dry-run` with 3 attached FTDI boards refused (`found 3`, zero writes).

### M22.4.1 Independent Read-Only Verification Evidence (2026-12-30, 22:10 IST)
- **Independent Python dump & checksum script (zero calls to `mdp_eeprom_write_pilot`):**
  - `orig`: `len=256`, `sha256=3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`, `all_ff=True`, `stored=0xffff`, `calc=0xaaaa`.
  - `prev`: `len=256`, `sha256=f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307`, `stored=0x3723`, `calc=0x3723`, `match=True`.
  - Sensitivity: 1-bit flip at `0xC0` (word `0x60`) → `calc=0xb723`.
  - Structure: `nonzero_words=40`, `zero_words=88`, `nonzero_bytes=52`, `diff_from_orig=256`; `0x0C–0x0D = 00 00`, `0x14–0x17 = 00000000`, `0x19–0x99` all zero, `0xD4–0xFD` all zero, terminator at `0xD2 = 02 03`.
  - UTF-16LE strings: `Mfg` `ptr=0x9a len=10 hdr=0a 03 'FTDI'`, `Prod` `ptr=0xa4 len=28 hdr=1c 03 'Dual RS232-HS'`, `Serial` `ptr=0xc0 len=18 hdr=12 03 'MDP01SPI'`.
- **Local header verification (`/usr/include/libftdi1/ftdi.h`):** `SIO_READ_EEPROM_REQUEST=0x90`, `SIO_WRITE_EEPROM_REQUEST=0x91`, `SIO_ERASE_EEPROM_REQUEST=0x92`, `USE_SERIAL_NUM=0x08`, `DRIVER_VCP=0x08`.
- **Source audit (`mdp_eeprom_write_pilot.c`, `418` lines):** `PASS with WARNINGs` (`0 FAIL`, `4 WARNING`: W1–W4 documented in `M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md` Section 9.3). Zero writes, zero edits to writer, zero hardware changes.

### M22.4.2 Hardened Writer Verification Evidence (2026-12-30, 22:16 IST)
- **Installed `libftdi1 1.6~rc1-1build1` source audit (`/usr/share/doc/libftdi1-dev/html/ftdi_8c_source.html`):**
  - `ftdi_write_eeprom_location()` lines `4616–4663`: rejects `eeprom_addr < 0x80` (`-2`) and `chip_type != 0x66` (`-6`) → cannot write `93LC56` (`0x56`) config area.
  - `ftdi_write_eeprom()` lines `4689–4710`: MProg sequence `ftdi_usb_reset`, `ftdi_poll_modem_status`, `ftdi_set_latency_timer(0x77)`, then `SIO_WRITE_EEPROM_REQUEST` (`0x91`).
  - `ftdi_eeprom_decode()` lines `3706, 3733, 3803–3815`: uses `eeprom->size` (requires `ftdi_read_eeprom()` to set `0x100`) and reads FT2232H Groups 0–3 drive/Schmitt/slew from `0x0C–0x0D`.
  - `ftdi.c:3073`: `TYPE_x232H` string start offset is `0x9A`.
- **Compile (`-O2 -Wall -Wextra -Werror`):** `COMPILED_OK` (zero warnings).
- **New SHA-256 hashes:**
  - `mdp_eeprom_write_pilot.c`: `30485db3e23f8adedd15ba4afdef062d387ffe25ee4e3d43ac814af2d19795c6` (previous M22.4: `e8808daf755bf579587592a23255d15edab8be5fa0e245768140648a34c9ed02`)
  - `mdp_eeprom_write_pilot`: `60fa6a2139d0cd3a5e3e9fcd79143d42dfbaca02e7be323da664a5ff433ef318`
  - `mdp-01_orig_eeprom.bin` (unchanged): `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`
  - `mdp-01_preview_MDP01SPI.bin` (unchanged): `f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307`
- **Offline positive test:** `--offline-validate` → `SEMANTIC_CHECK_OK: verified all 256 bytes`, `stored=0x3723 calc=0x3723`, `DIFF_SUMMARY: changed_bytes=256/256 changed_words=128/128`, `OFFLINE_VALIDATE_OK`.
- **Offline negative & semantic mutation suite (`18/18 PASS`):**
  - Gate checks (`7/7`): `wrong_serial` (`rc=1`), `wrong_orig_sha` (`rc=1`), `wrong_img_sha` (`rc=1`), `apply_no_confirm` (`rc=2`), `apply_no_readback_out` (`rc=2`), `apply_existing_readback_out` (`rc=2`), `dry_run_multi_ftdi` (`rc=1`, `found 3`).
  - Mutated images with **recomputed valid FTDI checksum AND valid SHA-256** (`11/11`, all `rc=1`): `0x0A=0x00`, `0x0A=0x0C`, `0x0B=0x01`, `0x0C=0x11`, `0x0D=0x08`, `0x14=0x01`, `0x20=0xAA`, `0xD2=0x04`, `0xE0=0x55`, `0x18=0x66`, `0x00=0x00`.
- **Independent Python checksum re-check:** `orig=0xaaaa` (`all_ff=True`), `img stored=calc=0x3723`, 1-bit flip at `0xC0` → `0xb723`.
- **Relevant regressions (`/usr/bin/python3 -m unittest tests.test_m19_mdp_slot_registry tests.test_m18_lattice_ice40up5k_mdp`):** **`Ran 24 tests in 1.979s — OK`**.

### M22.4.3 Live Read-Only `--dry-run` Evidence (`MDP-01`, 2026-12-30, 22:47 IST)
- **Pre-isolation check (before unplugging):** 3 devices (`1-10.1`=`001:006`, `1-8.1`=`001:007`, `1-8.3`=`001:010`); dry-run deferred until isolated.
- **Post-isolation check (`/usr/bin/lsusb -d 0403:` + sysfs):**
  - `Bus 001 Device 010: ID 0403:6010 Future Technology Devices International, Ltd FT2232C/D/H Dual UART/FIFO IC`
  - `path=1-8.3 bus:dev=001:010 vid:pid=0403:6010 mfg=FTDI prod=Dual\ RS232-HS ser=\<absent\> ttys=ttyUSB4,ttyUSB5`
- **Live `--dry-run` (`--bus 1 --dev 10 --serial MDP01SPI --dry-run`, NO `--apply-write`):**
  - `ORIG_SHA256: 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`
  - `IMG_SHA256:  f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307`
  - `IMAGE_CHECK: VID=0x0403 PID=0x6010 bcdDevice=0x0700 bmAttr=0x80 MaxPower=500mA 0x0A=0x08 0x0B=0x00 0x0C=0x00 0x0D=0x00 chip=0x56`
  - `IMAGE_STRINGS: mfg='FTDI'@0x9a(10) prod='Dual RS232-HS'@0xa4(28) serial='MDP01SPI'@0xc0(18)`
  - `IMAGE_CHECKSUM: stored=0x3723 calc=0x3723`
  - `SEMANTIC_CHECK_OK: verified all 256 bytes (0x00-0xFD config/strings/padding + 0xFE-0xFF checksum).`
  - `DIFF_SUMMARY: changed_bytes=256/256 changed_words=128/128`
  - `LIVE_USB: 001:010 mfg='FTDI' prod='Dual RS232-HS' serial=''`
  - **`DRY_RUN_OK: live U6 matches backup byte-for-byte; zero writes performed.`** (`DRY_RUN_RC=0`)
- **Post-check:** `Bus 001 Device 010: ID 0403:6010` intact; `1-8.3:1.0` rebound `ftdi_sio` (`ttyUSB0`); `1-8.3:1.1` bound `ftdi_sio` (`ttyUSB5`).

### M22.4.4 Physical Hardware EEPROM Write Evidence (`MDP-01` / `MDP01SPI`, 2026-12-30, 22:51 IST)
- **Type:** **PHYSICAL HARDWARE OPERATION** (`MDP-01` only at `1-8.3`, `001:010`; `MDP-02`/`MDP-03` unplugged/untouched).
- **Pre-write hashes & isolation:**
  - `mdp_eeprom_write_pilot.c`: `30485db3e23f8adedd15ba4afdef062d387ffe25ee4e3d43ac814af2d19795c6`
  - `mdp_eeprom_write_pilot`: `60fa6a2139d0cd3a5e3e9fcd79143d42dfbaca02e7be323da664a5ff433ef318`
  - `mdp-01_orig_eeprom.bin`: `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`
  - `mdp-01_preview_MDP01SPI.bin`: `f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307`
  - `FTDI_COUNT=1`, `READBACK_OUT_ABSENT_OK`, `path=1-8.3`, `bus:dev=001:010`, `ser=<absent>`.
- **Write output (`APPLY_WRITE_RC=0`):**
  - `WRITE_DONE: wrote=128 per_word_verify_ok=128 xfer_us_min=3743 xfer_us_max=4105 total_twc_wait_us=268908 (T_WC_max=6000us)`
  - `READBACK_SAVED: .../mdp-01_readback_MDP01SPI.bin (mode 0600, 256 bytes)`
  - `READBACK_SHA256: f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307 mismatches=0 stored_ck=0x3723 calc_ck=0x3723`
  - `libftdi1` decode: `VID=0x0403 PID=0x6010 Release=0x0700 Bus Powered: 500 mA FTDI / Dual RS232-HS / MDP01SPI / Checksum 3723 / 93x56 / PNP: 1 / Ch. A & B UART VCP / AL,AH,BL,BH 4 mA`.
  - `READBACK_PASS: Replug/power-cycle MDP-01 to enumerate iSerial='MDP01SPI'.`
- **Independent readback check:** `-rw-------` `256` B, `sha256sum` identical (`f24732bb...6307`), `cmp` = `CMP_BYTE_EXACT_MATCH`.
- **Pre-replug USB/sysfs/udevadm check (`PENDING PHYSICAL REPLUG`):** `1-8.3` (`001:010`) still serves cached RAM descriptors (`ser=<absent>`, `ID_SERIAL=FTDI_Dual_RS232-HS`, `ttyUSB0`/`ttyUSB5` bound to `ftdi_sio`). Replug required to verify live `MDP01SPI` enumeration.
- **Post-replug live USB/sysfs/udevadm verification (`PASS`, `2026-12-30T22:53+05:30`):**
  - `/usr/bin/lsusb -v -d 0403:6010`: `Bus 001 Device 011: ID 0403:6010`, `bcdDevice 7.00`, `iManufacturer 1 FTDI`, `iProduct 2 Dual RS232-HS`, **`iSerial 3 MDP01SPI`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`.
  - Sysfs: `path=1-8.3 bus:dev=001:011 vid:pid=0403:6010 mfg=FTDI prod=Dual RS232-HS ser=MDP01SPI`.
  - `ftdi_sio` bindings: `1-8.3:1.0` → `/dev/ttyUSB0` (`ID_USB_INTERFACE_NUM=00`), `1-8.3:1.1` → `/dev/ttyUSB1` (`ID_USB_INTERFACE_NUM=01`).
  - **udevadm info (`1-8.3`, `/dev/ttyUSB0`, `/dev/ttyUSB1`):** `ID_SERIAL=FTDI_Dual_RS232-HS_MDP01SPI`, **`ID_SERIAL_SHORT=MDP01SPI`**.

### M22.5 `MDP-02` (`MDP02RGB`) Preparation & Live Read-Only `--dry-run` Evidence (2026-12-30, 22:58 IST)
- **Type:** Offline preview creation + **read-only live `--dry-run`** (zero EEPROM writes/erases; `MDP-01`/`MDP-03` unplugged/untouched).
- **Live isolation check:** `FTDI_COUNT=1`, `Bus 001 Device 012: ID 0403:6010`, `path=1-8.1`, `mfg=FTDI`, `prod=Dual RS232-HS`, `ser=<absent>`, `ttys=ttyUSB0,ttyUSB1`.
- **Backup & preview hashes:**
  - `mdp-02_orig_eeprom.bin`: `256` B (`0600`), `0xFF × 256`, `ck=0xaaaa`, SHA-256 `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`.
  - `mdp-02_preview_MDP02RGB.bin`: `256` B (`0600`), `stored=calc=0x2ba3`, 1-bit flip at `0xC0` → `0xaba3`, SHA-256 `245aa58bb556803d63f628f5fadc26640a6b0d1d68e4d65d671949ba10bf525b`.
  - Diff vs `mdp-01_preview_MDP01SPI.bin` (`6` bytes only): `0xCA` `31→32`, `0xCC` `53→52`, `0xCE` `50→47`, `0xD0` `49→42`, `0xFE` `23→a3`, `0xFF` `37→2b`.
  - Writer intact: `mdp_eeprom_write_pilot.c` `30485db3...95c6`, binary `60fa6a21...f318`.
- **Offline validate:** `SEMANTIC_CHECK_OK` (`all 256 bytes`), `IMAGE_CHECKSUM: stored=0x2ba3 calc=0x2ba3`, `OFFLINE_VALIDATE_OK`.
- **Live `--dry-run` (`--bus 1 --dev 12 --serial MDP02RGB --dry-run`, NO `--apply-write`):**
  - `LIVE_USB: 001:012 mfg='FTDI' prod='Dual RS232-HS' serial=''`
  - **`DRY_RUN_OK: live U6 matches backup byte-for-byte; zero writes performed.`** (`DRY_RUN_RC=0`)
- **Post-dry-run check:** `Bus 001 Device 012` intact (`bcdDevice 7.00`, `iSerial 0`, `MaxPower 500mA`); `1-8.1:1.0` rebound `ftdi_sio` (`ttyUSB0`), `1-8.1:1.1` bound `ftdi_sio` (`ttyUSB1`).

### M22.6 Physical Hardware EEPROM Write Evidence (`MDP-02` / `MDP02RGB`, 2026-12-30, 23:01 IST)
- **Type:** **PHYSICAL HARDWARE OPERATION** (`MDP-02` only at `1-8.1`, `001:012`; `MDP-01`/`MDP-03` unplugged/untouched).
- **Pre-write hashes & isolation:** `mdp_eeprom_write_pilot.c` `30485db3...95c6`, binary `60fa6a21...f318`, `mdp-02_orig_eeprom.bin` `3d6876a0...4546`, `mdp-02_preview_MDP02RGB.bin` `245aa58b...525b`, `READBACK_OUT_ABSENT_OK`, `FTDI_COUNT=1`, `path=1-8.1`, `bus:dev=001:012`, `ser=<absent>`.
- **Write output (`APPLY_WRITE_RC=0`):**
  - `WRITE_DONE: wrote=128 per_word_verify_ok=128 xfer_us_min=3640 xfer_us_max=3965 total_twc_wait_us=285191 (T_WC_max=6000us)`
  - `READBACK_SAVED: .../mdp-02_readback_MDP02RGB.bin (mode 0600, 256 bytes)`
  - `READBACK_SHA256: 245aa58bb556803d63f628f5fadc26640a6b0d1d68e4d65d671949ba10bf525b mismatches=0 stored_ck=0x2ba3 calc_ck=0x2ba3`
  - `libftdi1` decode: `VID=0x0403 PID=0x6010 Release=0x0700 Bus Powered: 500 mA FTDI / Dual RS232-HS / MDP02RGB / Checksum 2ba3 / 93x56 / PNP: 1 / Ch. A & B UART VCP / AL,AH,BL,BH 4 mA`.
- **Independent readback check:** `-rw-------` `256` B, `sha256sum` identical (`245aa58b...525b`), `cmp` = `CMP_BYTE_EXACT_MATCH`.
- **Post-replug live USB/sysfs/udevadm verification (`PASS`, `2026-12-30T23:02+05:30`):**
  - `/usr/bin/lsusb -v -d 0403:6010`: `Bus 001 Device 013: ID 0403:6010`, `bcdDevice 7.00`, `iManufacturer 1 FTDI`, `iProduct 2 Dual RS232-HS`, **`iSerial 3 MDP02RGB`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`.
  - Sysfs: `path=1-8.1 bus:dev=001:013 vid:pid=0403:6010 mfg=FTDI prod=Dual RS232-HS ser=MDP02RGB`.
  - `ftdi_sio` bindings: `1-8.1:1.0` → `/dev/ttyUSB0` (`ID_USB_INTERFACE_NUM=00`), `1-8.1:1.1` → `/dev/ttyUSB1` (`ID_USB_INTERFACE_NUM=01`).
  - **udevadm info (`1-8.1`, `/dev/ttyUSB0`, `/dev/ttyUSB1`):** `ID_SERIAL=FTDI_Dual_RS232-HS_MDP02RGB`, **`ID_SERIAL_SHORT=MDP02RGB`**.

### M22.7 `MDP-03` (`MDP03DSP`) Preparation & Live Read-Only `--dry-run` Evidence (2026-12-30, 23:06 IST)
- **Type:** Offline preview creation + **read-only live `--dry-run`** (zero EEPROM writes/erases; `MDP-01`/`MDP-02` unplugged/untouched).
- **Live isolation check:** `FTDI_COUNT=1`, `Bus 001 Device 014: ID 0403:6010`, `path=1-10.1`, `mfg=FTDI`, `prod=Dual RS232-HS`, `ser=<absent>`, `ttys=ttyUSB0,ttyUSB1`.
- **Backup & preview hashes:**
  - `mdp-03_orig_eeprom.bin`: `256` B (`0600`), `0xFF × 256`, `ck=0xaaaa`, SHA-256 `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`.
  - `mdp-03_preview_MDP03DSP.bin`: `256` B (`0600`), `stored=calc=0x1ea3`, 1-bit flip at `0xC0` → `0x9ea3`, SHA-256 `1262017228ee690993f582f8e201bb044873bfd378706636f203a63eda4523b1`.
  - Diff vs `mdp-01_preview_MDP01SPI.bin` (`6` bytes only): `0xCA` `31→33`, `0xCC` `53→44`, `0xCE` `50→53`, `0xD0` `49→50`, `0xFE` `23→a3`, `0xFF` `37→1e`.
  - Writer intact: `mdp_eeprom_write_pilot.c` `30485db3...95c6`, binary `60fa6a21...f318`.
- **Offline validate:** `SEMANTIC_CHECK_OK` (`all 256 bytes`), `IMAGE_CHECKSUM: stored=0x1ea3 calc=0x1ea3`, `OFFLINE_VALIDATE_OK`.
- **Live `--dry-run` (`--bus 1 --dev 14 --serial MDP03DSP --dry-run`, NO `--apply-write`):**
  - `LIVE_USB: 001:014 mfg='FTDI' prod='Dual RS232-HS' serial=''`
  - **`DRY_RUN_OK: live U6 matches backup byte-for-byte; zero writes performed.`** (`DRY_RUN_RC=0`)
- **Post-dry-run check:** `Bus 001 Device 014` intact (`bcdDevice 7.00`, `iSerial 0`, `MaxPower 500mA`); `1-10.1:1.0` rebound `ftdi_sio` (`ttyUSB0`), `1-10.1:1.1` bound `ftdi_sio` (`ttyUSB1`).

### M22.8 Physical Hardware EEPROM Write Evidence (`MDP-03` / `MDP03DSP`, 2026-12-30, 23:07 IST)
- **Type:** **PHYSICAL HARDWARE OPERATION** (`MDP-03` only at `1-10.1`, `001:014`; `MDP-01`/`MDP-02` unplugged/untouched).
- **Pre-write hashes & isolation:** `mdp_eeprom_write_pilot.c` `30485db3...95c6`, binary `60fa6a21...f318`, `mdp-03_orig_eeprom.bin` `3d6876a0...4546`, `mdp-03_preview_MDP03DSP.bin` `12620172...23b1`, `READBACK_OUT_ABSENT_OK`, `FTDI_COUNT=1`, `path=1-10.1`, `bus:dev=001:014`, `ser=<absent>`.
- **Write output (`APPLY_WRITE_RC=0`):**
  - `WRITE_DONE: wrote=128 per_word_verify_ok=128 xfer_us_min=3814 xfer_us_max=4155 total_twc_wait_us=264383 (T_WC_max=6000us)`
  - `READBACK_SAVED: .../mdp-03_readback_MDP03DSP.bin (mode 0600, 256 bytes)`
  - `READBACK_SHA256: 1262017228ee690993f582f8e201bb044873bfd378706636f203a63eda4523b1 mismatches=0 stored_ck=0x1ea3 calc_ck=0x1ea3`
  - `libftdi1` decode: `VID=0x0403 PID=0x6010 Release=0x0700 Bus Powered: 500 mA FTDI / Dual RS232-HS / MDP03DSP / Checksum 1ea3 / 93x56 / PNP: 1 / Ch. A & B UART VCP / AL,AH,BL,BH 4 mA`.
- **Independent readback check:** `-rw-------` `256` B, `sha256sum` identical (`12620172...23b1`), `cmp` = `CMP_BYTE_EXACT_MATCH`.
- **Live USB serial enumeration:** **`PENDING PHYSICAL REPLUG`** (awaiting operator power-cycle/replug).
- **Post-replug live USB/sysfs/udevadm verification (`PASS`, `2026-12-30T23:08+05:30`):**
  - `/usr/bin/lsusb -v -d 0403:6010`: `Bus 001 Device 015: ID 0403:6010`, `bcdDevice 7.00`, `iManufacturer 1 FTDI`, `iProduct 2 Dual RS232-HS`, **`iSerial 3 MDP03DSP`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`.
  - Sysfs: `path=1-10.1 bus:dev=001:015 vid:pid=0403:6010 mfg=FTDI prod=Dual RS232-HS ser=MDP03DSP`.
  - `ftdi_sio` bindings: `1-10.1:1.0` → `/dev/ttyUSB0` (`ID_USB_INTERFACE_NUM=00`), `1-10.1:1.1` → `/dev/ttyUSB1` (`ID_USB_INTERFACE_NUM=01`).
  - **udevadm info (`1-10.1`, `/dev/ttyUSB0`, `/dev/ttyUSB1`):** `ID_SERIAL=FTDI_Dual_RS232-HS_MDP03DSP`, **`ID_SERIAL_SHORT=MDP03DSP`**.

### M22 Phase 6: Registry Integration & Live 3-Way Port-Swap Evidence (2026-12-30, 23:14 IST)
- **Pre-change backup (`scratch/m22_phase6_pre_change/`, `0600`):**
  - `slots.json.bak`: `76d665467bc5db9705cde2d40665808dab9050b47dd4d7f893f27ecb5461151e`
  - `central.db.bak`: `3145cacf0b3455abae884b4f0fcf6dae5f55e954890d3abb7728182be6b76d88`
  - `dup_serials: []`.
- **Pre-update swap observation (fail-closed verified live!):** With `ftdi_serial=None` in DB/`slots.json` and live swapped serialized boards (`1-10.1`=`MDP01SPI`, `1-8.1`=`MDP03DSP`, `1-8.3`=`MDP02RGB`), all 3 slots stayed safely `offline` (`usb_detected=0`) — zero serial stealing.
- **Registry update (`CentralStore.update_physical_slot()` + `save_slot_registry_atomic()`):**
  - `changed_keys=['ftdi_serial', 'updated_at']` on all 3 slots; `data/slots.json` mode `0o600`; `DB_SLOTS_JSON_CONSISTENT=True`.
  - Audit rows: `id=357` (`mdp-01→MDP01SPI`, `enabled=false`), `id=358` (`mdp-02→MDP02RGB`, `enabled=true`), `id=359` (`mdp-03→MDP03DSP`, `enabled=true`).
- **Service restart & sync:** `server.main` `680629→716077`, `gateway.agent` `680632→716079`; `/health` `{"status": "ok"}`; audit `id=362` `slot_registry_sync` (`gw-local-01`, `outcome='ok'`, `slot_count=3`, `error=null`).
- **Live post-sync `list_boards()` & `match_device_to_slot()`:**
  - `mdp-01` (`MDP01SPI`, old `0:8.3`) → live **`0:10.1` (`001:016`)**, `avail=unavailable`, `status=DISABLED`, `op=offline`, `enabled=False`, `prog=False`.
  - `mdp-02` (`MDP02RGB`, old `0:8.1`) → live **`0:8.3` (`001:018`)**, `avail=available`, `status=AVAILABLE`, `op=operational`, `enabled=True`, `prog=True`.
  - `mdp-03` (`MDP03DSP`, old `0:10.1`) → live **`0:8.1` (`001:017`)**, `avail=available`, `status=AVAILABLE`, `op=operational`, `enabled=True`, `prog=True`.
  - `list_unassigned_devices()`: `[]`.
- **Reservation guards (tested on disposable `central.db` copy — zero live DB mutation):**
  - `mdp-01` `reserve_board`: **`REJECTED_OK` (`code=slot_disabled`, `Slot 'mdp-01' is disabled by administrator`)**.
  - `mdp-02` & `mdp-03` `reserve_board`: **`ALLOWED_OK`**.
- **Limitation:** Authenticated interactive browser UI rendering was not driven programmatically (no admin session forged); refresh the browser UI to view the live updated slots.

### Post-Push Hardware Identity Verification Evidence (2026-12-31, Ref `75c43d9`)
- **Worktree:** `gh_m18_wt` @ `75c43d914f427adbbfb6ac900eea1c52f12d5905` (`WT_CLEAN_OK`, `origin/main` == `github-main`).
- **Runtime config (`10:41 IST`):** `/home/sahiln/fpga-nexus/data/slots.json` (`-rw-------` `0600`, `2,351` B) matched `central.db` `physical_slots` (`mdp-01` `MDP01SPI` `false/false/[]`, `mdp-02` `MDP02RGB` `true/true/["iceprog_cram_s"]`, `mdp-03` `MDP03DSP` `true/true/["iceprog_cram_s"]`). Minor cosmetic `FAIL`: `mdp-02`/`mdp-03` `notes` still contain M21 text `"No FTDI iSerial; bound to usb_path"`.
- **Live services & `/health`:** `server.main` `PID 716077`, `gateway.agent` `PID 716079`, `{"status": "ok", "timestamp": "2026-12-31T05:11:41.674325+00:00"}`.
- **Disconnect observation (`10:41 IST`):** `journalctl -k` showed `usb 1-10.1` (`dev 16`), `1-8.1` (`dev 17`), and `1-8.3` (`dev 18`) disconnected at `Dec 31 10:25:00`; `/usr/bin/lsusb -d 0403:` empty, `/dev/ttyUSB*` absent, `scan_hardware()` count `0`, all 3 `boards` rows `offline` / `hw=0` (`PASS` fail-offline).
- **Post-reconnect live check (`10:43 IST`, `last_seen_at = 2026-12-31T05:13:23Z`):**
  - `mdp-01`: `Bus 001 Device 019`, `0403:6010`, `bcdDevice 7.00`, `MaxPower 500mA`, `lsusb -v`/`sysfs`/`udev` = **`MDP01SPI`**, `path=1-8.1` (`reg 0:8.3`), `ttyUSB0`/`ttyUSB1` (`ftdi_sio` `if=00`/`if=01`), `match_device_to_slot()` exact (`err=None`), `central.db` `boards` `op=offline usb=1 hw=0`.
  - `mdp-02`: `Bus 001 Device 020`, `0403:6010`, `bcdDevice 7.00`, `MaxPower 500mA`, `lsusb -v`/`sysfs`/`udev` = **`MDP02RGB`**, `path=1-10.1` (`reg 0:8.1`), `ttyUSB2`/`ttyUSB3` (`ftdi_sio` `if=00`/`if=01`), `match_device_to_slot()` exact (`err=None`), `central.db` `boards` `op=operational usb=1 hw=1`.
  - `mdp-03`: `Bus 001 Device 021`, `0403:6010`, `bcdDevice 7.00`, `MaxPower 500mA`, `lsusb -v`/`sysfs`/`udev` = **`MDP03DSP`**, `path=1-8.3` (`reg 0:10.1`), `ttyUSB4`/`ttyUSB5` (`ftdi_sio` `if=00`/`if=01`), `match_device_to_slot()` exact (`err=None`), `central.db` `boards` `op=operational usb=1 hw=1`.
- **3×3 rotation verified:** `MDP01SPI` (`0:8.3 → 0:10.1 → 0:8.1`), `MDP02RGB` (`0:8.1 → 0:8.3 → 0:10.1`), `MDP03DSP` (`0:10.1 → 0:8.1 → 0:8.3`) — `6/6` `ftdi_sio` interfaces bound, zero restarts.
- **Not verified in this run:** Interactive browser UI rendering (no admin session forged).
