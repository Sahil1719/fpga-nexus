# M23 — Technical Design Proposal: `Ice40SpiFlashAdapter`

**Status:** **PROPOSAL ONLY — NOT IMPLEMENTED**

**Date:** 2026-12-31 (IST)

**Target Profile:** `mdp_spi_flash` (`MDP-01` / `MDP01SPI`, `U37` Micron `M25P80`, `1 MiB`, intended boot target `U3`)

**Unchanged Profiles:** `mdp_u3_rgb_led` (`MDP-02`) and `mdp_u1_display` (`MDP-03`) keep **`iceprog_cram_s`** / **`Ice40IceprogAdapter`** (`iceprog -S`) completely untouched.

---

## 1. Goals & Non-Goals

### Goals
- Add a dedicated, fail-closed programming adapter (`Ice40SpiFlashAdapter`, method ID `iceprog_spi_flash_64k`, adapter ID `ice40_spi_flash`) for persistent `U37` Micron `M25P80` programming via FT2232H Channel A.
- Guarantee every run verifies unique FTDI identity, resolves a fresh live `Bus:Dev`, holds the per-board exclusive lock end-to-end, checks JEDEC ID, validates bitstream CRC-16-CCITT (`34675da`), restricts erase strictly to `64 KiB` sectors (`-i 64`), snapshots pre-write Flash state, verifies full `1 MiB` readback + untouched sector preservation, records complete audit metadata, and leaves recovery artifacts intact on failure.

### Non-Goals
- Do **not** modify `build_iceprog_command()` or `Ice40IceprogAdapter` (they stay strictly volatile `-S` only).
- Do **not** support bulk erase (`-b`), unsupported subsector erases (`-i 4`, `-i 32`), skip-verify (`-X`), no-erase (`-n`), or automatic write-protect clearing (`-p`).
- Do **not** auto-enable `mdp-01` or claim electronic jumper verification (`electronic_jumper_sense` stays `false`).
- Do **not** touch `PYNQ-Z2`, `ECP5-5G Versa`, `Shrike-lite`, `MDP-02`, or `MDP-03` workflows.

---

## 2. Architecture & Integration Points

| File (Future Implementation) | Planned Change |
|---|---|
| `common/mdp_configs.py` | Keep `mdp_spi_flash` unchanged during initial adapter merge; only after approval add `"iceprog_spi_flash_64k"` to `supported_programming_methods` (gated separately per slot in `slots.json`/`central.db`). |
| `gateway/services/programmer.py` | Add `Ice40SpiFlashAdapter`, command builders (`build_iceprog_jedec_command`, `build_iceprog_readback_command`, `build_iceprog_spi_flash_command`), and dispatch branch keyed strictly on explicit slot method `"iceprog_spi_flash_64k"` (never inferred from `profile.programmer_kind == "ice40_iceprog"`). |
| `gateway/services/programmer.py` (`_verification_scope_for_profile`) | Add SPI Flash-specific scope string documenting JEDEC + `-i 64` + full `1 MiB` readback + untouched-sector check + cold-boot manual confirmation (`SW2` cycle). |
| `tests/test_m23_ice40_spi_flash_adapter.py` | Mocked unit tests covering every gate, failure mode, rollback-artifact preservation, and non-regression of `iceprog_cram_s`. |

### Explicit Dispatch Separation (Zero Risk to `MDP-02` / `MDP-03`)

- Existing `build_iceprog_command()` keeps its hard guard rejecting any `programming_mode != "sram"` and emitting `-S`.
- `FPGAProgrammer.program()` routes to `_ICE40_SPI_FLASH_ADAPTER` **only when all of the following hold**:
  1. `slot_inst is not None` and `slot_inst.configuration_profile == "mdp_spi_flash"`.
  2. `slot_inst.enabled is True` and `slot_inst.programming_enabled is True`.
  3. `"iceprog_spi_flash_64k" in slot_inst.supported_programming_methods`.
  4. `request.programming_method` (or slot default when unambiguous) equals `"iceprog_spi_flash_64k"`.
  5. `slot_inst.ftdi_serial` is non-empty (no `usb_path`-only or unpinned SPI Flash writes).
