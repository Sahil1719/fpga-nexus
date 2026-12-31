# M22 Progress Log

**Milestone:** M22 — Persistent USB Hardware Identity and Port-Independent Board Detection  
**Current Gate:** **STOPPED AT PHASE 5 (EEPROM Programming Gate)** — Recovery Readiness **`NOT ESTABLISHED`**.

## Progress Tracker

| Phase | Subtask | Mode | Status | Evidence Doc |
|---|---|---|---|---|
| Phase 1 | M22.1 Read-only architecture audit | Read-only | **COMPLETE** | `M22_USB_HARDWARE_IDENTITY_REPORT.md` |
| Phase 2 | M22.2 FTDI EEPROM investigation + Step P1 backups (`MDP-01`/`02`/`03`) | Read-only hardware | **COMPLETE** | `M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md` |
| Phase 3 | External recovery readiness assessment | Read-only | **COMPLETE — `NOT ESTABLISHED`** | `M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md` |
| Phase 4 | Software tests (swap, serial/`usb_path` conflict, disabled `MDP01SPI`) + bugfix | Software-only | **COMPLETE (`165/165 OK`)** | `M22_TEST_EVIDENCE.md` |
| Phase 5 | Hardware EEPROM programming gate (`MDP01SPI`, `MDP02RGB`, `MDP03DSP`) | Hardware | **COMPLETE (`3/3` LIVE-VERIFIED)** | `M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md` |
| Phase 6 | Final testing, port-swap verification & slot-serial DB update | Mixed | **COMPLETE (`3/3` PORT-SWAP VERIFIED)** | `M22_TEST_EVIDENCE.md` |

---

## Chronological Checkpoint Log

### 2026-12-30T21:49+05:30 — M22.1 & M22.2 Read-Only Audit + Initial Tracking Docs
- **Mode:** Strictly **read-only** (zero EEPROM reads/writes/erases, zero hardware ops, zero DB/`slots.json`/service/code/Git mutations).
- **Investigated:**
  - Git refs: `main` @ `37e6231` (152 status entries), `origin/main` = `github-main` = `feature/m18-lattice-ice40up5k-mdp` @ `fb31d57` (includes M18–M21).
  - Audited serial-first implementation across `gateway/hardware/detector.py`, `gateway/hardware/inventory.py`, `gateway/config.py`, `gateway/services/board_manager.py`, `gateway/services/programmer.py`, `server/db.py`, `web/static/js/admin.js`, and `tests/test_m19_mdp_slot_registry.py`.
  - Audited installed tools (`ftdi_eeprom`: missing; `libftdi1-2`/`libftdi1-dev` `1.6~rc1-1build1`, `gcc`, `pkg-config`, `/usr/bin/lsusb`: installed).
  - Verified existing Step P1 `MDP-01` backup files on disk (SHA-256 matched: orig `3d6876a0...4546` all-`0xFF`; preview `f24732bb...6307` checksum `0x3723`).
  - Read `FPGA-EB-02007-1.2` Rev D Sheet 11 (`ug.txt:2280-2335,3191`) for `U6` (`Microchip 93LC56BT-I/OT`, `2 Kbit`, `128×16-bit`, `R10 2.2 kΩ`, `R11/R166/R167 10 kΩ`, `C24 0.1 µF`, `VCC3V3`).
  - Read live USB descriptors via `/usr/bin/lsusb -d 0403:` and sysfs: `1-10.1`=`001:006`, `1-8.1`=`001:007`, `1-8.3`=`001:010` (re-enumerated again; all `iSerial=<absent>`).
- **Files created (documentation only, untracked):**
  - `docs/M22_USB_HARDWARE_IDENTITY_REPORT.md`
  - `docs/M22_PROGRESS_LOG.md`
  - `docs/M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md`
  - `docs/M22_TEST_EVIDENCE.md`
