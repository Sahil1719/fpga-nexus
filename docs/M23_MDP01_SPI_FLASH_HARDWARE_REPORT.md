# M23 — MDP-01 `U37` (`Micron M25P80`) SPI Flash Hardware Verification Report

**Date:** 2026-12-31 (IST)  
**Target Board:** `MDP-01` (`Lattice iCE40UP5K-MDP-EVN Rev D`, FTDI serial **`MDP01SPI`**)  
**Flash Device:** `U37` — **Micron `M25P80`** (`8 Mb` / `1 MiB`, `16 × 64 KiB` sectors)  
**Programmer Path:** Onboard `U9` FT2232H Channel A via `iceprog` (`/home/sahiln/opt/ecp5/bin/iceprog`)  
**CRC Validator Reference Commit:** `34675da804c8c055e348f8f19a581d97e15ff147792fe496dc` (`fix(bitstream): validate iCE40 CRC-16`)  
**Overall Result:** **PASSED** *(hardware programming, full `1 MiB` readback, sector 2–15 preservation, `SW2` cold boot, and USB unplug/replug persistence verified; `MDP-01` remains disabled/discovery-only in the live system)*

> [!NOTE]
> **Scope boundary:** This milestone verified non-volatile SPI Flash programming manually on `MDP-01` only. `MDP-01` has **not** been enabled in `data/slots.json` or `central.db`, the live gateway/server services were not restarted, and the `Ice40SpiFlashAdapter` has **not** been implemented yet (see [M23_ICE40_SPI_FLASH_ADAPTER_DESIGN.md](M23_ICE40_SPI_FLASH_ADAPTER_DESIGN.md)).

---

## 1. Hardware Configuration & Jumper Positions

Operator-confirmed physical configuration of `MDP-01` immediately prior to programming (note `electronic_jumper_sense=false` — software cannot read jumper positions electronically):

| Control | Physical Position | Electrical Function |
|---|---|---|
| **`J19`** | Vertical (`1–3`, `2–4`) | `PROG FLASH` — connects `U9` FT2232H Ch. A directly to `U37` `M25P80` and enables master SPI boot |
| **`J28`** | `1–2` shorted | Connects `M25P80_CSn ↔ iCE_SS` (`U37` `CS#`) |
| **`SW5-1`** | `OFF` (`LEFT`) | Selects `U3` as the sole master-boot FPGA target via `U41`/`U42` mux |
| **`SW5-2`** | `ON` (`RIGHT`) | Selects `U3` as the sole master-boot FPGA target via `U41`/`U42` mux |
| **`J17`** | `9–10` | Holds `U4` in reset (prevents shared-bus contention) |
| **`J25`** | `11–12` | Holds `U1` in reset (prevents shared-bus contention) |
| **`J26`** | `1–2` shorted | Connects `CRSTb_C ↔ CRSTb` for `U3` (`3–4` open; `D13` RGB unused for this image) |
| **`J27`** | `9–10` | Holds `U2` in reset (prevents shared-bus contention) |
| **`J23`** | `2–3` | Routes onboard `27.000 MHz` oscillator (`U14`) to `OSC_CLK` |
| **`SW2`** | `ON` | Main power switch (cycled `OFF → 2 s → ON` for cold-boot test) |
| **`SW9`** | All `OFF` | Auxiliary switches disabled |

**Key `U37` signal path (Rev D schematic):** `U9` FT2232H Ch. A (`VCCIO=VCC3V3`) drives `ADBUS0` (`SCK`), `ADBUS1` (`MOSI`), `ADBUS2` (`MISO`), `ADBUS4` (`CS#` via `J28 1–2`), `ADBUS6` (`CDONE`), and `ADBUS7` (`CRSTb`). No intermediate level shifters sit between `U9` and `U37`. Because `J26` pins `7–8` (`CDONE_C ↔ CDONE`) remain open, `iceprog` prints `cdone: high` even during reset; physical `D12` (`DONE_C`) is the authoritative done indicator.