- Slots with `"iceprog_cram_s"` (`MDP-02`, `MDP-03`) continue to route strictly to `_ICE40_ADAPTER` (`-S`), and any attempt to send `"iceprog_spi_flash_64k"` to `MDP-02`/`MDP-03` or `"iceprog_cram_s"` to `MDP-01` fails closed with `programming_method_unavailable`.

---

## 3. Command Builders (Strict Allowlist, `shell=False`)

All three commands use validated `d:<BBB>/<DDD>` (`build_iceprog_device_arg(busdev_num=...)`) and fixed `-I A` (FT2232H Channel A):

1. **JEDEC probe:**
   ```text
   [executable, "-d", "d:BBB/DDD", "-I", "A", "-t"]
   ```
2. **Full `1 MiB` read (pre-write snapshot & post-write readback):**
   ```text
   [executable, "-d", "d:BBB/DDD", "-I", "A", "-R", "1M", out_path]
   ```
3. **Sector-aligned SPI Flash write (fixed `64 KiB`):**
   ```text
   [executable, "-d", "d:BBB/DDD", "-I", "A", "-i", "64", "-v", bitstream_path]
   ```

Hard invariants asserted before running subprocesses:
- Reject any invocation containing `-b`, `-X`, `-n`, `-e`, `-p`, `-S`, `-Q`, `-i 4`, or `-i 32`.
- Verify `0 < bitstream_size <= 0x100000` (and optional configurable max sector boundary, default `0x020000` / `2` sectors for standard `iCE40UP5K` bitstreams, preventing accidental overwrite of `Region 1`!).

---

## 4. End-to-End Execution Pipeline

1. **Slot & method gate** (before locking): verify `slot_inst`, `configuration_profile == "mdp_spi_flash"`, `enabled`, `programming_enabled`, `"iceprog_spi_flash_64k"`, and non-empty `ftdi_serial`.
2. **Bitstream validation** (`validate_bitstream_for_board`):
   - Safe path, `.bin` extension, size `100,000–120,000` B, optional `expected_sha256`.
   - Token-aware preamble parsing & CRC-16-CCITT verification (`common/bitstream.py` commit `34675da`: `0x7EAA997E`, `0x51 0x00`, unique `0x01 0x05`, `0x22 <hi> <lo>`, `0x01 0x06 0x00`).
   - Compute expected sector erase plan: `begin_addr = 0`, `end_addr = (size + 0xFFFF) & ~0xFFFF`, `expected_erases = [0x000000, ..., end_addr - 0x10000]`.
3. **Exclusive board lock:** `acquire_board_lock(resolved_bid, self.locks_dir)` wraps **steps 4–9 atomically** so no concurrent scan/job/probe can touch `MDP01SPI` mid-flash.
4. **Live USB identity resolution:**
   - Call scanner filtering by `slot_inst.ftdi_serial` (`match_device_to_slot`).
   - Require **exactly one** matching `0403:6010` device; fail closed with `ambiguous_usb_device` or `usb_mismatch`.
   - Reject conflicting `request.ftdi_serial` or `request.busdev_num`.
   - Capture live `prog_busdev` (`BBB/DDD`) and diagnostic `usb_path`.
5. **JEDEC identification:**
   - Run `iceprog -d d:BBB/DDD -I A -t`.
   - Require `rc == 0` and exact `M25P80` prefix `0x20 0x20 0x14` (configurable allowlist defaulting to `("0x20", "0x20", "0x14")`).
   - Fail closed on `0xFF`, `0x00`, timeout, or mismatch (`spi_jedec_mismatch`).
   - Abort cleanly if status output shows write protection bits set (do not auto-pass `-p`).
