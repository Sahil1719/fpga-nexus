---
title: Open-Source Software Stack
subtitle: Host-Side Build Toolchain, Gateway Utilities, and Actual Verified Versions (Audit Discrepancies Flagged)
label: Document 05 · Software Stack
doc_id: FNX-NA-05
version: 1.0
date: 2026-12-22
status: VERIFIED (DISCREPANCIES NOTED)
extra: OpenXC7 Path=~/opt/openxc7; Yosys Verified=0.71 (NOT 0.33); Verilator=Not on PATH (checked 2026-12-22); Web Stack=Zero-install ES2022 + Python stdlib
summary: Catalogs every open-source tool used on the Host PC and Gateway PC, comparing project-brief assumptions against actual live dpkg and CLI version checks. Explains what each tool does in simple language and strictly separates host-only build tools from gateway runtime tools.
highlights: Yosys Actual|0.71 (sha b4c586)|PASS; nextpnr-himbaechel|1.0.0-513|PASS; openFPGALoader|0.12.0-1|PASS; Verilator|Not Installed Now|WARN
---

# Why We Split the Toolchain in Two

Think of baking a cake versus serving it. You need an oven, mixers, and flour on the **Host PC** (Verilog simulation, synthesis, place-and-route, bitstream assembly). You only need a clean plate and a server on the **Gateway PC** (`openFPGALoader` + Python agent). Keeping the heavy tools off the gateway keeps it fast, safe, and easy to maintain.

# Actual Verified Tool Versions (2026-12-22 Audit)

> **IMPORTANT:** Honest Version Corrections vs. Earlier Notes | The architecture brief listed `Yosys 0.33` and `Verilator 5.020`. Live verification on this machine (matching the original handover PDFs) proved **`Yosys 0.71`** is installed inside `~/opt/openxc7`, apt `yosys` is **not** installed, and **`verilator` is currently not installed on `PATH` or `dpkg`**. We report actual verified versions below rather than repeating unverified numbers.

| Tool | Location | Prompt Assumption | Actual Verified Version | Runs Where? | Status |
|---|---|---|---|---|---|
| Yosys | `~/opt/openxc7/bin/yosys` | `0.33` | **`0.71` (`git sha1 b4c586fd3`)** | Host PC only | COMPLETED AND VERIFIED |
| `nextpnr-himbaechel` | `~/opt/openxc7/bin/` | (no version) | **`1.0.0-513-g12b4fb47`** | Host PC only | COMPLETED AND VERIFIED |
| `fpga-as` | `~/opt/openxc7/bin/fpga-as` | openXC7 | Installed (executable) | Host PC only | COMPLETED AND VERIFIED |
| `openXC7` env | `~/opt/openxc7/export.sh` | `~/opt/openxc7` | Present (sets `PATH`, `PRJXRAY_DB_DIR`) | Host PC only | COMPLETED AND VERIFIED |
| `openFPGALoader` | `/usr/bin/openFPGALoader` | (no version) | **`0.12.0-1`** (`dpkg`) | Gateway PC | COMPLETED AND VERIFIED |
| `verilator` | — | `5.020` | **Not found on `PATH` / `dpkg`** | Host PC (optional sim) | NOT STARTED / NEEDS CHECK |
| GNU Make | `/usr/bin/make` | `4.3` | **`4.3` (`4.3-4.1build2`)** | Host PC | COMPLETED AND VERIFIED |
| Python 3 (system) | `/usr/bin/python3` | Python 3 | **`3.12.3`** (+ `cryptography`, `cairo`, `pygments`) | Server / Gateway / PDFs | COMPLETED AND VERIFIED |
| Node.js / npm | — | (optional web) | **Not installed** | Not needed (`web/` is ES2022) | NOT REQUIRED |

# What Each Tool Does (Simple Language + Technical Role)

- **Yosys (`0.71`):** The *translator*. Reads human-written Verilog (`nexus_blink.v`) and converts it into a netlist of logic gates, LUTs, flip-flops, and wires (`nexus_blink.json`).
- **`nextpnr-himbaechel`:** The *city planner*. Decides which exact physical LUTs, flip-flops, and routing tracks on the XC7Z020 chip implement your netlist while honoring pin constraints (`nexus_blink.xdc`: `H16` clock, `R14` LED0) and timing (`nexus_blink.sdc`). Outputs `.fasm` (FPGA assembly).
- **`fpga-as` (openXC7 + prjxray-db):** The *packer*. Assembles the human-readable `.fasm` configuration frames into the binary Xilinx `.bit` bitstream file (`4,045,667 B`).
- **`bitread` (optional verifier):** Reads a `.bit` file back into frame counts to sanity-check it. Preserved log `projects/pynq_smoke/bitread_verify.log` recorded `9996` frames and `DONE`.
- **`openFPGALoader` (`0.12.0-1`):** The *courier into silicon*. Speaks USB-JTAG through the FTDI FT2232H chip (`pynq_z2` profile) to write `.bit` bytes into XC7Z020 volatile SRAM. Note: `openFPGALoader --version` fails in `0.12.0-1`; check version with `dpkg -l openfpgaloader`.
- **Verilator (optional, currently absent):** Simulates Verilog in C++ before building a bitstream. Useful on a student's Host PC, never required on the Gateway PC.
- **Zero-install Web & Backend Stack:** Python stdlib (`http.server.ThreadingHTTPServer`, `ssl`, `sqlite3` WAL, `hashlib.scrypt`, pure-stdlib RFC 6455 `common/ws.py`) + vanilla ES2022 JS / HTML5 / CSS3 (`web/`). No Flask, Django, FastAPI, React, or PostgreSQL daemons needed.

# Verified `~/opt/openxc7/export.sh` Environment

```bash:~/opt/openxc7/export.sh (actual contents)
# Python packages and console scripts live in the toolchain virtual environment.
export PATH="/home/sahiln/opt/openxc7/venv/bin:/home/sahiln/opt/openxc7/bin:$PATH"
export NEXTPNR_XILINX_DIR="/home/sahiln/opt/openxc7"
export NEXTPNR_XILINX_PYTHON_DIR="/home/sahiln/opt/openxc7/lib/python"
export PRJXRAY_DB_DIR="/home/sahiln/opt/openxc7/share/nextpnr/prjxray-db"
```

# Preserved Reference Bitstream Projects

- **`projects/pynq_smoke/`:** `nexus_smoke.bit` (`4,045,667 B`, `9996` frames, `bitread_verify.log`: `DONE`). Handover Technical Record confirms SW0 → LED0 physically verified.
- **`projects/pynq_blink/`:** `nexus_blink.bit` (`4,045,667 B`, SHA-256 `7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747`). 125 MHz clock (`H16`) divided by `62,500,000` toggles LED0 (`R14`) every 0.5 s (~1 Hz full cycle). Physically confirmed in Milestone 9!