---

## 2. USB Identity & Bus/Device Addresses

| Phase | Sysfs Topology | Bus:Dev | VID:PID | Serial | Interface Bindings |
|---|---|---|---|---|---|
| Pre-write preflight & JEDEC (`-t`) | `1-8.1` | `001/022` | `0403:6010` | `MDP01SPI` | `1-8.1:1.0` unbound, `1-8.1:1.1` `ftdi_sio:ttyUSB1` |
| Write (`-i 64 -v`) & readback (`-R 1M`) | `1-8.1` | `001/022` | `0403:6010` | `MDP01SPI` | Ch. A claimed by `iceprog` (`MDP01SPI_COUNT=1`) |
| Post-replug persistence check | `1-8.1` | **`001/025`** | `0403:6010` | `MDP01SPI` | `1-8.1:1.0` `ftdi_sio:ttyUSB0`, `1-8.1:1.1` `ftdi_sio:ttyUSB1` |

Other boards observed during preflight (distinct serials, untouched): `MDP02RGB` (`1-10.1`, `001/020`), `MDP03DSP` (`1-8.3`, `001/021`). After the operator's unplug/replug check on `MDP-01`, only `MDP01SPI` was enumerated (`Bus:Dev` shifted from `001/022` to `001/025`, confirming why serial-first live resolution is mandatory).

---

## 3. Exact Commands Executed

All commands resolved `MDP01SPI` live immediately before execution (`count == 1`). No bulk erase (`-b`), skip-verify (`-X`), no-erase (`-n`), explicit larger erase (`-e`), write-protect clear (`-p`), or unsupported subsector erase (`-i 4` / `-i 32`) flags were used.

```bash
# 1. Read-only JEDEC ID verification (pre-write)
/home/sahiln/opt/ecp5/bin/iceprog -d d:001/022 -I A -t

# 2. Controlled 2-sector Flash write + built-in verify
/home/sahiln/opt/ecp5/bin/iceprog -d d:001/022 -I A -i 64 -v \
  projects/ice40up5k_mdp_blink/u3_led_blink.bin

# 3. Full 1 MiB readback verification (saved to new off-repo 0600 file)
/home/sahiln/opt/ecp5/bin/iceprog -d d:001/022 -I A -R 1M \
  <protected_backup_dir>/mdp-01_u37_post_blink_readback.bin
```

### Key Tool Output Excerpts

- **JEDEC probe (`RC=0`):** `flash ID: 0x20 0x20 0x14 0x10 0x00 0x00 ...` (`Micron M25P80`, `1 MiB`)
- **Write log (`RC=0`, `SWP: All sectors unprotected`):**
  ```text
  read flash ID..
  flash ID: 0x20 0x20 0x14 0x10 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00
  erase 64kB sector at 0x000000..
  erase 64kB sector at 0x010000..
  programming..
  reading..
  VERIFY OK
  cdone: high
  Bye.
  ```
- **Readback (`RC=0`):** `1,048,576` bytes read cleanly (`0%` → `99%` → `done.`).

---

## 4. Original, Image, and Post-Write SHA-256 Hashes

All raw backup binaries remain stored **outside the Git repository** in `0700` directories with `0600` (working backups/readback) and `0400` (archival copy 3) permissions.

| Artifact | Size (Bytes) | Mode | SHA-256 |
|---|---:|---|---|
| `mdp-01_u37_m25p80_orig_read1.bin` | `1,048,576` | `0600` | `f2fd2fa790f42addb60a53a7a66d3ab72f19a581d97e15ff14779dbb2f02050b` |
| `mdp-01_u37_m25p80_orig_read2.bin` | `1,048,576` | `0600` | `f2fd2fa790f42addb60a53a7a66d3ab72f19a581d97e15ff14779dbb2f02050b` |
| `mdp-01_u37_m25p80_orig_archive_copy3.bin` | `1,048,576` | `0400` | `f2fd2fa790f42addb60a53a7a66d3ab72f19a581d97e15ff14779dbb2f02050b` |
| `projects/ice40up5k_mdp_blink/u3_led_blink.bin` | `104,090` | repo | `bc93f851fd15afcd879cda9d45cacb6167e8198fe1d137a93ed95012483b963e` |
| `mdp-01_u37_post_blink_readback.bin` | `1,048,576` | `0600` | `d3e9132c0f86e2338cbc145dd27f5b7a2e57bb737380b09958fbb86f1093a164` |