6. **Pre-write `1 MiB` snapshot:**
   - Run `-R 1M` into `<jobs_dir>/<job_id>/pre_write_1m.bin` (`0600` inside `0700` dir) and record `pre_write_sha256`.
   - Enforce `len == 1,048,576`. This snapshot serves as both (a) the dynamic baseline for checking untouched sectors `end_addr..0x0FFFFF` and (b) the exact recovery source if the write is interrupted.
   - *(Note: never overwrite the archival M23 original backups.)*
7. **Controlled `64 KiB` write + built-in verify:**
   - Run `iceprog -d d:BBB/DDD -I A -i 64 -v <bitstream_path>`.
   - Require `rc == 0`, not timed out, exact stderr erase addresses matching `expected_erases` (no extra or missing sectors), and `"VERIFY OK"` marker present.
   - Fail with `spi_write_timeout`, `spi_write_failed`, or `spi_erase_footprint_mismatch` otherwise.
8. **Full `1 MiB` post-write readback & byte-for-byte check:**
   - Run `-R 1M` into `<jobs_dir>/<job_id>/post_write_1m.bin` (`0600`) and record `post_readback_sha256`.
   - Verify all four invariants:
     1. `len(post) == 1,048,576`
     2. `post[0 : len(img)] == img`
     3. `post[len(img) : end_addr] == b"\xff" * (end_addr - len(img))`
     4. `post[end_addr : 0x100000] == pre[end_addr : 0x100000]`
     5. Re-validate `parse_ice40_bin_header(post[:len(img)])` CRC-16 matches `bit_meta` CRC.
   - Fail with `spi_readback_mismatch` or `spi_sector_preservation_failed` on any mismatch.
9. **Finalize & manual cold-boot status:**
   - Set `hardware_test_status = "requires_user_confirmation"` (instructing full `SW2` `OFF → 2 s → ON` cold boot due to `0xB9` Deep Power-Down and `J26` `7–8` open `CDONE` caveat).
   - Never automatically mark the design physically verified.

---

## 5. Failure Detection & Recovery Strategy

| Failure Condition | Error Code | Automatic Action | Recovery Path |
|---|---|---|---|
| Slot disabled / wrong config / missing `ftdi_serial` | `slot_disabled` / `programming_method_unavailable` / `invalid_usb_selector` | Abort before lock | No Flash touched |
| `0` or `>1` USB matches for `ftdi_serial` | `usb_mismatch` / `ambiguous_usb_device` | Abort before JEDEC | No Flash touched |
| Bad bitstream size / CRC / SHA-256 | `bitstream_crc_mismatch` / `invalid_bitstream_crc` / `sha256_mismatch` | Abort before lock | No Flash touched |
| JEDEC mismatch / `0xFF` / `0x00` / probe timeout | `spi_jedec_mismatch` | Abort before snapshot/write | Check `J19`, `J28`, `SW5`, `J17/J25/J27` |
| Write-protection set (`SR` `BP0–BP2`) | `spi_write_protected` | Abort before erase | Operator review (no blind `-p`) |
| Pre-write snapshot fails or wrong size | `spi_backup_failed` | Abort before erase | No Flash touched |
| Erase footprint differs from `expected_erases` | `spi_erase_footprint_mismatch` | Stop immediately; preserve `pre_write_1m.bin` | Inspect Flash; explicit admin restore |
| Write nonzero exit or timeout | `spi_write_failed` / `spi_write_timeout` | Stop immediately (no blind retry); retain `pre_write_1m.bin` + logs | Admin-triggered restore using `pre_write_1m.bin` |
| Post-write readback mismatch or sector `2–15` changed | `spi_readback_mismatch` / `spi_sector_preservation_failed` | Stop immediately; retain `pre_write_1m.bin` and `post_write_1m.bin` | Admin-triggered restore using `pre_write_1m.bin` (verify SHA-256 matches `pre_write_sha256`) |

**No automatic retry loop:** Retrying erase/write blindly after a partial failure risks compounding wear or masking bus contention. Recovery uses an explicit admin-initiated restore operation (or the documented CLI command against `pre_write_1m.bin` / `orig_read1.bin`), reusing the same lock + JEDEC + `-i 64` + full `-R 1M` SHA-256 verification.

