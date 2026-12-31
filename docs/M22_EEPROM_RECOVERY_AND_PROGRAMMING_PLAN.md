# M22 FTDI EEPROM Investigation, Recovery Readiness, and Programming Gate Plan

**Date:** 2026-12-30  
**Work Type:** **READ-ONLY** investigation (zero EEPROM reads, writes, or erases performed during M22)  
**EEPROM Programming Gate:** **CLOSED — DO NOT WRITE ANY EEPROM**  
**Recovery Readiness:** **`NOT ESTABLISHED`**

---

## 1. Hardware Component & Schematic Evidence (`VERIFIED`)

Source: `FPGA-EB-02007-1.2` Rev D Sheet 11 (`ug.txt:2280-2335, 3191`):

- **IC:** `U6` — **Microchip `93LC56BT-I/OT`** (`2 Kbit`, **`128 × 16-bit`** Microwire, **`256` bytes**, `SOT23-6`, `2 MHz`).
- **Supply:** Pin `6` (`VCC`) tied to **`VCC3V3`** (`3.3 V`, decoupled by `C24 0.1 µF`). **Never apply `5 V`.**
- **Pins:** Pin `1` = `DO` (tied through **`R10 2.2 kΩ`** to `EP_DI` / `U9-61 EEDATA`, `R11 10 kΩ` pull-up to `VCC3V3`); Pin `2` = `GND`; Pin `3` = `DI` (`EP_DI`); Pin `4` = `CLK` (`EP_CLK`, `U9-62 EECLK`, `R166 10 kΩ`); Pin `5` = `CS` (`EP_CS`, `U9-63 EECS`, `R167 10 kΩ`).
- **FT2232H (`U9`) behavior:** When external EEPROM is factory blank (`0xFF × 256`), FT2232H falls back to internal ROM defaults (`0403:6010`, `FTDI` / `Dual RS232-HS`, `iSerial` absent). Writing a valid EEPROM image switches FT2232H to EEPROM descriptors, including **`iSerial`**, **channel mode**, **MaxPower**, and **drive strengths** — so writing *only* the serial string without preserving all other descriptor fields would break the board!

---

## 2. Gateway Toolchain Audit (`VERIFIED`)