- **Configuration / DB / Hardware changes:** **None.**
- **Test results:** No new tests run in M22.1/M22.2 (historical M21 results cited strictly as historical in `M22_TEST_EVIDENCE.md`).
- **Unresolved issues / limitations:**
  - `MDP-02` and `MDP-03` have no Step P1 EEPROM backups yet (cannot assume blank).
  - External recovery setup (`XGecu T48` + SOT-23-6→DIP-8 adapter + rework technician) is **not confirmed on bench** → recovery readiness **`NOT ESTABLISHED`**.
  - `udevadm` `ID_SERIAL_SHORT` emission for programmed MDP serials untested on live hardware (`INFERRED`).
  - Minor software/test gaps G2–G5 documented in `M22_USB_HARDWARE_IDENTITY_REPORT.md`.
- **Next step:** See M22 continuation checkpoint below.

### 2026-12-30T21:53+05:30 — Phase 4 Tests + Bugfix & Phase P1 Read-Only Backups (`MDP-02`, `MDP-03`)
- **Mode:** Software-only (`tests/test_m19_mdp_slot_registry.py`, `gateway/services/programmer.py`) + **strictly read-only EEPROM backups** (zero writes/erases, zero jumper/USB wiring changes, zero DB/`slots.json`/service/Git mutations).
- **Phase 4 software work:**
  - Added 3 unit tests in `tests/test_m19_mdp_slot_registry.py`: `test_m22_simultaneous_swap_of_two_serialized_boards`, `test_m22_conflicting_ftdi_serial_and_usb_path_mappings`, `test_m22_mdp01_remains_disabled_with_unique_serial`.
  - **Bug caught & fixed:** `test_m22_conflicting_ftdi_serial_and_usb_path_mappings` failed on first run because `gateway/services/programmer.py` filtered `matching_usb` / `matched` by `busdev_num` but ignored an **explicitly passed** `request.usb_path` when a slot carried `ftdi_serial`. Added `if usb_path:` / `if sel_usb_path:` filters (`+4` lines total; normal port-independent serial-first moves remain unaffected when `request.usb_path is None`).
  - Re-ran tests: targeted M19/M21/M22 + M18 **`24/24 OK` (`1.983 s`)**; broader 23-module regression **`141/141 OK` (`51.738 s`)**; total **`165/165 OK`**.
- **Phase P1 read-only backups (`MDP-02` & `MDP-03`):**
  - Audited `scratch/ftdi_eeprom_mgr/mdp_eeprom_p1.c` (confirmed zero write/erase calls; requires `nfound == 1`).
  - Created & compiled strictly read-only `scratch/ftdi_eeprom_mgr/mdp_eeprom_ro_dump.c` (`gcc -O2 -Wall -Wextra`, zero warnings; uses `ftdi_read_eeprom_location()` only + `AUTO_DETACH_REATACH_SIO_MODULE` + `O_EXCL`/`0600` file creation).
  - Prechecked live `Bus:Dev`: `MDP-01(1-8.3)=001:010`, `MDP-02(1-8.1)=001:007`, `MDP-03(1-10.1)=001:006`.
  - Backed up `MDP-02` (`1-8.1`, `001:007`) → `mdp-02_orig_eeprom.bin` (`256` B, `all_ff=1`, `stored_ck=0xffff`, `calc_ck=0xaaaa`, SHA-256 `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`).
  - Backed up `MDP-03` (`1-10.1`, `001:006`) → `mdp-03_orig_eeprom.bin` (`256` B, `all_ff=1`, `stored_ck=0xffff`, `calc_ck=0xaaaa`, SHA-256 `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`).
  - Decoded both offline into `_orig_decode.txt`, `_orig_eeprom.sha256`, and `_orig_state.json` (`0600`) without altering originals (SHA-256 re-verified).
  - Confirmed `ftdi_sio` auto-reattached on `1-8.1:1.0` (`ttyUSB2`) and `1-10.1:1.0` (`ttyUSB0`); `MDP-01` (`1-8.3`, `ttyUSB4`/`ttyUSB5`) remained untouched; `lsusb -v` intact (`0403:6010`, `bcdDevice 7.00`, `FTDI` / `Dual RS232-HS`, `iSerial 0`, `MaxPower 500mA`).