---

## 6. Audit Logging Schema

Extend `response["programming"]` passed to `self._write_audit_log(response)` with:

```json
{
  "tool": "iceprog",
  "adapter": "ice40_spi_flash",
  "programming_method": "iceprog_spi_flash_64k",
  "executable": "/home/sahiln/opt/ecp5/bin/iceprog",
  "ftdi_serial": "MDP01SPI",
  "busdev_num": "001/025",
  "usb_path": "pci-0000:00:14.0-usb-0:8.1",
  "ftdi_channel": 0,
  "jedec_id": "20 20 14",
  "erase_block_kb": 64,
  "expected_erased_sectors": ["0x000000", "0x010000"],
  "actual_erased_sectors": ["0x000000", "0x010000"],
  "image_sha256": "...",
  "image_crc16_ccitt": "0xb01a",
  "pre_backup_path": "<jobs_dir>/<job_id>/pre_write_1m.bin",
  "pre_backup_sha256": "...",
  "post_readback_sha256": "...",
  "sector_tail_ff_ok": true,
  "untouched_sectors_preserved": true,
  "cold_boot_note": "Full SW2 power cycle required (iceprog sends 0xB9 Deep Power-Down on exit)",
  "return_code": 0,
  "timed_out": false
}
```

Ensure backup/readback files respect `0700`/`0600` permissions and existing retention cleanup rules so private Flash dumps are never exposed to standard users or served over HTTP.

---

## 7. Timeout & Operational Considerations

- Default timeout for `iceprog_spi_flash_64k`: **`120 s`** (observed live: ~`13 s` total for JEDEC + `2 × 64 KiB` erase + `104 KiB` write/verify + `1 MiB` readback, plus `~5–8 s` for pre-write `1 MiB` snapshot = `~20 s` typical, leaving wide margin).
- **Power-cycle note:** Optional `-k` (skip `0xB9` Deep Power-Down) can be evaluated later only if automated `CRSTb`-pulse warm-reboots are desired; leaving default `0xB9` matches the verified M23 hardware run and keeps `M25P80` low-power until `SW2` power cycle.
- **Unbound Channel A:** Expected after every `iceprog` call; does not affect `ftdi_serial` discovery (`ttyUSB` Ch. B stays bound).
- **Jumper attestation:** Admin UI must continue displaying the `MDP-01` jumper checklist (`J19` vertical, `J28=1-2`, `SW5=(OFF,ON)`, `J17/J25/J27` holding `U1/U2/U4` in reset) because `electronic_jumper_sense=false`.

---

## 8. Phased Implementation & Verification Plan

1. **Phase 1 (Software only):** Implement `Ice40SpiFlashAdapter` + strict unit tests with mocked command runner (all success + failure paths, embedded flag-injection guards, `iceprog_cram_s` regression unchanged). Keep `mdp-01` disabled.
2. **Phase 2 (Dry-run / read-only live):** Exercise live `MDP01SPI` identity resolution + JEDEC probe + `-R 1M` snapshot through the adapter in read-only mode (no erase/write).
3. **Phase 3 (Controlled pilot, separate approval):** Enable `iceprog_spi_flash_64k` on `mdp-01` only, dispatch `u3_led_blink.bin` from the Admin/Web UI, verify audit log + full readback + untouched sectors `2–15` + `SW2` cold boot.
4. **Phase 4 (Optional recovery endpoint):** Add an admin-only restore action to flash back a verified `pre_write_1m.bin` snapshot if ever needed.

---

## 9. Integration with Universal Automatic Board Cleanup on Release

Updated per the finalized M24 cleanup policy (see [M24_UNIVERSAL_BOARD_CLEANUP_ARCHITECTURE.md](M24_UNIVERSAL_BOARD_CLEANUP_ARCHITECTURE.md)):