| Tool / Package | Status on Gateway | Notes |
|---|---|---|
| `ftdi_eeprom` / `ftdi-eeprom` CLI | **Missing** | Not installed (`PATH` checked). |
| `libftdi1-2` / `libftdi1-dev` / `libftdi1-doc` | **Installed (`1.6~rc1-1build1`)** | Supports `ftdi_read_eeprom()`, `ftdi_eeprom_build()`, `ftdi_write_eeprom()`, `ftdi_erase_eeprom()`. |
| `gcc` / `pkg-config` | **Installed** | Used to compile existing scratch helper. |
| Existing read-only helper | `scratch/ftdi_eeprom_mgr/mdp_eeprom_p1` (`.c`, `8,454` B) | Read-only backup + in-memory preview only (no write executed in M22). |
| `/usr/bin/lsusb` | **Installed** | Always use `/usr/bin/lsusb` (never OSS CAD Suite's wrapper). |

---

## 3. Step P1 Read-Only EEPROM Backup Evidence — All Three Boards (`VERIFIED`)

Stored outside Git under `scratch/mdp_eeprom_backups/` (permissions `0600`; **never commit to Git!**):

| Artifact | Size | SHA-256 (Verified Live) | Key Content |
|---|---|---|---|
| `mdp-01_orig_eeprom.bin` | `256` B | `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546` | **100% factory blank (`0xFF × 256`)**, `stored=0xffff`, `calc=0xaaaa` (`001:112`, `0:8.3`). |
| `mdp-02_orig_eeprom.bin` | `256` B | `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546` | **100% factory blank (`0xFF × 256`)**, `stored=0xffff`, `calc=0xaaaa` (`001:007`, `0:8.1`, `21:52 IST`). |
| `mdp-03_orig_eeprom.bin` | `256` B | `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546` | **100% factory blank (`0xFF × 256`)**, `stored=0xffff`, `calc=0xaaaa` (`001:006`, `0:10.1`, `21:52 IST`). |
| `mdp-01_preview_MDP01SPI.bin` | `256` B | `f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307` | **Preview only (NOT written).** `stored=calc=0x3723`, `VID:PID=0403:6010`, `Release=0x0700`, `Bus Powered 500 mA`, `FTDI` / `Dual RS232-HS` / `MDP01SPI`, `93x56`, `Ch. A & B: UART VCP`, `4 mA` drive. |
| `mdp-{01,02,03}_orig_decode.txt` / `.sha256` / `_orig_state.json` | — | Verified | Offline read-only decodes & metadata (`eeprom_written: false` on all 3). |

- **Checksum rule (`VERIFIED`):** FTDI `93LC56B` 16-bit checksum iterates words `0x00`..`0x7E` starting from `0xAAAA` (`chk = (word ^ chk); chk = rotl16(chk, 1)`), stored little-endian in word `0x7F` (bytes `0xFE–0xFF`). `MDP01SPI` preview word `0x3723` (`23 37`) matches.
- **Read-only tool used for `MDP-02`/`MDP-03`:** `scratch/ftdi_eeprom_mgr/mdp_eeprom_ro_dump.c` (compiled cleanly with `gcc -O2 -Wall -Wextra`; `ftdi_read_eeprom_location()` only; zero write/erase/build calls; `AUTO_DETACH_REATACH_SIO_MODULE`; `O_EXCL` `0600`). Both boards re-enumerated zero times, kept `lsusb -v` unchanged (`0403:6010`, `bcdDevice 7.00`, `FTDI` / `Dual RS232-HS`, `iSerial 0`, `MaxPower 500mA`), and auto-reattached `ftdi_sio` (`ttyUSB2`, `ttyUSB0`). `MDP-01` (`0:8.3`, `001:010`) remained completely untouched.

---

## 4. Proposed Serial Descriptors (NOT WRITTEN)

| Board | Proposed `iSerial` | `configuration_profile` | Operational Rule |
|---|---|---|---|
| **`MDP-01`** | `MDP01SPI` | `mdp_spi_flash` (`U37`, `U3` boot target) | **Must remain `enabled=false` / `programming_enabled=false` even after `iSerial` recognition!** |
| **`MDP-02`** | `MDP02RGB` | `mdp_u3_rgb_led` (`U3` CRAM) | Keep `iceprog -S` volatile CRAM only. |
| **`MDP-03`** | `MDP03DSP` | `mdp_u1_display` (`U1` CRAM) | Keep `iceprog -S` volatile CRAM only. |

---

## 5. Planned Backup, Programming & Independent Verification Method (Gate Closed)

*Not authorized to execute yet:*

1. **Per-board read-only backup:** Capture all `256` bytes (`0x00–0xFF`) of `U6` via `libftdi1` (`ftdi_read_eeprom`), save `0600` outside Git, record `sha256sum`, `lsusb -v`, and decode output.
2. **Generate & validate exact `256`-byte image:** Preserve `0403:6010`, `0x0700`, `500 mA` bus-powered, `FTDI`, `Dual RS232-HS`, `93x56`, `Ch. A/B UART VCP`, `4 mA` drive; change only `iSerial` + recomputed checksum. Independently verify every byte and checksum before writing.
3. **One-board pilot write (`MDP-01` first, only after Gate approval + recovery readiness):** Write via dedicated `libftdi1` helper targeting exact `d:BBB/DDD` (never unpinned VID:PID!), zero global driver unload.
4. **Independent readback + USB verification:**
   - Power-cycle / replug target board so FT2232H reloads `U6`.
   - Confirm `lsusb -v`, sysfs `serial`, and `udevadm info` `ID_SERIAL_SHORT` all match `MDP01SPI`.
   - Re-read all `256` bytes from `U6` and verify SHA-256 matches the exact approved image.
   - Verify **both** FTDI interfaces (`:1.0` & `:1.1`) rebind `ftdi_sio` and enumerate `ttyUSB*`.
   - For `MDP-02`/`MDP-03` (later), verify `iceprog -d s:0x0403:0x6010:<serial> -I A -S` works on **different** USB ports and across **swapped** ports.

---

## 6. Phase 3: External Recovery Readiness Assessment

**Current Verdict:** **`NOT ESTABLISHED` (blocks Phase 5 EEPROM writes).**

| Item | Status | Requirement / Risk |
|---|---|---|
| External programmer | **UNCONFIRMED (`NOT ESTABLISHED`)** | Previously identified: **XGecu T48** (`93LC56B(2Pxx) @SOT23-6` support). Physical possession not yet confirmed. |
| Adapter & pinout | **UNCONFIRMED (`NOT ESTABLISHED`)** | SOT-23-6 → DIP-8 socket matching `93LC56BT-I/OT` (`1=DO, 2=GND, 3=DI, 4=CLK, 5=CS, 6=VCC`). |
| Voltage & organization | **Documented (`3.3 V`, `128×16-bit`)** | `VCC3V3` rail (`FT2232H` `VCCIO` abs max `+4.0 V`, `USBDP/DM` `+3.63 V`). **Never `5 V`.** |
| In-circuit programming safety | **NOT PROVEN SAFE** | `U6` `VCC` ties directly to shared `VCC3V3` (back-power hazard) and `DO`/`DI` tie via `R10 2.2 kΩ` to `U9-61`. Do **not** attempt in-circuit clipping without a schematic-approved isolation procedure (`FT_RESETb` on `J16-9` + powered-off check). |
| Removal / rework technician | **UNCONFIRMED (`NOT ESTABLISHED`)** | Required if `U6` must be removed to restore original `0xFF × 256` externally. |
| Unverified CH341A / `flashrom` | **PROHIBITED** | Excluded by policy (wrong protocol/voltage risk). |
| Original backup preservation | **COMPLETE (`VERIFIED`)** | All three boards backed up (`0600`): `MDP-01`, `MDP-02`, and `MDP-03` all match `3d6876a0...4546` (`0xFF × 256`). |

### Recovery Matrix (If Pilot Write Fails)

| Failure Scenario | Recovery Method | Prerequisite |
|---|---|---|
| A. Wrong serial, USB still enumerates | `ftdi_erase_eeprom()` / rewrite verified `256`-byte image over USB | Board still enumerates as `0403:6010` |
| B. Interrupted write / invalid checksum | Re-enumerate with internal ROM defaults (documented FTDI fallback for bad checksum) → erase/rewrite `U6` | Verify fallback enumeration empirically; external T48 fallback if stuck |
| C. Wrong VID/PID or corrupt descriptor | Override via `libftdi` if recognized by Linux, else external **XGecu T48** off-board | T48 + SOT-23-6 adapter + qualified rework |
| D. Complete USB enumeration failure | Remove `U6` (qualified rework technician), erase to `0xFF × 256` (or verify blank) on **XGecu T48** at `3.3 V` / `16-bit`, reinstall `U6` | T48 + SOT-23-6 adapter + rework technician (**`NOT ESTABLISHED`**) |

### Recovery Readiness Checklist (All Must Be `YES` Before Step P2)
- [ ] Physical possession of **XGecu T48** (or equivalent verified `93LC56BT` `16-bit` `3.3 V` programmer) confirmed — **or explicit operator acceptance of residual brick risk (see Section 7 below)**.
- [ ] Verified **SOT-23-6 → DIP-8** adapter confirmed (precaution only; not required for normal USB programming).
- [ ] Qualified technician available if `U6` removal/rework is ever needed (precaution only).
- [x] Read-only **Step P1 backups + SHA-256** captured for `MDP-01`, `MDP-02`, and `MDP-03`.
- [ ] Exact `libftdi1` write + readback helper inspected, dry-run verified, and approved by operator.
- [ ] Explicit operator approval received for single-board **`MDP-01` pilot** first.

---

## 7. M22.3 Investigation: USB In-Circuit Programming vs. ECP5 & External Programmers (2026-12-30)

### 7.1 Crucial Clarification: ECP5 vs. MDP

- **Lattice ECP5-5G Versa (`M16`):** **We never programmed the ECP5 board's FTDI EEPROM.** Those boards shipped from Lattice's factory with unique serial numbers already written (`FT1V73S6`, etc.). `openFPGALoader -c ft2232 --file-type bit` configured the **FPGA's volatile SRAM over JTAG**, NOT the FTDI bridge's USB EEPROM.
- **Lattice iCE40UP5K MDP (`M18–M22`):** All three boards shipped with **factory-blank `U6` (`93LC56BT-I/OT`) EEPROMs** (`0xFF × 256`, no `iSerial`). Adding `MDP01SPI`, `MDP02RGB`, and `MDP03DSP` writes `U6` (the **FTDI USB bridge EEPROM**), **not** the FPGA CRAM or `U37` SPI Flash.

### 7.2 Schematic Isolation Check for `U6` (`VERIFIED`)

`grep` across the entire `FPGA-EB-02007-1.2` Rev D schematic (`ug.txt`) confirms **`EP_DI`, `EP_CLK`, `EP_CS`, `EEDATA`, `EECLK`, `EECS`, and `93LC56` appear strictly on Sheet 11** (`U9` FT2232H ↔ `U6` `93LC56BT-I/OT`, with `R10 2.2 kΩ`, `R11/R166/R167 10 kΩ`, `C24 0.1 µF` on `VCC3V3`):
- **In-circuit via `U9` (`FT2232H`) over USB:** **Electrically native and conflict-free.** No FPGA (`U1`–`U4`), `U37` flash, LED, switch, or external header touches these pins.
- **In-circuit via an *external* clip directly on `U6`:** **NOT proven safe** (`VCC3V3` back-powering + `U9` pin contention unless isolated).

### 7.3 Comparison of Five FTDI EEPROM Approaches

| Approach | FT2232H | `93LC56` `128×16` | Writes `iSerial` | Preserves Config | Full Readback Verify | External HW / Removal Needed? | Local Availability & Verdict |
|---|---|---|---|---|---|---|---|
| **1. `libftdi1` C APIs** (`ftdi_write_eeprom*`, `ftdi_read_eeprom_location`) | **YES** | **YES** (`CHIP_TYPE=0x56`) | **YES** | **YES** (explicit image `0x0403:6010`, `0x0700`, `500 mA`, VCP, `4 mA`) | **YES** (128×16-bit readback + SHA-256) | **NO** (USB via `U9`) | **Installed (`1.6~rc1-1build1` + `gcc`) — RECOMMENDED** |
| **2. `ftdi_eeprom` CLI** (`ftdi-eeprom` apt pkg) | **YES** | **YES** (`eeprom_type=0x56`) | **YES** | **YES** (`.conf` file) | **YES** (read/dump/verify) | **NO** (USB via `U9`) | Missing (`1.6~rc1-1build1` available in Ubuntu `resolute/universe`; less strict byte-exact guardrails than a dedicated C helper) |
| **3. FTDI D2XX / `FT_Prog`** | **YES** | **YES** | **YES** | **YES** | **YES** | **NO** (USB via `U9`) | **Not installed** (`FT_Prog` is Windows-only GUI; proprietary `libftd2xx` unnecessary on Linux) |
| **4. Existing `mdp_eeprom_p1`** | **YES** | **YES** | Dry-run preview only | Read-only only | Read-only (`128` words) | **NO** | Installed in scratch (`nfound == 1`, **zero write/erase calls** — cannot write as-is) |
| **5. Direct `U6` via `U9` USB vs. external clip** | Via `U9`: **YES** | Via `U9`: **YES** | Via `U9`: **YES** | Via `U9`: **YES** | Via `U9`: **YES** | Via `U9`: **NO** · External clip: **unsafe / unproven** | Native USB access via `U9` already proven read-only on all 3 boards |

### 7.4 Is External Recovery Equipment Necessary or a Precaution?

- **For normal EEPROM programming:** **NO** — external programmers and chip removal are **not required**. All three `U6` chips can be written and read back directly through `FT2232H` over USB using `libftdi1`.
- **For worst-case recovery:** **Precaution (low probability, non-zero impact).**
  - FTDI `DS_FT2232H` documents fallback to internal ROM defaults (`0403:6010`) if the EEPROM is blank or has an invalid checksum.
  - Because `MDP-01`/`02`/`03` are factory blank (`0xFF × 256`), writing a pre-validated `256`-byte image (`0403:6010`, `500 mA`, `Ch. A/B UART VCP`, verified checksum `0x3723` for `MDP01SPI`) over a stable USB connection with immediate byte-for-byte readback is **low risk**.
  - **XGecu T48 + SOT-23-6→DIP-8 adapter + rework technician** would only ever be needed if an unexpected failure produced a *valid-checksum corrupt descriptor* (e.g., wrong VID/PID) or damaged `U6` such that USB enumeration stopped.
- **Recommended path (awaiting operator decision):**
  - Use **Approach 1 (`libftdi1` dedicated single-device writer with exact `(bus, dev)` guard, `AUTO_DETACH_REATACH_SIO_MODULE`, pre-validated `256`-byte image, and full 256-byte readback SHA-256 verification)**, starting with **`MDP-01` (`MDP01SPI`)** as a single-board pilot (since `MDP-01` is disabled/discovery-only).
  - Operator chose **Option B (informed pilot preparation)** — see **Section 8** below.

---

## 8. M22.4 Single-Board Pilot Writer Preparation (`MDP-01` / `MDP01SPI` — NOT EXECUTED)

### 8.1 Standalone Writer Source & Binary

- **Source:** [mdp_eeprom_write_pilot.c](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot.c) (standalone C, `libftdi1` + `libusb-1.0`, self-contained FIPS 180-4 SHA-256 — zero external crypto library required).
- **Build command:**
  ```bash
  gcc -O2 -Wall -Wextra mdp_eeprom_write_pilot.c $(pkg-config --cflags --libs libftdi1 libusb-1.0) -o mdp_eeprom_write_pilot
  ```
- **Built binary:** `COMPILED_OK` (zero warnings).

### 8.2 Important Note on "Preserve Existing Image"

Because `MDP-01`'s live `U6` (`93LC56BT-I/OT`, `128×16-bit`) is **100% factory blank (`0xFF × 256`)**, there is no populated descriptor table to edit in-place. The proposed image (`mdp-01_preview_MDP01SPI.bin`, `256` B, SHA-256 `f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307`) **explicitly encodes all live FT2232H internal ROM defaults** (`0403:6010`, `bcdDevice=0x0700`, `bmAttributes=0x80` bus-powered, `MaxPower=500 mA`, `Ch. A/B UART VCP`, `4 mA` drive, `FTDI`, `Dual RS232-HS`, `chip_type=0x56`) **plus `iSerial = MDP01SPI` and checksum `0x3723`**.

### 8.3 Proposed Image Byte-Level Comparison (`0xFF × 256` → `mdp-01_preview_MDP01SPI.bin`)

- Total changed bytes vs. blank `0xFF`: **`256/256`** (`128/128` words); **`52` nonzero bytes** (`204` zero bytes replacing `0xFF`):
  - **Config & pointers:** `0x00–0x01` = `08 08` (Ch. A/B UART VCP), `0x02–0x03` = `03 04` (`VID 0x0403`), `0x04–0x05` = `10 60` (`PID 0x6010`), `0x06–0x07` = `00 07` (`bcdDevice 0x0700`), `0x08` = `80` (bus-powered), `0x09` = `fa` (`250 × 2 mA = 500 mA`), `0x0a` = `08`, `0x0e–0x0f` = `9a 0a` (mfg ptr `0x9A`, len `10`), `0x10–0x11` = `a4 1c` (prod ptr `0xA4`, len `28`), `0x12–0x13` = `c0 12` (serial ptr `0xC0`, len `18`), `0x18` = `56` (`93LC56` `128×16`).
  - **UTF-16LE strings:** `0x9A–0xA3` = `"FTDI"` (`0a 03 ...`), `0xA4–0xBF` = `"Dual RS232-HS"` (`1c 03 ...`), `0xC0–0xD1` = **`"MDP01SPI"`** (`12 03 4d 00 44 00 50 00 30 00 31 00 53 00 50 00 49 00`), `0xD2–0xD3` = `02 03` (empty/terminator descriptor).
  - **Checksum word `0x7F` (`0xFE–0xFF`):** `23 37` (**`0x3723`** little-endian).
- **Checksum verification:** Starting `chk = 0xAAAA`, for words `0x00..0x7E` (`w = lo | (hi<<8)`): `chk = rotl16(chk ^ w, 1)` → **`0x3723` == stored `0x3723` (`match=True`)**.

### 8.4 Dry-Run & Negative Safety-Gate Results (Zero Writes!)

1. **`--offline-validate` (zero USB calls):** `ORIG_SHA256` & `IMG_SHA256` matched; `VID=0x0403 PID=0x6010 bcdDevice=0x0700 bmAttr=0x80 MaxPower=500mA chip=0x56`; `mfg='FTDI' prod='Dual RS232-HS' serial='MDP01SPI'`; `stored=0x3723 calc=0x3723`; `OFFLINE_VALIDATE_OK`.
2. **Wrong `--serial WRONG999`:** `REJECTED_OK`.
3. **Wrong `--expected-img-sha`:** `REJECTED_OK`.
4. **`--apply-write` without `--confirm-serial MDP01SPI`:** `REJECTED_OK`.
5. **`--dry-run` with 3 FTDI boards attached:** `ERROR: Expected exactly 1 FTDI 0403:6010 connected, found 3` → `REJECTED_OK`.

### 8.5 Exact Proposed Write Command *(SUPERSEDED by M22.4.2 Section 10.5 — adds mandatory `--readback-out`)*

*Historical M22.4 draft kept for traceability; use **Section 10.5** below for the hardened M22.4.2 command.*

**Precondition:** Operator physically disconnects **`MDP-02` and `MDP-03`** so **only `MDP-01`** is plugged in; check live `<B>` and `<D>` with `/usr/bin/lsusb -d 0403:` first; run `--dry-run` first and confirm `DRY_RUN_OK`.

```bash
# 1. Read-only live dry-run (after unplugging MDP-02 and MDP-03; substitute live <BUS> <DEV>)
/home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot \
  --bus <BUS> --dev <DEV> \
  --orig /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_orig_eeprom.bin \
  --image /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_preview_MDP01SPI.bin \
  --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 \
  --expected-img-sha f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307 \
  --serial MDP01SPI \
  --dry-run

# 2. Actual write (ONLY after separate explicit approval!)
/home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot \
  --bus <BUS> --dev <DEV> \
  --orig /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_orig_eeprom.bin \
  --image /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_preview_MDP01SPI.bin \
  --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 \
  --expected-img-sha f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307 \
  --serial MDP01SPI \
  --apply-write --confirm-serial MDP01SPI
```

### 8.6 Readback Verification, Failure/Recovery & Remaining Risks

- **Automatic in-binary readback:** Re-reads all `128 × 16-bit` words (`256` B), checks `mismatches == 0`, `rb_stored == rb_calc == 0x3723`, `READBACK_SHA256 == f24732bb...6307`, and `libftdi1` `ftdi_eeprom_decode()`.
- **Post-replug OS check:** Replug `MDP-01` → verify `/usr/bin/lsusb -v -d 0403:6010` shows `iSerial MDP01SPI`, sysfs `serial` == `MDP01SPI`, `udevadm info` reports `ID_SERIAL_SHORT=MDP01SPI`, and both `:1.0`/`:1.1` bind `ftdi_sio` (`ttyUSB*`).
- **Failure / recovery:**
  - If write fails mid-loop (`ftdi_write_eeprom_location` returns `<0`), checksum is invalid → FT2232H falls back to internal ROM defaults (`0403:6010`) on replug → recover via `ftdi_erase_eeprom()` back to `0xFF × 256` (exact original state).
  - If `iSerial` enumerates wrong or channel behavior differs → `ftdi_erase_eeprom()` restores factory blank `0xFF × 256`.
  - **Remaining residual risk (no XGecu T48 on hand):** If an unexpected event produced a *valid-checksum corrupt descriptor* (e.g., wrong VID/PID) or damaged `U6`, USB enumeration could fail and require off-board `U6` removal + external `3.3 V` `16-bit` programmer (e.g., XGecu T48). Keep `MDP-01` on a direct, stable USB cable during the write.

---

## 9. M22.4.1 Independent EEPROM Writer Safety Review (`2026-12-30`, READ-ONLY)

**Scope:** Independent read-only review of [mdp_eeprom_write_pilot.c](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot.c) (`418` lines), `mdp-01_preview_MDP01SPI.bin`, and `mdp-01_orig_eeprom.bin`. Zero EEPROM writes/erases, zero hardware/USB/DB/`slots.json`/service/Git modifications.

### 9.1 Field-by-Field Configuration Image Audit (`40` non-`0x0000` words, `88` zero words, `52` nonzero bytes)

- **Baseline (`mdp-01_orig_eeprom.bin`):** `256` B, **all `0xFF`**, SHA-256 `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`, `stored=0xffff`, `calc=0xaaaa`.
- **Proposed (`mdp-01_preview_MDP01SPI.bin`):** `256` B, `256/256` bytes differ from `0xFF`, SHA-256 `f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307`.
- **Unused/gap bytes:** `0x0C–0x0D = 00 00` (FT2232H Groups 0–3 drive/Schmitt/slew: default `4 mA`, Schmitt off, slow slew off; per `libftdi1` `ftdi.c:3804–3815`), `0x14–0x17 = 00 00 00 00` (reserved/unused config words), `0x19–0x99` all `0x00`, `0xD4–0xFD` all `0x00`.

| Word Index (Byte Range) | 16-bit LE Word (Raw Bytes) | Decoded Field / Meaning | Verified Against |
|---|---|---|---|
| `0x00` (`0x00–0x01`) | `0x0808` (`08 08`) | Ch. A & B mode `UART` (`0`) + `DRIVER_VCP` (`0x08`) | `/usr/include/libftdi1/ftdi.h:464` (`DRIVER_VCP 0x08`), `AN_121` |
| `0x01` (`0x02–0x03`) | `0x0403` (`03 04`) | `idVendor = 0x0403` (FTDI) | Live `lsusb` (`0403:6010`) |
| `0x02` (`0x04–0x05`) | `0x6010` (`10 60`) | `idProduct = 0x6010` (FT2232H) | Live `lsusb` (`0403:6010`) |
| `0x03` (`0x06–0x07`) | `0x0700` (`00 07`) | `bcdDevice = 0x0700` (FT2232H release `7.00`) | Live `lsusb -v` (`7.00`) |
| `0x04` (`0x08–0x09`) | `0xfa80` (`80 fa`) | `bmAttributes = 0x80` (bus-powered, no remote wakeup), `MaxPower = 0xFA` (`250 × 2 = 500 mA`) | Live `lsusb -v` (`500mA`) |
| `0x05` (`0x0a–0x0b`) | `0x0008` (`08 00`) | Byte `0x0A = 0x08` (`USE_SERIAL_NUM`), `0x0B = 0x00` (no suspend/pull-down flags) | `/usr/include/libftdi1/ftdi.h:406` (`USE_SERIAL_NUM 0x08`) |
| `0x07` (`0x0e–0x0f`) | `0x0a9a` (`9a 0a`) | Manufacturer string ptr `0x9A` (`154`), byte len `0x0A` (`10`) | Direct byte offset (`AN_121`) |
| `0x08` (`0x10–0x11`) | `0x1ca4` (`a4 1c`) | Product string ptr `0xA4` (`164`), byte len `0x1C` (`28`) | Direct byte offset (`AN_121`) |
| `0x09` (`0x12–0x13`) | `0x12c0` (`c0 12`) | Serial string ptr `0xC0` (`192`), byte len `0x12` (`18`) | Direct byte offset (`AN_121`) |
| `0x0c` (`0x18–0x19`) | `0x0056` (`56 00`) | Chip type `0x56` = `93LC56` (`128 × 16-bit`, `256` B) | Sheet 11 `U6` (`93LC56BT-I/OT`) |
| `0x4d–0x51` (`0x9a–0xa3`) | `0x030a`, `0x0046`, `0x0054`, `0x0044`, `0x0049` | USB String Desc (`0a 03`) + `"FTDI"` UTF-16LE (`4600540044004900`) | Independent Python decode |
| `0x52–0x5f` (`0xa4–0xbf`) | `0x031c`, `0x0044`..`0x0053` | USB String Desc (`1c 03`) + `"Dual RS232-HS"` UTF-16LE (`4400750061006c002000520053003200330032002d0048005300`) | Independent Python decode |
| `0x60–0x68` (`0xc0–0xd1`) | `0x0312`, `0x004d`..`0x0049` | USB String Desc (`12 03`) + **`"MDP01SPI"`** UTF-16LE (`4d004400500030003100530050004900`) | Independent Python decode |
| `0x69` (`0xd2–0xd3`) | `0x0302` (`02 03`) | Empty string descriptor terminator (`len=2, type=0x03`) | Independent Python decode |
| `0x7f` (`0xfe–0xff`) | `0x3723` (`23 37`) | 16-bit FTDI EEPROM checksum (little-endian) | Independent Python checksum |

### 9.2 Independent Checksum Verification (`PASS`)

Verified via standalone Python script (not calling `mdp_eeprom_write_pilot`):
- Algorithm: `chk = 0xAAAA`; for each 16-bit LE word `0x00..0x7E`, `chk ^= w; chk = rotl16(chk, 1)`.
- **`mdp-01_orig_eeprom.bin` (`0xFF × 256`):** `stored = 0xffff`, `calc = 0xaaaa` (factory blank).
- **`mdp-01_preview_MDP01SPI.bin`:** `stored = 0x3723`, **`calc = 0x3723` (`match = True`)**.
- **Sensitivity test:** flipping 1 bit at byte `0xC0` (word `0x60`) changes checksum to **`0xb723`**.

### 9.3 Source-Code Review & Classification (`0 FAIL`, `4 WARNING`)

| ID | Status | Component / Lines | Finding |
|---|---|---|---|
| **S1** | **`PASS`** | Write calls (`354–366`) | Zero `ftdi_erase_eeprom` / zero bulk `ftdi_write_eeprom`. Uses `ftdi_write_eeprom_location(w, nw)` (`SIO_WRITE_EEPROM_REQUEST = 0x91`) in ascending order `w = 0..127` (skips unchanged words); **checksum word `0x7F` is written LAST**. |
| **S2** | **`PASS`** | Mandatory CLI & SHA locks (`199–271`) | Requires `--expected-orig-sha`, `--expected-img-sha`, `--serial`, `--bus`, `--dev`, and exact `--confirm-serial` for `--apply-write`; self-contained FIPS 180-4 SHA-256 locks both files identically. |
| **S3** | **`PASS`** | Bus exclusivity & pre-write check (`280–346`) | Enforces `nfound == 1` (`0403:6010`), exact `(bus, addr)`, `FTDI` / `Dual RS232-HS`, empty live `iSerial`, and full 256-byte `memcmp(live_orig, orig, 256) == 0` before any write. |
| **S4** | **`PASS`** | Readback verification (`369–395`) | Reads back all `128` words (`256` B), checks `mismatches == 0`, `rb_stored == rb_calc`, and `READBACK_SHA256 == exp_img_sha`. |
| **S5** | **`PASS`** | Serial descriptor parser (`111–137`) | Validates direct byte offset `>= 0x80`, even `len >= 2`, bounds `<= 254`, USB string header (`len`, `0x03`), `hi == 0x00`, printable ASCII `0x20..0x7E`. |
| **W1** | **`WARNING` (HUMAN-ONLY)** | `MDP-01` vs `MDP-02`/`03` isolation | Because **`MDP-01`, `MDP-02`, and `MDP-03` are 100% electronically identical** (`0403:6010`, `FTDI`, `Dual RS232-HS`, empty `iSerial`, `0xFF × 256`), **software CANNOT prove the single plugged-in board is `MDP-01`**. Operator must physically unplug `MDP-02` and `MDP-03`, verify `MDP-01`'s label/`0:8.3` port, and supply its live `(bus, dev)`. |
| **W2** | **`WARNING` (MINOR)** | Write timing (`354–366`) | Calls `ftdi_write_eeprom_location()` back-to-back without host-side `usleep()`, relying on FT2232H's internal polling of `93LC56BT` `T_WC` (~`5–6 ms`). Standard `libftdi1` usage and verified immediately by full readback; optional `10 ms` delay could be added in a future revision if desired. |
| **W3** | **`WARNING` (MINOR)** | Field assertions (`140–173`) | `validate_proposed_image()` explicitly checks `0x00–0x01`, `0x02–0x09`, `0x0E–0x13`, `0x18`, `0xFE–0xFF`, but relies on `--expected-img-sha` to freeze `0x0A` (`0x08`), `0x0B` (`0x00`), `0x0C–0x0D` (`0x0000`), `0x14–0x17` (`0x0000`), `0x19–0x99`, and `0xD2–0xFD`. Safe for `f24732bb...6307`; tighten before reusing for `MDP-02`/`MDP-03`. |
| **W4** | **`WARNING` (RECOVERY & POLISH)** | Recovery + minor code notes (`8,18–19,397–403`) | (a) Blank (`0xFF`) EEPROM reliably falls back to `0403:6010`, whereas an interrupted/corrupt checksum *usually* falls back or rejects custom config, though some hosts report descriptor hiccups until cleared via `ftdi_erase_eeprom()`/`FT_PROG` (worst case: external `XGecu T48` / `CS` isolation / `U6` removal, not currently confirmed on bench). (b) Line `397–403` prints `WARN` only and returns `0` if `ftdi_eeprom_decode()` fails (acceptable since raw SHA-256 already matched 100%). (c) Does not persist `readback.bin` to disk and requires manual replug to reload `U6`. (d) Header comments (`lines 8, 18–19`) still mention OpenSSL EVP and omit `libusb-1.0`. |

### 9.4 Final Verdict & Recommendation

- **Classification:** **`PASS with WARNINGs` (`0 FAIL`, `4 WARNING`).**
- **Recommendation:** Suitable for a **single-board `MDP-01` USB pilot (`MDP01SPI`)** **only after** the operator:
  1. Accepts the low residual recovery risk without an XGecu T48 on hand (noting word `0x7F` is written last and `MDP-01` is non-critical / disabled).
  2. Physically unplugs `MDP-02` and `MDP-03`, confirms only `MDP-01` is attached (`0:8.3`), and checks live `<BUS>:<DEV>` with `/usr/bin/lsusb -d 0403:`.
  3. Explicitly approves running `--dry-run` first, reviewing `DRY_RUN_OK`, and then executing `--apply-write --confirm-serial MDP01SPI`.
- **Gate status:** **CLOSED — zero writes performed.** Awaiting explicit operator approval.

---

## 10. M22.4.2 Final Writer Hardening Before `MDP-01` Pilot (`2026-12-30`, NO WRITES)

### 10.1 Critical `libftdi1 1.6~rc1-1build1` Bugs Caught & Fixed (Prior to Any Hardware Write!)

Inspecting the installed `/usr/share/doc/libftdi1-dev/html/ftdi_8c_source.html` revealed two defects in the M22.4 draft that would have failed unconditionally on `MDP-01`:

1. **`ftdi_write_eeprom_location()` cannot program `93LC56` config words (`ftdi.c:4616–4663`):** rejects `eeprom_addr < 0x80` (`-2`) **and** rejects `chip_type != 0x66` (`-6`), blocking every `93LC56` (`0x56`) word `0..127`. **Fix:** execute `libftdi1`'s exact MProg-traced init sequence (`ftdi_usb_reset()`, `ftdi_poll_modem_status()`, `ftdi_set_latency_timer(0x77)`, `ftdi.c:4689–4695`) followed by per-word `libusb_control_transfer(ftdi->usb_dev, FTDI_DEVICE_OUT_REQTYPE, SIO_WRITE_EEPROM_REQUEST, nw, (uint16_t)w, NULL, 0, ftdi->usb_write_timeout)` (strictly requiring `rc == 0`) in ascending order (checksum word `0x7F` written **last**).
2. **`ftdi_set_eeprom_buf()` alone leaves `ftdi->eeprom->size == 0` (`ftdi.c:3706, 3733`):** calling `ftdi_eeprom_decode()` directly after `ftdi_set_eeprom_buf()` would read `buf[-2]` / `buf[-1]` out of bounds. **Fix:** call `ftdi_read_eeprom()` (sets `ftdi->eeprom->size = 0x100`), confirm `ftdi_get_eeprom_buf()` matches the word-by-word readback byte-for-byte, and run `ftdi_eeprom_decode(ftdi, 1)` (fatal `return 1` on any error).

### 10.2 All Hardening Changes Applied (`mdp_eeprom_write_pilot.c`)

1. **Datasheet-grounded write-cycle handling (`T_WC`):** Per Microchip **DS20001794** (`93LC56B`, `128 × 16-bit`), self-timed word write cycle `T_WC = 6 ms max` (`4 ms typ`). Because `libftdi1`'s `ftdi_write_eeprom()` inserts zero host sleep (FT2232H handles `SIO_WRITE_EEPROM_REQUEST = 0x91` internally), the writer times every control transfer with `CLOCK_MONOTONIC`, sleeps **only the remaining margin** `(6000 - elapsed_us)` via `nanosleep()` (0 µs if transfer already took `>= 6 ms`), and immediately confirms each written word via `ftdi_read_eeprom_location()` before advancing to the next word. Logs `xfer_us_min`, `xfer_us_max`, `total_twc_wait_us`, and `per_word_verify_ok`.
2. **Mandatory persistent readback file (`--readback-out`):** Required with `--apply-write`; refused up front if the target already exists (`lstat`); written via `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW` mode `0600` + `fsync()` **even if readback verification fails** (for forensics).
3. **Fatal `libftdi1` decode failure:** Any failure in `ftdi_read_eeprom()`, `ftdi_get_eeprom_buf()`, buffer equality, or `ftdi_eeprom_decode(ftdi, 1)` exits `1` (non-zero), even when raw SHA-256 matches `100%`.
4. **Full 256-byte semantic validation (independent of SHA-256):** `validate_proposed_image()` now explicitly asserts `0x00–0x01 == 0x08` (`DRIVER_VCP`), `VID/PID/bcdDevice`, `0x08–0x09` power, `0x0A == 0x08` (`USE_SERIAL_NUM` only), `0x0B == 0x00`, `0x0C–0x0D == 0x00` (Groups 0–3 default `4 mA`), contiguous string descriptors starting at `0x9A` (`FTDI` / `Dual RS232-HS` / `<SERIAL>`), `0x14–0x17 == 0x00`, `0x18 == 0x56`, `0x19–0x99 == 0x00`, `0x02 0x03` terminator immediately after serial, trailing `..0xFD == 0x00`, and `0xFE–0xFF` checksum match.
5. **Stale comments & docs corrected:** Replaced `"OpenSSL EVP"` with self-contained FIPS 180-4 SHA-256, added `libusb-1.0` to build line, documented `libftdi1` workarounds, and corrected Section 9.1 (`0x0C–0x0D` vs `0x14–0x17`).
6. **Preserved strict guards:** `nfound == 1` (`0403:6010`), exact `(bus, addr)`, `FTDI` / `Dual RS232-HS`, empty live `iSerial`, full `memcmp(live_orig, orig, 256) == 0`, mandatory `--expected-orig-sha`, `--expected-img-sha`, and `--confirm-serial`.

### 10.3 Updated File Hashes (SHA-256)

| File | SHA-256 | Note |
|---|---|---|
| `mdp_eeprom_write_pilot.c` (M22.4 before) | `e8808daf755bf579587592a23255d15edab8be5fa0e245768140648a34c9ed02` | Superseded |
| **`mdp_eeprom_write_pilot.c` (M22.4.2 after)** | **`30485db3e23f8adedd15ba4afdef062d387ffe25ee4e3d43ac814af2d19795c6`** | Hardened source |
| **`mdp_eeprom_write_pilot` (binary)** | **`60fa6a2139d0cd3a5e3e9fcd79143d42dfbaca02e7be323da664a5ff433ef318`** | `gcc -O2 -Wall -Wextra -Werror` |
| `mdp-01_orig_eeprom.bin` (unchanged) | `3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546` | `0xFF × 256`, `ck=0xaaaa` |
| `mdp-01_preview_MDP01SPI.bin` (unchanged) | `f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307` | `stored=calc=0x3723` |

### 10.4 Validation Summary & Remaining Warnings

- **Build:** `gcc -O2 -Wall -Wextra -Werror` → `COMPILED_OK` (zero warnings).
- **Offline tests:** `--offline-validate` passed (`SEMANTIC_CHECK_OK`), plus **`18/18` negative/mutation tests passed** (`7` CLI/gate/multi-FTDI checks + `11` mutated-image tests with recomputed valid checksums & SHA-256).
- **Independent checksum re-check:** `orig` `0xaaaa` (`0xFF × 256`), `img` `0x3723 == 0x3723`, 1-bit flip at `0xC0` → `0xb723`.
- **Relevant regressions:** `test_m19_mdp_slot_registry` + `test_m18_lattice_ice40up5k_mdp` → **`24/24 OK` (`1.979 s`)**.
- **Resolved from M22.4.1:** **W2** (datasheet-grounded `T_WC` margin + per-word verify), **W3** (full 256-byte semantic checks), **W4b/d** (fatal decode failure, persistent `0600` readback file, stale comments), plus the two critical `libftdi1` API bugs caught before execution.
- **Remaining warnings:**
  - **W1 (HUMAN-ONLY):** `MDP-01`, `MDP-02`, and `MDP-03` remain electronically identical (`0xFF × 256`); software **cannot** verify the single attached board is `MDP-01`. Operator must physically unplug `MDP-02`/`03` and verify `MDP-01`'s label/`0:8.3` port.
  - **W4a/c (RECOVERY & REPLUG):** Blank `0xFF` reliably falls back to `0403:6010`; interrupted/invalid-checksum EEPROM rejects custom config (though some hosts report descriptor hiccups until erased via `ftdi_erase_eeprom()`/`FT_PROG`). External XGecu T48 + SOT-23-6 adapter + rework technician remains unconfirmed (`NOT ESTABLISHED`). Manual replug is still required for FT2232H to reload `U6` and expose `MDP01SPI`.
  - **W5 (FIRST-RUN LIVE PATH):** The new write-loop (`ftdi_usb_reset` → `SIO_WRITE_EEPROM_REQUEST` → `T_WC` wait → per-word verify → `ftdi_read_eeprom` + `ftdi_eeprom_decode`) is verified against installed `libftdi1` source/headers and `-Werror`, but **has not yet executed on hardware** (strictly zero writes performed).

### 10.5 Exact Proposed Hardware Procedure *(NOT EXECUTED — Requires Explicit Approval)*

1. **Operator isolates `MDP-01`:** Physically unplug `MDP-02` and `MDP-03`. Leave only `MDP-01` on a direct, stable USB cable (`0:8.3`). Confirm exactly one `0403:6010` device and read live `<BUS>` and `<DEV>` via `/usr/bin/lsusb -d 0403:`.
2. **Live read-only dry-run (confirm `DRY_RUN_OK`):**
   ```bash
   /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot \
     --bus <BUS> --dev <DEV> \
     --orig /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_orig_eeprom.bin \
     --image /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_preview_MDP01SPI.bin \
     --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 \
     --expected-img-sha f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307 \
     --serial MDP01SPI \
     --dry-run
   ```
3. **Single-board write (ONLY after explicit operator approval of Step 2 output):**
   ```bash
   /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot \
     --bus <BUS> --dev <DEV> \
     --orig /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_orig_eeprom.bin \
     --image /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_preview_MDP01SPI.bin \
     --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 \
     --expected-img-sha f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307 \
     --serial MDP01SPI \
     --apply-write --confirm-serial MDP01SPI \
     --readback-out /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-01_readback_MDP01SPI.bin
   ```
4. **Post-write verification:** Require `READBACK_PASS` (exit `0`), confirm `mdp-01_readback_MDP01SPI.bin` (`0600`) SHA-256 equals `f24732bb...6307`, replug `MDP-01`, verify `/usr/bin/lsusb -v -d 0403:6010`, sysfs `serial`, and `udevadm info` `ID_SERIAL_SHORT` all show `MDP01SPI`, verify both `:1.0` & `:1.1` rebind `ftdi_sio` (`ttyUSB*`), and **keep `MDP-01` disabled / discovery-only**.
5. **Gate status:** **CLOSED — zero writes performed.** Awaiting separate explicit operator approval.

### 10.6 M22.4.3 Live Read-Only Dry-Run Evidence (`2026-12-30T22:47+05:30`, `DRY_RUN_OK`)

- **Isolation pre-check:** `/usr/bin/lsusb -d 0403:` and sysfs confirmed **exactly 1** `0403:6010` device attached (`1-8.3`, `001:010`, `mfg=FTDI`, `prod=Dual RS232-HS`, `ser=<absent>`, `ttys=ttyUSB4,ttyUSB5`). `MDP-02` (`1-8.1`) and `MDP-03` (`1-10.1`) were physically unplugged.
- **Executed command (read-only, NO `--apply-write`):**
  `mdp_eeprom_write_pilot --bus 1 --dev 10 --orig .../mdp-01_orig_eeprom.bin --image .../mdp-01_preview_MDP01SPI.bin --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 --expected-img-sha f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307 --serial MDP01SPI --dry-run`
- **Result (`DRY_RUN_RC=0`):** `ORIG_SHA256` & `IMG_SHA256` matched, `SEMANTIC_CHECK_OK` (`all 256 bytes`), `LIVE_USB: 001:010 mfg='FTDI' prod='Dual RS232-HS' serial=''`, **`DRY_RUN_OK: live U6 matches backup byte-for-byte; zero writes performed.`**
- **Post-check:** `Bus 001 Device 010: ID 0403:6010` intact; `ftdi_sio` auto-reattached on `1-8.3:1.0` (`ttyUSB0`, freed when `MDP-03` was unplugged) and remained bound on `1-8.3:1.1` (`ttyUSB5`).
- **Remaining gate before `--apply-write`:** Keep `MDP-01` isolated at `1-8.3` (`001:010`), explicitly confirm physical `MDP-01` label (if not double-checked), acknowledge W4/W5 residual risk, and give separate explicit approval for `--apply-write --confirm-serial MDP01SPI --readback-out .../mdp-01_readback_MDP01SPI.bin`.

### 10.7 M22.4.4 Controlled `MDP-01` EEPROM Write Evidence (`2026-12-30T22:51+05:30`, `READBACK_PASS` — Replug Pending)

- **Authorization:** Operator explicitly confirmed the isolated board on `1-8.3` (`001:010`) is labelled `MDP-01`, approved writing `MDP01SPI`, and acknowledged residual risks W4 and W5.
- **Pre-write checks:** Writer source (`30485db3...95c6`), binary (`60fa6a21...f318`), orig backup (`3d6876a0...4546`), and preview image (`f24732bb...6307`) all matched; `--readback-out` absent; `FTDI_COUNT=1` at `1-8.3` (`001:010`, `0403:6010`, `FTDI` / `Dual RS232-HS`, `ser=<absent>`).
- **Executed write (`APPLY_WRITE_RC=0`):**
  - `mdp_eeprom_write_pilot --bus 1 --dev 10 --orig .../mdp-01_orig_eeprom.bin --image .../mdp-01_preview_MDP01SPI.bin --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 --expected-img-sha f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307 --serial MDP01SPI --apply-write --confirm-serial MDP01SPI --readback-out .../mdp-01_readback_MDP01SPI.bin`
  - `WRITE_DONE: wrote=128 per_word_verify_ok=128 xfer_us_min=3743 xfer_us_max=4105 total_twc_wait_us=268908 (T_WC_max=6000us)`
  - Note: USB control transfers took `3.74–4.11 ms` (matching `93LC56B`'s ~`4 ms` typ `T_WC`); `T_WC_max=6000 µs` margin added only ~`2.1 ms`/word (`268.9 ms` total).
- **Physical readback verification (`PASS`):**
  - Saved `mdp-01_readback_MDP01SPI.bin` (`-rw-------` `0600`, `256` B).
  - Independent `cmp` vs `mdp-01_preview_MDP01SPI.bin`: **`CMP_BYTE_EXACT_MATCH`**, SHA-256 **`f24732bbdf8bfe56d78d2c9090c34f67547f0691ff32358b62f6485bb33b6307`**, `mismatches=0`, `stored_ck=calc_ck=0x3723`.
  - `ftdi_read_eeprom()` + `ftdi_get_eeprom_buf()` + `ftdi_eeprom_decode(ftdi, 1)` passed (`0`): `0403:6010`, `0x0700`, `Bus Powered: 500 mA`, `FTDI` / `Dual RS232-HS` / **`MDP01SPI`**, `93x56`, `PNP: 1`, `Ch. A & B UART VCP`, `AL/AH/BL/BH 4 mA`.
- **Post-replug live USB/sysfs/`udevadm` verification (`PASS` — `2026-12-30T22:53+05:30`):**
  - Operator cycled `SW2` OFF→ON and physically unplugged/replugged `MDP-01` (`MDP-02`/`MDP-03` remained unplugged).
  - `/usr/bin/lsusb -v -d 0403:6010`: `Bus 001 Device 011: ID 0403:6010`, `bcdDevice 7.00`, `iManufacturer 1 FTDI`, `iProduct 2 Dual RS232-HS`, **`iSerial 3 MDP01SPI`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`.
  - Sysfs (`1-8.3`): `path=1-8.3 bus:dev=001:011 vid:pid=0403:6010 mfg=FTDI prod=Dual RS232-HS ser=MDP01SPI`.
  - `udevadm info` (`1-8.3`, `/dev/ttyUSB0`, `/dev/ttyUSB1`): `ID_SERIAL=FTDI_Dual_RS232-HS_MDP01SPI`, **`ID_SERIAL_SHORT=MDP01SPI`**.
  - Both FTDI interfaces bound `ftdi_sio`: `1-8.3:1.0` → `/dev/ttyUSB0` (`IF=00`), `1-8.3:1.1` → `/dev/ttyUSB1` (`IF=01`).
- **Status:** **`MDP-01` (`MDP01SPI`) PILOT COMPLETE & LIVE-VERIFIED.** **`MDP-02` & `MDP-03`:** **UNTOUCHED (unplugged).** `MDP-01` remains disabled/discovery-only in FPGA Nexus. Do **not** proceed to `MDP-02` or `MDP-03` without separate explicit operator approval.

---

## 11. M22.5 `MDP-02` (`MDP02RGB`) Identity Preparation & Live Dry-Run (`2026-12-30T22:58+05:30`, READ-ONLY)

- **Strict scope:** Preparation and read-only verification **only** (zero EEPROM writes/erases, zero `MDP-01`/`MDP-03` changes, zero FPGA/jumper/DB/`slots.json`/service/Git changes).
- **Live USB isolation check:** `FTDI_COUNT=1` (`Bus 001 Device 012: ID 0403:6010`, `path=1-8.1` matching `MDP-02`'s mapped port, `mfg=FTDI`, `prod=Dual RS232-HS`, `ser=<absent>`, `ttys=ttyUSB0,ttyUSB1`). *(W1 reminder: physical label `MDP-02` must be explicitly confirmed by operator before any write.)*
- **Original backup verified:** `mdp-02_orig_eeprom.bin` (`0600`, `256` B, all-`0xFF`, `stored=0xffff`, `calc=0xaaaa`, SHA-256 **`3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`**).
- **Proposed image generated offline (`0600`, NOT written):** `mdp-02_preview_MDP02RGB.bin` (`256` B, SHA-256 **`245aa58bb556803d63f628f5fadc26640a6b0d1d68e4d65d671949ba10bf525b`**, `stored=calc=0x2ba3`, 1-bit flip at `0xC0` → `0xaba3`).
  - **Only 6 bytes differ** vs. live-proven `mdp-01_preview_MDP01SPI.bin`: `0xCA` (`31→32`), `0xCC` (`53→52`), `0xCE` (`50→47`), `0xD0` (`49→42`), `0xFE` (`23→a3`), `0xFF` (`37→2b`). All other `250` bytes are identical.
- **Validated writer intact:** `mdp_eeprom_write_pilot.c` (`30485db3...95c6`), binary (`60fa6a21...f318`).
- **Offline + live dry-run results:**
  - `--offline-validate`: `SEMANTIC_CHECK_OK` (`all 256 bytes`), `OFFLINE_VALIDATE_OK`.
  - Live `--bus 1 --dev 12 --serial MDP02RGB --dry-run` (`DRY_RUN_RC=0`): `LIVE_USB: 001:012 mfg='FTDI' prod='Dual RS232-HS' serial=''`, **`DRY_RUN_OK: live U6 matches backup byte-for-byte; zero writes performed.`**
  - Post-check: `Bus 001 Device 012` intact (`iSerial 0`, `7.00`, `500mA`); `ftdi_sio` auto-reattached on `1-8.1:1.0` (`ttyUSB0`) and stayed bound on `1-8.1:1.1` (`ttyUSB1`).
- **Proposed future write command *(NOT EXECUTED — Requires Explicit Approval + Physical `MDP-02` Label Confirmation)*:**
  ```bash
  /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot \
    --bus 1 --dev 12 \
    --orig /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-02_orig_eeprom.bin \
    --image /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-02_preview_MDP02RGB.bin \
    --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 \
    --expected-img-sha 245aa58bb556803d63f628f5fadc26640a6b0d1d68e4d65d671949ba10bf525b \
    --serial MDP02RGB \
    --apply-write --confirm-serial MDP02RGB \
    --readback-out /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-02_readback_MDP02RGB.bin
  ```
- **Gate status:** **CLOSED for `MDP-02` write — zero writes performed.** **`MDP-03` remains untouched (unplugged).**

### 11.1 M22.6 Controlled `MDP-02` EEPROM Write Evidence (`2026-12-30T23:01+05:30`, `READBACK_PASS` — Replug Pending)

- **Authorization:** Operator explicitly confirmed the isolated board at `1-8.1` (`001:012`) is physically labelled `MDP-02`, approved writing `MDP02RGB`, and acknowledged residual risk W4.
- **Pre-write checks:** Writer source (`30485db3...95c6`), binary (`60fa6a21...f318`), orig backup (`3d6876a0...4546`), and preview image (`245aa58b...525b`) all matched; `--readback-out` absent; `FTDI_COUNT=1` at `1-8.1` (`001:012`, `0403:6010`, `FTDI` / `Dual RS232-HS`, `ser=<absent>`).
- **Executed write (`APPLY_WRITE_RC=0`):**
  - `mdp_eeprom_write_pilot --bus 1 --dev 12 --orig .../mdp-02_orig_eeprom.bin --image .../mdp-02_preview_MDP02RGB.bin --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 --expected-img-sha 245aa58bb556803d63f628f5fadc26640a6b0d1d68e4d65d671949ba10bf525b --serial MDP02RGB --apply-write --confirm-serial MDP02RGB --readback-out .../mdp-02_readback_MDP02RGB.bin`
  - `WRITE_DONE: wrote=128 per_word_verify_ok=128 xfer_us_min=3640 xfer_us_max=3965 total_twc_wait_us=285191 (T_WC_max=6000us)`
- **Physical readback verification (`PASS`):**
  - Saved `mdp-02_readback_MDP02RGB.bin` (`-rw-------` `0600`, `256` B).
  - Independent `cmp` vs `mdp-02_preview_MDP02RGB.bin`: **`CMP_BYTE_EXACT_MATCH`**, SHA-256 **`245aa58bb556803d63f628f5fadc26640a6b0d1d68e4d65d671949ba10bf525b`**, `mismatches=0`, `stored_ck=calc_ck=0x2ba3`.
  - `ftdi_read_eeprom()` + `ftdi_get_eeprom_buf()` + `ftdi_eeprom_decode(ftdi, 1)` passed (`0`): `0403:6010`, `0x0700`, `Bus Powered: 500 mA`, `FTDI` / `Dual RS232-HS` / **`MDP02RGB`**, `Checksum 2ba3`, `93x56`, `PNP: 1`, `Ch. A & B UART VCP`, `AL/AH/BL/BH 4 mA`.
  - *(Cosmetic note: writer's final printf literally says `MDP-01` in its generic message string; actual USB target was `001:012` at `1-8.1` and programmed serial is `MDP02RGB`.)*
- **Post-replug live USB/sysfs/`udevadm` verification (`PASS` — `2026-12-30T23:02+05:30`):**
  - Operator power-cycled/replugged `MDP-02` (`MDP-01`/`MDP-03` remained unplugged).
  - `/usr/bin/lsusb -v -d 0403:6010`: `Bus 001 Device 013: ID 0403:6010`, `bcdDevice 7.00`, `iManufacturer 1 FTDI`, `iProduct 2 Dual RS232-HS`, **`iSerial 3 MDP02RGB`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`.
  - Sysfs (`1-8.1`): `path=1-8.1 bus:dev=001:013 vid:pid=0403:6010 mfg=FTDI prod=Dual RS232-HS ser=MDP02RGB`.
  - `udevadm info` (`1-8.1`, `/dev/ttyUSB0`, `/dev/ttyUSB1`): `ID_SERIAL=FTDI_Dual_RS232-HS_MDP02RGB`, **`ID_SERIAL_SHORT=MDP02RGB`**.
  - Both FTDI interfaces bound `ftdi_sio`: `1-8.1:1.0` → `/dev/ttyUSB0` (`IF=00`), `1-8.1:1.1` → `/dev/ttyUSB1` (`IF=01`).
- **Status:** **`MDP-02` (`MDP02RGB`) COMPLETE & LIVE-VERIFIED.** **`MDP-01` (`MDP01SPI`)** complete/live-verified (unplugged). **`MDP-03`:** **UNTOUCHED (unplugged).** Do **not** prepare or program `MDP-03` without separate explicit approval.

---

## 12. M22.7 `MDP-03` (`MDP03DSP`) Identity Preparation & Live Dry-Run (`2026-12-30T23:06+05:30`, READ-ONLY)

- **Strict scope:** Preparation and read-only `--dry-run` **only** (zero EEPROM writes/erases, zero `MDP-01`/`MDP-02` changes, zero FPGA/jumper/DB/`slots.json`/service/Git changes).
- **Live USB isolation check:** `FTDI_COUNT=1` (`Bus 001 Device 014: ID 0403:6010`, `path=1-10.1` matching `MDP-03`'s mapped port, `mfg=FTDI`, `prod=Dual RS232-HS`, `ser=<absent>`, `ttys=ttyUSB0,ttyUSB1`). *(W1 reminder: physical label `MDP-03` must be explicitly confirmed by operator before any write.)*
- **Original backup verified:** `mdp-03_orig_eeprom.bin` (`0600`, `256` B, all-`0xFF`, `stored=0xffff`, `calc=0xaaaa`, SHA-256 **`3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546`**).
- **Proposed image generated offline (`0600`, NOT written):** `mdp-03_preview_MDP03DSP.bin` (`256` B, SHA-256 **`1262017228ee690993f582f8e201bb044873bfd378706636f203a63eda4523b1`**, `stored=calc=0x1ea3`, 1-bit flip at `0xC0` → `0x9ea3`).
  - **Only 6 bytes differ** vs. live-proven `mdp-01_preview_MDP01SPI.bin`: `0xCA` (`31→33`), `0xCC` (`53→44`), `0xCE` (`50→53`), `0xD0` (`49→50`), `0xFE` (`23→a3`), `0xFF` (`37→1e`). All other `250` bytes are identical.
- **Validated writer intact:** `mdp_eeprom_write_pilot.c` (`30485db3...95c6`), binary (`60fa6a21...f318`).
- **Offline + live dry-run results:**
  - `--offline-validate`: `SEMANTIC_CHECK_OK` (`all 256 bytes`), `OFFLINE_VALIDATE_OK`.
  - Live `--bus 1 --dev 14 --serial MDP03DSP --dry-run` (`DRY_RUN_RC=0`): `LIVE_USB: 001:014 mfg='FTDI' prod='Dual RS232-HS' serial=''`, **`DRY_RUN_OK: live U6 matches backup byte-for-byte; zero writes performed.`**
  - Post-check: `Bus 001 Device 014` intact (`iSerial 0`, `7.00`, `500mA`); `ftdi_sio` auto-reattached on `1-10.1:1.0` (`ttyUSB0`) and stayed bound on `1-10.1:1.1` (`ttyUSB1`).
- **Proposed future write command *(NOT EXECUTED — Requires Explicit Approval + Physical `MDP-03` Label Confirmation)*:**
  ```bash
  /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/ftdi_eeprom_mgr/mdp_eeprom_write_pilot \
    --bus 1 --dev 14 \
    --orig /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-03_orig_eeprom.bin \
    --image /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-03_preview_MDP03DSP.bin \
    --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 \
    --expected-img-sha 1262017228ee690993f582f8e201bb044873bfd378706636f203a63eda4523b1 \
    --serial MDP03DSP \
    --apply-write --confirm-serial MDP03DSP \
    --readback-out /home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_eeprom_backups/mdp-03_readback_MDP03DSP.bin
  ```
- **Gate status:** **CLOSED for `MDP-03` write — zero writes performed.**

### 12.1 M22.8 Controlled `MDP-03` EEPROM Write Evidence (`2026-12-30T23:07+05:30`, `READBACK_PASS` — Replug Pending)

- **Authorization:** Operator explicitly confirmed the isolated board at `1-10.1` (`001:014`) is physically labelled `MDP-03`, approved writing `MDP03DSP`, and acknowledged residual risk W4.
- **Pre-write checks:** Writer source (`30485db3...95c6`), binary (`60fa6a21...f318`), orig backup (`3d6876a0...4546`), and preview image (`12620172...23b1`) all matched; `--readback-out` absent; `FTDI_COUNT=1` at `1-10.1` (`001:014`, `0403:6010`, `ser=<absent>`).
- **Executed write (`APPLY_WRITE_RC=0`):**
  - `mdp_eeprom_write_pilot --bus 1 --dev 14 --orig .../mdp-03_orig_eeprom.bin --image .../mdp-03_preview_MDP03DSP.bin --expected-orig-sha 3d6876a0146de8576eb2395a858de1213d1b92c65b779df3a331cfd5a4584546 --expected-img-sha 1262017228ee690993f582f8e201bb044873bfd378706636f203a63eda4523b1 --serial MDP03DSP --apply-write --confirm-serial MDP03DSP --readback-out .../mdp-03_readback_MDP03DSP.bin`
  - `WRITE_DONE: wrote=128 per_word_verify_ok=128 xfer_us_min=3814 xfer_us_max=4155 total_twc_wait_us=264383 (T_WC_max=6000us)`
- **Physical readback verification (`PASS`):**
  - Saved `mdp-03_readback_MDP03DSP.bin` (`-rw-------` `0600`, `256` B).
  - Independent `cmp` vs `mdp-03_preview_MDP03DSP.bin`: **`CMP_BYTE_EXACT_MATCH`**, SHA-256 **`1262017228ee690993f582f8e201bb044873bfd378706636f203a63eda4523b1`**, `mismatches=0`, `stored_ck=calc_ck=0x1ea3`.
  - `ftdi_read_eeprom()` + `ftdi_get_eeprom_buf()` + `ftdi_eeprom_decode(ftdi, 1)` passed (`0`): `0403:6010`, `0x0700`, `Bus Powered: 500 mA`, `FTDI` / `Dual RS232-HS` / **`MDP03DSP`**, `Checksum 1ea3`, `93x56`, `PNP: 1`, `Ch. A & B UART VCP`, `AL/AH/BL/BH 4 mA`.
  - *(Cosmetic note: writer's final printf literally says `MDP-01` in its generic message string; actual USB target was `001:014` at `1-10.1` and programmed serial is `MDP03DSP`.)*
- **Post-replug live USB/sysfs/`udevadm` verification (`PASS` — `2026-12-30T23:08+05:30`):**
  - Operator power-cycled/replugged `MDP-03` (`MDP-01`/`MDP-02` remained unplugged).
  - `/usr/bin/lsusb -v -d 0403:6010`: `Bus 001 Device 015: ID 0403:6010`, `bcdDevice 7.00`, `iManufacturer 1 FTDI`, `iProduct 2 Dual RS232-HS`, **`iSerial 3 MDP03DSP`**, `bNumInterfaces 2`, `bmAttributes 0x80 (Bus Powered)`, `MaxPower 500mA`.
  - Sysfs (`1-10.1`): `path=1-10.1 bus:dev=001:015 vid:pid=0403:6010 mfg=FTDI prod=Dual RS232-HS ser=MDP03DSP`.
  - `udevadm info` (`1-10.1`, `/dev/ttyUSB0`, `/dev/ttyUSB1`): `ID_SERIAL=FTDI_Dual_RS232-HS_MDP03DSP`, **`ID_SERIAL_SHORT=MDP03DSP`**.
  - Both FTDI interfaces bound `ftdi_sio`: `1-10.1:1.0` → `/dev/ttyUSB0` (`IF=00`), `1-10.1:1.1` → `/dev/ttyUSB1` (`IF=01`).
- **Overall Phase 5 Status:** **ALL THREE BOARDS COMPLETE & LIVE-VERIFIED (`3/3`):**
  - `MDP-01` = **`MDP01SPI`** (checksum `0x3723`, SHA-256 `f24732bb...6307`, keep **disabled / discovery-only**)
  - `MDP-02` = **`MDP02RGB`** (checksum `0x2ba3`, SHA-256 `245aa58b...525b`)
  - `MDP-03` = **`MDP03DSP`** (checksum `0x1ea3`, SHA-256 `12620172...23b1`)
- **Next Phase (requires separate approval):** Reconnect all three boards (including a **USB port-swap test**), update `physical_slots.ftdi_serial` in `central.db` / `data/slots.json`, restart gateway/server, and verify live port-independent detection (keeping `MDP-01` disabled/discovery-only).

---

## 13. M22 Phase 6: Persistent USB Identity Registry Integration & Live 3-Way Port-Swap Verification (`2026-12-30T23:14+05:30`, COMPLETE)

- **Pre-change snapshot (`0600`):** `scratch/m22_phase6_pre_change/slots.json.bak` (`76d665467bc5db9705cde2d40665808dab9050b47dd4d7f893f27ecb5461151e`), `central.db.bak` (`3145cacf0b3455abae884b4f0fcf6dae5f55e954890d3abb7728182be6b76d88`); duplicate serial check `dup_serials: []`.
- **Registry update (ONLY `ftdi_serial` + `updated_at` changed; via `CentralStore.update_physical_slot()` + atomic `save_slot_registry_atomic()`):**
  - `mdp-01`: `None → MDP01SPI` (`enabled=False`, `programming_enabled=False`, `configuration_verified=False`, `usb_path=0:8.3`)
  - `mdp-02`: `None → MDP02RGB` (`enabled=True`, `programming_enabled=True`, `configuration_verified=False`, `usb_path=0:8.1`)
  - `mdp-03`: `None → MDP03DSP` (`enabled=True`, `programming_enabled=True`, `configuration_verified=True`, `usb_path=0:10.1`)
  - `data/slots.json` mode `0600`, **`DB_SLOTS_JSON_CONSISTENT=True`**.
- **Clean service restart (exact same argv; required so `server/app.py:1472` pushes `slot_registry_sync` without forging an HTTP admin session):**
  - `server.main`: `680629 → 716077` (`/health` `status: "ok"` over TLS)
  - `gateway.agent`: `680632 → 716079` (`slot_registry_sync` audit `id=362`: `outcome='ok'`, `slot_count=3`, `error=null`)
- **Live 3-way USB port-swap verification (`PASS`):**
  - Before updating `ftdi_serial`, all 3 slots stayed safely `offline` (`no_serial_stealing` fail-closed guard worked live!).
  - After updating `ftdi_serial` and syncing:
    - **`mdp-01` (`MDP01SPI`)**: old `0:8.3` → live swapped **`0:10.1` (`001:016`)**, `avail=unavailable`, `status=DISABLED`, `op=offline`, `enabled=False`, `prog=False`, `reserve_board` rejected (`slot_disabled`).
    - **`mdp-02` (`MDP02RGB`)**: old `0:8.1` → live swapped **`0:8.3` (`001:018`)**, `avail=available`, `status=AVAILABLE`, `op=operational`, `enabled=True`, `prog=True`.
    - **`mdp-03` (`MDP03DSP`)**: old `0:10.1` → live swapped **`0:8.1` (`001:017`)**, `avail=available`, `status=AVAILABLE`, `op=operational`, `enabled=True`, `prog=True`.
  - `list_unassigned_devices()`: **`[]`**.
- **Limitations / safety:** Zero EEPROM writes/erases, zero FPGA programming, zero jumper/TLS/auth/Git changes. Authenticated interactive browser rendering was not driven programmatically (no admin session forged); operator can refresh the web UI to view the updated slots.