- **Unresolved / gate status:** Recovery readiness remains **`NOT ESTABLISHED`** (XGecu T48 + SOT-23-6→DIP-8 adapter + rework technician still unconfirmed). **EEPROM writing remains NOT APPROVED.**
- **Next step:** See M22.3 checkpoint below.

### 2026-12-30T22:02+05:30 — M22.3 FTDI EEPROM Programming Method Investigation
- **Mode:** Strictly **read-only** (zero installs, zero EEPROM writes/erases, zero hardware ops, zero code/DB/Git changes).
- **Verified:**
  - Distinguished ECP5-5G Versa (factory-serialized FTDI EEPROM; `openFPGALoader` wrote FPGA SRAM over JTAG, never FTDI EEPROM) from MDP (factory-blank `U6` `93LC56BT-I/OT`, no `iSerial`).
  - Confirmed `EP_DI`, `EP_CLK`, `EP_CS`, `EEDATA`, `EECLK`, `EECS`, `93LC56` appear **only on Sheet 11** (`U9` ↔ `U6`) — electrically native & conflict-free via `U9` over USB (external PCB clip still unproven/unsafe due to `VCC3V3` back-powering + `U9` contention).
  - Checked `/usr/include/libftdi1/ftdi.h` (`ftdi_read_eeprom*`, `ftdi_write_eeprom*`, `ftdi_erase_eeprom`), `apt-cache policy ftdi-eeprom` (`1.6~rc1-1build1` available, not installed), D2XX/`FT_Prog` (not installed; `FT_Prog` Windows-only).
- **Recommendation:** Use **`libftdi1` C API** (already installed) for normal USB programming (external XGecu T48 is a **worst-case recovery precaution**, NOT required for programming). Keep gate closed until operator chooses Option A (wait for T48) or Option B (accept low residual risk and approve inspecting a single-board `MDP-01` pilot writer first).

### 2026-12-30T22:05+05:30 — M22.4 Single-Board `MDP-01` Pilot Writer Prepared (NOT EXECUTED)
- **Mode:** Preparation & offline validation only (zero EEPROM writes/erases, zero `MDP-02`/`03` changes, zero jumper/USB/DB/`slots.json`/service/Git changes).
- **Created:** `scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot.c` + compiled binary `mdp_eeprom_write_pilot` (`gcc -O2 -Wall -Wextra`, `libftdi1` + `libusb-1.0`, self-contained FIPS 180-4 SHA-256; zero warnings).
- **Bug caught during offline prep:** Initial draft masked string descriptor pointer with `& 0x7F`; FT2232H `93LC56` pointers are direct byte offsets (`0x9A`, `0xA4`, `0xC0`), fixed before compiling.
- **Validation passed (`5/5`):** `--offline-validate` (`OFFLINE_VALIDATE_OK`, `VID=0x0403 PID=0x6010 bcdDevice=0x0700 500mA chip=0x56 FTDI / Dual RS232-HS / MDP01SPI checksum=0x3723`), wrong serial rejected, wrong SHA-256 rejected, `--apply-write` without `--confirm-serial` rejected, `--dry-run` with 3 attached FTDI boards refused (`found 3`).
- **Gate status:** **STOPPED — awaiting separate explicit approval** to unplug `MDP-02`/`03`, run `--dry-run`, and execute `--apply-write --confirm-serial MDP01SPI` on `MDP-01`.