- **Adapter cleanup hook (`cleanup_spi_flash`):** `Ice40SpiFlashAdapter` exposes a separate, strictly scoped cleanup entrypoint (`job_type="cleanup"`) reusing `acquire_board_lock()`, live `ftdi_serial` resolution (`MDP01SPI`, `count == 1`), JEDEC `0x20 0x20 0x14` verification, and `0600` full `1 MiB` readback verification.
- **Finalized `MDP-01` release strategy — Strategy A (erase sectors `0–1` only):**
  - Erase strictly **`0x000000–0x01FFFF`** (`131,072` B = `2 × 64 KiB` sectors) to `0xFF`, leaving **`0x020000–0x0FFFFF`** (`917,504` B, sectors `2–15`) untouched.
  - Never use bulk erase (`-b`), `-i 4`, `-i 32`, or `-p`.
  - Verify via full `-R 1M` readback that:
    1. `post[0x000000:0x020000] == b"\xff" * 131072`
    2. `sha256(post[0x020000:0x100000]) == "5055d2b94e61fef9bbe615f64b36c2dde4e5b24f4649f7cf513849a50a095db4"`
- **`iceprog -e` source inspection (`VERIFIED` upstream `YosysHQ/icestorm` `iceprog/iceprog.c` + local binary strings; live check pending Phase 3):**
  - `case 'e'` sets `erase_mode = true` and parses `strtol` with `k` (`× 1024`) / `M` (`× 1024 × 1024`) suffixes; local `/home/sahiln/opt/ecp5/libexec/iceprog` includes the `-e <size in bytes>` help text and `erase 64kB sector at 0x%06X..` string.
  - `else if (erase_mode) { file_size = erase_size; }` requires no input file.
  - With `rw_offset=0`, `-i 64` (`block_size=0x10000`, `block_mask=0xFFFF`), and exact `erase_size=131072` (`"128k"` or `"131072"`): `begin_addr=0x000000`, `end_addr=(0 + 131072 + 65535) & ~65535 = 0x020000` (strictly sectors `0x000000` and `0x010000`).
  - `if (!erase_mode)` skips the `programming..` loop completely (zero page writes).
  - **Off-by-one guard:** Command builder must enforce exact integer `erase_bytes == 131072` (`end_addr == 0x020000`); even `131073` would round up to `0x030000` and erase sector `2`!
  - **Phase 3 gate (`UNKNOWN` on installed build):** No cleanup erase command is enabled in production until Phase 3 physically verifies on `MDP-01` that `/home/sahiln/opt/ecp5/bin/iceprog -d d:BBB/DDD -I A -i 64 -e 131072` issues only two `0xD8` erases, writes zero bytes, and passes full `-R 1M` verification.
- **Strict three-way artifact separation:**
  1. **Per-job pre-write snapshot (`pre_write_1m.bin`):** Rollback only for failed write of *that job*; **never** used as next user's clean baseline.
  2. **Approved release-cleanup baseline (erase spec `0x000000–0x01FFFF` + protected SHA-256 `5055d2b9...db4`):** Release cleanup only; immutable and admin-managed.
  3. **Immutable original forensic backup (`orig_read1.bin` / `read2.bin` / `archive_copy3.bin`, `f2fd2fa7...050b`):** Disaster/forensic recovery only — **never** automatically restored because its original `Region 0` is CRC-corrupted (`stored=0x1866`, `calc=0x9a8f`, `406` `0x05 0x00` page-start bytes).
- **Failure & quarantine:** Any cleanup error (JEDEC mismatch, erase footprint mismatch, readback failure, protected-region SHA-256 mismatch, timeout, or gateway drop) transitions `mdp-01` to **`CLEANUP_FAILED` → `QUARANTINED / MAINTENANCE`**, retains `0600` evidence, leaves `dirty_flag=1`, and blocks reservations until admin intervention.
- **Unchanged CRAM path:** `MDP-02` and `MDP-03` keep `Ice40IceprogAdapter` (`iceprog_cram_s`) unchanged; their release cleanup (Phase 4) loads electrically validated, versioned, SHA-256/CRC-checked idle bitstreams via `iceprog -S`.