Post-check confirmed all three original `1 MiB` backups remained unchanged (`f2fd2fa7...050b`).

---

## 5. Sector Erase Boundaries

Micron `M25P80` supports `64 KiB` sector erase (`0xD8`) and does **not** support `4 KiB` or `32 KiB` subsector erase opcodes. For `rw_offset=0`, `file_size=104,090` (`0x1969A`), and `-i 64` (`block_size=0x10000`):

- `begin_addr = 0x000000`
- `end_addr = 0x020000` (exclusive)

| Sector Range | Address Span | Size | Operation |
|---|---|---:|---|
| Sector `0` | `0x000000–0x00FFFF` | `65,536` B | Erased (`0xD8`) & programmed (`u3_led_blink.bin` bytes `0..65,535`) |
| Sector `1` (used) | `0x010000–0x019699` | `38,554` B | Erased (`0xD8`) & programmed (`u3_led_blink.bin` bytes `65,536..104,089`) |
| Sector `1` (tail) | `0x01969A–0x01FFFF` | `26,982` B | Erased, left `0xFF` |
| Sectors `2–15` | `0x020000–0x0FFFFF` | `917,504` B | **Untouched** (preserved from original Flash image) |

Erase log confirmed `ERASE_64KB_COUNT=2` (`0x000000` and `0x010000` only).

---

## 6. Full `1 MiB` Readback Comparison Evidence

Offline Python comparison of `mdp-01_u37_post_blink_readback.bin` against `u3_led_blink.bin` and `mdp-01_u37_m25p80_orig_read1.bin`:

| Check | Result | Detail |
|---|---|---|
| Total readback length | **PASS** | `1,048,576` B |
| `Region 0` (`0x000000–0x019699`) | **PASS** | `104,090 / 104,090` B match `u3_led_blink.bin` identically |
| Sector `1` tail (`0x01969A–0x01FFFF`) | **PASS** | `26,982 / 26,982` B are `0xFF` |
| Sectors `2–15` (`0x020000–0x0FFFFF`) | **PASS** | `917,504 / 917,504` B match `orig_read1.bin` identically (`Region 1` and empty sectors `12–15` preserved) |
| `0x05 0x00` page-start artifact check | **PASS** | **`0 / 406`** full 256-byte pages in `0x000000–0x019500` start with `0x05 0x00` *(confirms `iceprog` does not reproduce the pre-existing `Region 0` corruption)* |
| Validator CRC-16-CCITT (`34675da`) | **PASS** | `parse_ice40_bin_header(post[:104090])` → `sync_word_offset=4`, `crc_reset_offset=10`, `crc16_ccitt=45082` (`0xB01A`) |

*Historical note:* Before this write, `MDP-01`'s original `Region 0` (`0x000000–0x019699`) contained a corrupted `U3` blink image (`stored=0x1866`, `calc=0x9a8f`) with `0x05 0x00` (`RDSR` opcode + idle status byte) at bytes `0–1` of all `406` full 256-byte pages. That finding drove the M23 CRC-16 validator fix (`34675da`). The root cause of the original pre-backup corruption remains unknown.

---

## 7. Physical Cold-Boot & Persistence Observations