### 2026-12-30T22:10+05:30 — M22.4.1 Independent EEPROM Writer Safety Review
- **Mode:** Strictly **read-only** (zero EEPROM writes/erases, zero edits to `mdp_eeprom_write_pilot.c`, zero hardware/USB/DB/`slots.json`/service/Git changes).
- **Verified:**
  - Independent Python word/byte dump of `mdp-01_preview_MDP01SPI.bin` (`40` non-`0x0000` words, `88` zero words, `52` nonzero bytes, `256/256` differ from `0xFF`), UTF-16LE descriptors (`FTDI` / `Dual RS232-HS` / `MDP01SPI`, terminator `02 03`), gap/default zeros (`0x0C–0x0D`, `0x14–0x17`, `0x19–0x99`, `0xD4–0xFD`).
  - Independent checksum: `stored=0x3723 == calc=0x3723` (`match=True`), 1-bit flip at `0xC0` gives `0xb723`, blank `0xFF × 256` gives `0xaaaa`.
  - Audited `mdp_eeprom_write_pilot.c` (`418` lines): verified ascending `ftdi_write_eeprom_location()` (checksum word `0x7F` written last), mandatory SHA-256 locks, `nfound == 1`, exact `(bus, dev)`, empty live `iSerial`, full pre-write `memcmp`, full readback verification.
  - Checked `/usr/include/libftdi1/ftdi.h` (`SIO_WRITE_EEPROM_REQUEST = 0x91`, `USE_SERIAL_NUM = 0x08`, `DRIVER_VCP = 0x08`) and FTDI `DS_FT2232H`/`AN_121` invalid-checksum fallback nuances.
- **Verdict:** **`PASS with WARNINGs` (`0 FAIL`, `4 WARNING`: W1 human-only `MDP-01` physical isolation, W2 no host-side `usleep` between words, W3 SHA-locked unasserted header/gap bytes, W4 recovery nuance + minor code/comment polish).**
- **Gate status:** **STOPPED — zero writes performed.** Awaiting explicit operator approval.

### 2026-12-30T22:16+05:30 — M22.4.2 Final Writer Hardening Before `MDP-01` Pilot
- **Mode:** Scratch-writer hardening + offline/regression testing + docs only (zero EEPROM writes/erases, zero USB/jumper/DB/`slots.json`/service/Git changes).
- **Critical `libftdi1 1.6~rc1-1build1` blockers caught & fixed (via local `ftdi_8c_source.html`):**
  1. `ftdi_write_eeprom_location()` rejects `eeprom_addr < 0x80` (`-2`) and `chip != 0x66` (`-6`) — replaced with `ftdi_usb_reset` + `ftdi_poll_modem_status` + `ftdi_set_latency_timer(0x77)` + per-word `libusb_control_transfer(SIO_WRITE_EEPROM_REQUEST = 0x91)` (`0x7F` checksum last).
  2. `ftdi_set_eeprom_buf()` leaves `ftdi->eeprom->size == 0` (causes `buf[-2]`/`buf[-1]` OOB read in `ftdi_eeprom_decode()`) — replaced with `ftdi_read_eeprom()` + `ftdi_get_eeprom_buf()` equality check + fatal `ftdi_eeprom_decode(ftdi, 1) != 0` exit (`1`).
- **Hardening changes:** Datasheet-grounded `T_WC_MAX_US = 6000` (Microchip DS20001794 `93LC56B`) remaining-margin wait + immediate per-word `ftdi_read_eeprom_location()` verify; mandatory `0600` `O_EXCL|O_NOFOLLOW` `--readback-out` file (`fsync`, saved even on failure); full 256-byte semantic validation (`0x00–0xFD` + `0xFE–0xFF`); stale comment/doc fixes (`OpenSSL EVP`, `libusb-1.0`, `0x0C–0x0D` vs `0x14–0x17`).
- **New hashes:** `mdp_eeprom_write_pilot.c` `30485db3e23f8adedd15ba4afdef062d387ffe25ee4e3d43ac814af2d19795c6` (was `e8808daf...ed02`); binary `60fa6a2139d0cd3a5e3e9fcd79143d42dfbaca02e7be323da664a5ff433ef318`.
- **Tests:** `gcc -O2 -Wall -Wextra -Werror` `COMPILED_OK`; `--offline-validate` passed (`SEMANTIC_CHECK_OK`); **`18/18` negative & semantic mutation tests passed** (incl. 11 valid-checksum/valid-SHA mutated images); independent checksum re-verified (`0x3723`, 1-bit flip `0xb723`); targeted regressions **`24/24 OK` (`1.979 s`)**.
- **Gate status:** **STOPPED — zero writes performed.** Awaiting separate explicit operator approval to isolate `MDP-01`, run `--dry-run`, and execute `--apply-write`.

