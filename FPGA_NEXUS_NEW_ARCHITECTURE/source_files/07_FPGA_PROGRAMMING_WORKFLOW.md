---
title: FPGA Programming Workflow
subtitle: Bitstream Anatomy, Validation Rules, openFPGALoader Execution, and Honest Verification Semantics
label: Document 07 · Programming
doc_id: FNX-NA-07
version: 1.0
date: 2026-12-22
status: COMPLETED AND VERIFIED (USB-JTAG)
extra: Utility=/usr/bin/openFPGALoader (0.12.0-1); Board Flag=-b pynq_z2; Mode=Volatile SRAM (--write-sram, default); Verified Load Time=~5.61–5.90 s
summary: Walks through the exact anatomy of a Xilinx .bit file, the multi-layer validation before touching hardware, the exact USB-JTAG sequence executed by openFPGALoader, and why exit code 0 is deliberately separated from functional hardware verification.
highlights: Bitstream Size|4,045,667 B|PASS; Sync Word Check|0xAA995566|PASS; Load Speed|~5.6–5.9 s|PASS; SRAM Readback|Unsupported|WARN
---

# What Is Inside a `.bit` File (And Why We Inspect It First)?

Think of a `.bit` file like a blueprint mailed to a construction crew. Before the crew starts pouring concrete into the PYNQ-Z2 chip, the gateway opens the envelope header and checks five things:

- **Extension & Location:** Must end in `.bit`, be a regular file (never a symlink escaping allowed dirs or a directory), and stay within the maximum byte cap.
- **Xilinx Header Magic & Tagged Fields (`a..e`):** Pure-Python parser (`common/bitstream.py`) reads only the leading 4 KiB + file size to verify the Xilinx header structure.
- **Exact FPGA Part Match:** Field `b` inside the `.bit` header **must** equal `xc7z020clg400-1`. Uploading an Artix-7 or Spartan-7 bitstream to a PYNQ-Z2 is blocked immediately!
- **Sync Word (`0xAA995566`) & Payload Length:** Ensures the file is not truncated or corrupted.
- **SHA-256 Digest Verification:** Checked at three places — computed in the browser, verified on the central server during upload, and re-verified on the gateway after HTTPS download!

# Programming Sequence Diagram

[[DIAGRAM:07_fpga_programming_sequence|Figure 7.1 — End-to-end USB-JTAG programming sequence from reservation through status reporting.]]

# Exact `openFPGALoader` Commands (Explained)

```terminal:Actual verified commands (PYNQ-Z2 USB-JTAG)
# 1. List supported boards and confirm ft2232 cable mapping for pynq_z2
openFPGALoader --list-boards | grep pynq
# Expected: pynq_z2                  ft2232

# 2. Detect connected USB-JTAG chain (requires board plugged into PROG/UART port)
openFPGALoader --detect

# 3. Program volatile SRAM directly (no sudo needed if user is in plugdev group;
#    use sudo only if udev permissions are not yet applied to your session)
openFPGALoader -b pynq_z2 nexus_blink.bit
```

- **What `openFPGALoader --detect` does:** Talks to FTDI FT2232H Channel A at 6 MHz JTAG clock and reads IDCODEs of every device on the scan chain. Preserved hardware scan output confirmed **index 0: `0x4ba00477` (ARM cortex A9)** and **index 1: `0x3727093` (xilinx zynq xc7z020)**.
- **What `openFPGALoader -b pynq_z2 nexus_blink.bit` does:** Uses the built-in `pynq_z2` profile (`ft2232`), parses `nexus_blink.bit`, shifts configuration frames into XC7Z020 SRAM (`--write-sram` is default), and waits for the FPGA `DONE` signal.
- **Note on `sudo`:** Because `/lib/udev/rules.d/99-openfpgaloader.rules` is installed (`GROUP="plugdev"`, `TAG+="uaccess"`), members of `plugdev` should run `openFPGALoader` **without `sudo`**. That is how the gateway agent runs it (`shell=False`).

# Preserved Historical Programming Evidence

These exact records are preserved untouched in `data/logs/programming.log` and the M9 report (historical runs before the architecture transition document):

| Run ID | Bitstream | Size / SHA-256 Prefix | Duration | Return Code | Notes |
|---|---|---|---|---|---|
| `m3-live-probe-001` | `nexus_blink.bit` | `4,045,667 B` / `7047fd14...` | `5.61 s` | `0` | Direct M3 CLI live SRAM load |
| `m3-live-probe-002` | `nexus_blink.bit` | `4,045,667 B` / `7047fd14...` | `5.61 s` | `0` | Repeatability check |
| `m4-live-001` | `nexus_blink.bit` | `4,045,667 B` / `7047fd14...` | `5.85 s` | `0` | Via `GatewayJobManager` FIFO |
| `673a8e33-...` (M9) | `nexus_blink.bit` | `4,045,667 B` / `7047fd14...` | `5.90 s` | `0` | Localhost TLS loopback E2E; **LED0 ~1 Hz visually confirmed** |

# Why `programmed` Does NOT Mean `hardware_test_passed`

`openFPGALoader` writes volatile SRAM and exits `0` when the FPGA accepts the configuration stream — **it does not perform SRAM readback verification** and cannot see whether an LED actually blinked or a state machine misbehaved. Therefore `gateway/services/programmer.py` (ADR-005) always emits:

- `status = "programmed"`
- `hardware_test_status = "requires_user_confirmation"`

Only an explicit human observation (like M9's `passed_user_visual_confirmation`) or a future automated hardware test harness (GPIO/UART/camera) may mark a design functionally passed.

# Multi-Board Future Scaling Note

Right now `common/boards.py` allows only one verified profile (`pynq_z2`). When adding a second identical PYNQ-Z2 on the same gateway PC, each board must be pinned by its unique FTDI USB serial number (`openFPGALoader --ftdi-serial <SERIAL>`) rather than probing the first device found. That is **NOT STARTED** and must be verified on multi-board hardware.