| Test | Operator Observation | Status |
|---|---|---|
| `SW2` power cycle (`OFF → 2 s → ON`) | `D12` (`DONE_C`) **ON**; `D7` (Red) and `D2` (Green) **blinking alternatingly**; `U1` `D1` **OFF** | **PASSED** |
| USB cable unplug / replug | Alternating `D7`/`D2` blink resumed automatically with `D12` **ON** and `U1` `D1` **OFF** (no `iceprog` re-run) | **PASSED** |
| Post-replug USB re-enumeration | `MDP01SPI` enumerated cleanly at `1-8.1` (`001/025`); both FTDI interfaces bound to `ftdi_sio` (`ttyUSB0`, `ttyUSB1`) | **PASSED** |

*(Note: Full `SW2` power cycling was used because `iceprog` exits with `0xB9` Deep Power-Down unless `-k` is passed.)*

---

## 8. Recovery Procedure (Original `1 MiB` Backup)

To restore `MDP-01`'s `U37` Flash to its exact pre-experiment contents (`f2fd2fa7...050b`):

1. Resolve `MDP01SPI`'s **current** `Bus:Dev` via sysfs (`count == 1`; never assume `001/022` or `001/025`).
2. Verify `mdp-01_u37_m25p80_orig_read1.bin` SHA-256 equals `f2fd2fa790f42addb60a53a7a66d3ab72f19a581d97e15ff14779dbb2f02050b`.
3. Verify JEDEC ID (`-t`) returns `0x20 0x20 0x14`.
4. Restore all 16 sectors (`0x000000–0x0F0000`) with `-i 64` (no `-b`, `-X`, `-i 4`, or `-i 32`):
   ```bash
   /home/sahiln/opt/ecp5/bin/iceprog -d d:<LIVE_BUS>/<LIVE_DEV> -I A -i 64 -v \
     <protected_backup_dir>/mdp-01_u37_m25p80_orig_read1.bin
   ```
5. Read back the full `1 MiB` image to a new `0600` file via `-R 1M` and confirm SHA-256 equals `f2fd2fa790f42addb60a53a7a66d3ab72f19a581d97e15ff14779dbb2f02050b`.

---

## 9. Known Limitations & Outstanding Gateway Integration Work

1. **`MDP-01` remains disabled / discovery-only** in `common/mdp_configs.py`, `data/slots.json`, and `central.db` (`enabled=false`, `programming_enabled=false`, `supported_programming_methods=()`).
2. **No electronic jumper sensing:** Software cannot verify `J19` vertical, `J28=1-2`, `SW5=(OFF,ON)`, or `J17/J25/J27` reset shunts; `configuration_verified` must remain a manual operator attestation.
3. **`cdone` readout caveat:** With `J26` `7–8` open, `iceprog` prints `cdone: high` during reset — software cannot prove FPGA boot completion; cold-boot verification requires user confirmation.
4. **Deep Power-Down (`0xB9`):** `iceprog` powers down `M25P80` on exit without `-k`, so a soft reset alone may not boot `U3` without a full `SW2` power cycle (or omitting/reversing `0xB9`).
5. **`ftdi_sio` Channel A detachment:** `iceprog` leaves `1-8.1:1.0` unbound until replug (`1-8.1:1.1` remains bound); harmless to serial discovery and subsequent `iceprog` runs.
6. **Pre-existing TLS test error:** Unrelated `tests/test_step_e3a_tls_validation.py::test_fullchain_accepted_and_missing_intermediate_rejected` fails under Python 3.14 / OpenSSL 3.5+ (`Missing Authority Key Identifier`).
7. **Outstanding work before enabling `MDP-01` in FPGA Nexus:**
   - Implement and unit-test `Ice40SpiFlashAdapter` per [M23_ICE40_SPI_FLASH_ADAPTER_DESIGN.md](M23_ICE40_SPI_FLASH_ADAPTER_DESIGN.md).
   - Keep `iceprog_cram_s` (`Ice40IceprogAdapter`) completely unchanged for `MDP-02` and `MDP-03`.
   - Perform mocked failure-path tests, dry-run validation, and a separately approved browser-dispatched live test on `MDP-01` before enabling its slot.