### 2026-12-30T22:47+05:30 — M22.4.3 `MDP-01` Live Read-Only `--dry-run` (`DRY_RUN_OK`)
- **Mode:** Live read-only hardware check (`--dry-run` only; zero writes/erases, zero DB/`slots.json`/service/Git changes).
- **Physical isolation verified:** `MDP-02` (`1-8.1`) and `MDP-03` (`1-10.1`) unplugged; `/usr/bin/lsusb -d 0403:` and sysfs showed **exactly 1** `0403:6010` device at `1-8.3` (`001:010`, `FTDI` / `Dual RS232-HS`, `ser=<absent>`, `ttyUSB4`/`ttyUSB5`).
- **Dry-run result (`rc=0`):** `ORIG_SHA256` & `IMG_SHA256` matched, `SEMANTIC_CHECK_OK` (all `256` bytes), `LIVE_USB: 001:010`, **`DRY_RUN_OK: live U6 matches backup byte-for-byte; zero writes performed.`**
- **Driver post-check:** `ftdi_sio` auto-reattached on `1-8.3:1.0` (`ttyUSB0`) and remained bound on `1-8.3:1.1` (`ttyUSB5`).
- **Gate status:** **STOPPED — zero writes performed.** Awaiting separate explicit operator approval for `--apply-write --confirm-serial MDP01SPI --readback-out .../mdp-01_readback_MDP01SPI.bin` (with confirmation of `MDP-01` physical label and W4/W5 residual risk).

### 2026-12-30T22:51+05:30 — M22.4.4 Controlled `MDP-01` EEPROM Write (`MDP01SPI`) — `READBACK_PASS` (Replug Pending)
- **Mode:** **Physical hardware EEPROM write (`MDP-01` ONLY)** — `MDP-02`/`MDP-03` untouched (unplugged); zero FPGA/DB/`slots.json`/service/Git changes.
- **Result (`APPLY_WRITE_RC=0`):** `128/128` words written (`SIO_WRITE_EEPROM_REQUEST = 0x91`, `0x7F` checksum last), `128/128` per-word verify OK (`xfer_us_min=3743`, `xfer_us_max=4105`, `total_twc_wait_us=268908`).
- **Readback verification (`VERIFIED ON HARDWARE`):** `mdp-01_readback_MDP01SPI.bin` (`0600`, `256` B), `cmp` = `CMP_BYTE_EXACT_MATCH` vs preview, SHA-256 `f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307`, `stored_ck=calc_ck=0x3723`, `ftdi_read_eeprom()` + `ftdi_eeprom_decode(ftdi, 1)` passed (`Serial: MDP01SPI`, `93x56`, `500 mA`, `Ch. A & B UART VCP`, `4 mA`).
- **USB enumeration (`PENDING PHYSICAL REPLUG`):** Pre-replug `1-8.3` (`001:010`) still serves cached RAM descriptors (`ser=<absent>`, `ttyUSB0`/`ttyUSB5` bound).
- **Next step:** Operator physically unplugs and replugs **`MDP-01` only** to verify live USB/sysfs/`udevadm` `MDP01SPI` enumeration and `ftdi_sio` rebind. Do **not** proceed to `MDP-02`/`MDP-03` without separate approval.

### 2026-12-30T22:53+05:30 — M22.4.4 Post-Replug Live Verification (`MDP-01` / `MDP01SPI`) — **`PASS`**
- **Mode:** Strictly **read-only** post-replug check after operator cycled `SW2` and unplugged/replugged `MDP-01` (`MDP-02`/`MDP-03` remained unplugged).
- **Verified live:** `Bus 001 Device 011: ID 0403:6010` (`1-8.3`), `bcdDevice 7.00`, `iManufacturer FTDI`, `iProduct Dual RS232-HS`, **`iSerial 3 MDP01SPI`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`, sysfs `ser=MDP01SPI`, `udevadm` `ID_SERIAL_SHORT=MDP01SPI` (`1-8.3`, `/dev/ttyUSB0`, `/dev/ttyUSB1`), both interfaces bound to `ftdi_sio`.
- **Gate status:** **`MDP-01` pilot COMPLETE & LIVE-VERIFIED.** Stopped before `MDP-02`/`MDP-03`; awaiting separate explicit approval before touching any other board, DB, `slots.json`, or Git.

### 2026-12-30T22:58+05:30 — M22.5 `MDP-02` (`MDP02RGB`) Preparation & Live Read-Only `--dry-run` (`DRY_RUN_OK`)
- **Mode:** Offline preview generation + live read-only `--dry-run` (**zero EEPROM writes/erases**; `MDP-01`/`MDP-03` unplugged/untouched; zero FPGA/jumper/DB/`slots.json`/service/Git changes).
- **Isolation check:** `FTDI_COUNT=1` at `1-8.1` (`001:012`, `0403:6010`, `FTDI` / `Dual RS232-HS`, `ser=<absent>`, `ttyUSB0`/`ttyUSB1`).
- **Backups & preview:** Verified `mdp-02_orig_eeprom.bin` (`256` B, `0xFF × 256`, SHA-256 `3d6876a0...4546`). Created offline `mdp-02_preview_MDP02RGB.bin` (`0600`, `256` B, SHA-256 `245aa58bb556803d63f628f5fadc26640a6b0d1d68e4d65d671949ba10bf525b`, `stored=calc=0x2ba3`, 1-bit flip `0xaba3`; only 6 bytes differ vs `MDP01SPI`).
- **Results:** `--offline-validate` `OFFLINE_VALIDATE_OK`; live `--dry-run` (`--bus 1 --dev 12`) **`DRY_RUN_OK`** (`DRY_RUN_RC=0`); `ftdi_sio` auto-reattached (`ttyUSB0`/`ttyUSB1`), `lsusb -v` unchanged (`iSerial 0`).
- **Gate status:** **STOPPED — zero writes to `MDP-02`.** Awaiting explicit physical `MDP-02` label confirmation and separate write authorization.

### 2026-12-30T23:01+05:30 — M22.6 Controlled `MDP-02` EEPROM Write (`MDP02RGB`) — `READBACK_PASS` (Replug Pending)
- **Mode:** **Physical hardware EEPROM write (`MDP-02` ONLY)** — `MDP-01`/`MDP-03` untouched (unplugged); zero FPGA/jumper/DB/`slots.json`/service/Git changes.
- **Result (`APPLY_WRITE_RC=0`):** `128/128` words written (`0x7F` checksum last), `128/128` per-word verify OK (`xfer_us_min=3640`, `xfer_us_max=3965`, `total_twc_wait_us=285191`).
- **Readback verification (`VERIFIED ON HARDWARE`):** `mdp-02_readback_MDP02RGB.bin` (`0600`, `256` B), `cmp` = `CMP_BYTE_EXACT_MATCH` vs preview, SHA-256 `245aa58bb556803d63f628f5fadc26640a6b0d1d68e4d65d671949ba10bf525b`, `stored_ck=calc_ck=0x2ba3`, `ftdi_read_eeprom()` + `ftdi_eeprom_decode(ftdi, 1)` passed (`Serial: MDP02RGB`, `93x56`, `500 mA`, `Ch. A & B UART VCP`, `4 mA`).
- **Next step:** Operator physically power-cycles/replugs **`MDP-02` only**, then verify live `MDP02RGB` USB/sysfs/`udevadm` enumeration and `ftdi_sio` rebind. Do **not** prepare or program `MDP-03` yet.

### 2026-12-30T23:02+05:30 — M22.6 Post-Replug Live Verification (`MDP-02` / `MDP02RGB`) — **`PASS`**
- **Mode:** Strictly **read-only** post-replug verification (`MDP-01`/`MDP-03` remained unplugged).
- **Verified live:** `Bus 001 Device 013: ID 0403:6010` (`1-8.1`), `bcdDevice 7.00`, `iManufacturer FTDI`, `iProduct Dual RS232-HS`, **`iSerial 3 MDP02RGB`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`, sysfs `ser=MDP02RGB`, `udevadm` `ID_SERIAL_SHORT=MDP02RGB` (`1-8.1`, `/dev/ttyUSB0`, `/dev/ttyUSB1`), both interfaces bound to `ftdi_sio`.
- **Gate status:** **`MDP-01` (`MDP01SPI`) & `MDP-02` (`MDP02RGB`) COMPLETE & LIVE-VERIFIED.** Stopped before `MDP-03` (`MDP03DSP`); awaiting separate explicit approval.

### 2026-12-30T23:06+05:30 — M22.7 `MDP-03` (`MDP03DSP`) Preparation & Live Read-Only `--dry-run` (`DRY_RUN_OK`)
- **Mode:** Offline preview generation + live read-only `--dry-run` (**zero EEPROM writes/erases**; `MDP-01`/`MDP-02` unplugged/untouched; zero FPGA/jumper/DB/`slots.json`/service/Git changes).
- **Isolation check:** `FTDI_COUNT=1` at `1-10.1` (`001:014`, `0403:6010`, `FTDI` / `Dual RS232-HS`, `ser=<absent>`, `ttyUSB0`/`ttyUSB1`).
- **Backups & preview:** Verified `mdp-03_orig_eeprom.bin` (`256` B, `0xFF × 256`, SHA-256 `3d6876a0...4546`). Created offline `mdp-03_preview_MDP03DSP.bin` (`0600`, `256` B, SHA-256 `1262017228ee690993f582f8e201bb044873bfd378706636f203a63eda4523b1`, `stored=calc=0x1ea3`, 1-bit flip `0x9ea3`; only 6 bytes differ vs `MDP01SPI`).
- **Results:** `--offline-validate` `OFFLINE_VALIDATE_OK`; live `--dry-run` (`--bus 1 --dev 14`) **`DRY_RUN_OK`** (`DRY_RUN_RC=0`); `ftdi_sio` auto-reattached (`ttyUSB0`/`ttyUSB1`), `lsusb -v` unchanged (`iSerial 0`).
- **Gate status:** **STOPPED — zero writes to `MDP-03`.** Awaiting explicit physical `MDP-03` label confirmation and separate write authorization.

### 2026-12-30T23:07+05:30 — M22.8 Controlled `MDP-03` EEPROM Write (`MDP03DSP`) — `READBACK_PASS` (Replug Pending)
- **Mode:** **Physical hardware EEPROM write (`MDP-03` ONLY)** — `MDP-01`/`MDP-02` untouched (unplugged); zero FPGA/jumper/DB/`slots.json`/service/Git changes.
- **Result (`APPLY_WRITE_RC=0`):** `128/128` words written (`0x7F` checksum last), `128/128` per-word verify OK (`xfer_us_min=3814`, `xfer_us_max=4155`, `total_twc_wait_us=264383`).
- **Readback verification (`VERIFIED ON HARDWARE`):** `mdp-03_readback_MDP03DSP.bin` (`0600`, `256` B), `cmp` = `CMP_BYTE_EXACT_MATCH` vs preview, SHA-256 `1262017228ee690993f582f8e201bb044873bfd378706636f203a63eda4523b1`, `stored_ck=calc_ck=0x1ea3`, `ftdi_read_eeprom()` + `ftdi_eeprom_decode(ftdi, 1)` passed (`Serial: MDP03DSP`, `93x56`, `500 mA`, `Ch. A & B UART VCP`, `4 mA`).
- **Next step:** Operator physically power-cycles/replugs **`MDP-03` only** to verify live `MDP03DSP` USB/sysfs/`udevadm` enumeration and `ftdi_sio` rebind.

### 2026-12-30T23:08+05:30 — M22.8 Post-Replug Live Verification (`MDP-03` / `MDP03DSP`) — **`PASS` (`3/3` Complete)**
- **Mode:** Strictly **read-only** post-replug verification (`MDP-01`/`MDP-02` remained unplugged).
- **Verified live:** `Bus 001 Device 015: ID 0403:6010` (`1-10.1`), `bcdDevice 7.00`, `iManufacturer FTDI`, `iProduct Dual RS232-HS`, **`iSerial 3 MDP03DSP`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`, sysfs `ser=MDP03DSP`, `udevadm` `ID_SERIAL_SHORT=MDP03DSP` (`1-10.1`, `/dev/ttyUSB0`, `/dev/ttyUSB1`), both interfaces bound to `ftdi_sio`.
- **Phase 5 COMPLETE (`3/3`):** `MDP-01` = `MDP01SPI`, `MDP-02` = `MDP02RGB`, `MDP-03` = `MDP03DSP` — all independently readback-verified and live-enumerated. DB/`slots.json`/services/Git remain untouched awaiting Phase 6 approval.

### 2026-12-30T23:14+05:30 — M22 Phase 6: Persistent USB Identity Registry Integration & Live 3-Way Port-Swap Verification — **COMPLETE**
- **Mode:** Live DB/`slots.json` serial-mapping update + clean `server.main` restart (no EEPROM/FPGA/jumper/TLS/auth/Git changes).
- **Backup:** `scratch/m22_phase6_pre_change/` (`slots.json.bak` `76d66546...151e`, `central.db.bak` `3145cacf...6d88`).
- **Updated (`ftdi_serial` + `updated_at` ONLY via `CentralStore.update_physical_slot()` + atomic `data/slots.json` `0600`):** `mdp-01→MDP01SPI` (`enabled=False`, `prog=False`), `mdp-02→MDP02RGB` (`enabled=True`, `prog=True`), `mdp-03→MDP03DSP` (`enabled=True`, `prog=True`).
- **Restart & sync:** `server.main` `680629→716077`, `gateway.agent` `680632→716079`; `/health` `ok`; audit `id=362` `slot_registry_sync` `ok` (`slot_count=3`).
- **Live 3-way swap verified:** `mdp-01` (`MDP01SPI`) @ `0:10.1` (`001:016`, `DISABLED`, reserve rejected `slot_disabled`), `mdp-02` (`MDP02RGB`) @ `0:8.3` (`001:018`, `AVAILABLE`), `mdp-03` (`MDP03DSP`) @ `0:8.1` (`001:017`, `AVAILABLE`); `unassigned_devices=[]`.
- **M22 Status:** **ALL PHASES COMPLETE.** No Git commit/push performed.

### 2026-12-31T10:43+05:30 — Post-Push Hardware Identity Verification (Ref `75c43d9`) — **`PASS` (3×3 Port Rotation Complete)**
- **Mode:** Strictly **read-only** from clean `gh_m18_wt` (`75c43d9`); zero EEPROM/FPGA/runtime/DB/service/local-`main` modifications.
- **Initial audit (`10:41 IST`):** `data/slots.json` (`0600`, `2,351` B) and `central.db` `physical_slots` matched exactly; `/health` `ok` (`PID 716077`/`716079`). All 3 boards had disconnected at `10:25:00` and cleanly showed `offline`/`hw=0`. Minor cosmetic stale M21 `notes` wording noted on `mdp-02`/`mdp-03` (`"No FTDI iSerial; bound to usb_path"` — left unchanged).
- **Post-reconnect verification (`10:43 IST`, `last_seen_at = 2026-12-31T05:13:23Z`):** Third distinct 3-way permutation resolved automatically with **zero restart**:
  - `mdp-01` (`MDP01SPI`) @ `0:8.1` (`001:019`, `ttyUSB0`/`ttyUSB1`, `ftdi_sio` ×2): `offline`, `hw=0`, `enabled=0`, `prog=0` (**disabled**).
  - `mdp-02` (`MDP02RGB`) @ `0:10.1` (`001:020`, `ttyUSB2`/`ttyUSB3`, `ftdi_sio` ×2): `operational`, `hw=1`, `enabled=1`, `prog=1`.
  - `mdp-03` (`MDP03DSP`) @ `0:8.3` (`001:021`, `ttyUSB4`/`ttyUSB5`, `ftdi_sio` ×2): `operational`, `hw=1`, `enabled=1`, `prog=1`.
- **Milestone result:** All 3 boards now verified across **all 3 USB ports (`0:8.1`, `0:8.3`, `0:10.1`)** with `6/6` `ftdi_sio` bindings. Post-push verification documented.
