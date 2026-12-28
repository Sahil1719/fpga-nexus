---
title: New Architecture Overview
subtitle: Simplified Remote FPGA Access Without PYNQ Linux, microSD Cards, Board Ethernet, or SSH
label: Document 01 · Overview
doc_id: FNX-NA-01
version: 1.0
date: 2026-12-22
status: NEW ARCHITECTURE (ACTIVE)
extra: Model=Host -> Website -> Gateway -> USB-JTAG -> FPGA; Deprecated=PYNQ Linux, SD Card, Board ETH, Direct SSH; Verified HW=PYNQ-Z2 JTAG LED0 ~1 Hz (M9 history); Build Rule=Host PC Only
summary: Explains why FPGA Nexus discarded direct SSH into PYNQ Linux and adopted a clean USB-JTAG gateway model. Tells the complete end-to-end story in simple language first, then defines the system boundaries, core architectural invariants, and exactly which previous components are reused versus deprecated.
highlights: Build Location|Host PC Only|PASS; Gateway Role|USB-JTAG Manager|PASS; PYNQ Linux/SSH|Discarded|BLOCKED; Complexity|Much Lower|PASS
---

# The Story: From Mumbai to IIT Dharwad

A student sitting in Mumbai wants to test an FPGA circuit that blinks an LED once every second. The real Xilinx PYNQ-Z2 board sits on a lab table at IIT Dharwad.

Instead of booking a train ticket to the lab, the student:

- **Writes and builds** the Verilog design on their own laptop using open-source tools (Yosys, `nextpnr-himbaechel`, and `fpga-as`) to produce a 4 MB `.bit` file (`nexus_blink.bit`).
- **Logs into** the FPGA Nexus website, sees that `pynq_z2` is online and available, and reserves it for 30 minutes.
- **Uploads** the `.bit` file. The browser computes a SHA-256 fingerprint right on the student's laptop before sending a single byte over HTTPS.
- **Waits a few seconds** while the lab's Ubuntu gateway PC validates the file, locks the board so no classmate can overwrite it, and sends the bitstream directly into the PYNQ-Z2's FPGA silicon over its **USB-JTAG** cable using `openFPGALoader`.
- **Views the result** on the website: status `programmed`, return code `0`, full logs, and an honest reminder that physical functional verification (`requires_user_confirmation`) is tracked separately from loader exit code `0`.

No Linux SD card had to be flashed. No second Ethernet cable had to be wired to the board. No SSH keys or board IP addresses had to be maintained. The student only cared about one thing: **getting their hardware design safely onto the real FPGA.**

# Overall System Architecture

[[DIAGRAM:01_overall_system_architecture|Figure 1.1 — FPGA Nexus new architecture: Host PC builds, Website coordinates, Gateway programs over USB-JTAG.]]

The diagram separates **five clear roles**:

- **Host PC:** Runs CPU/RAM-heavy synthesis, place-and-route, and bitstream assembly. Never executes on the server or gateway.
- **FPGA Nexus Website (`web/`):** Browser UI for login, board status, reservation, project/bitstream upload, job status, history, and admin audit logs.
- **Central Server (`server/`):** Enforces authentication, reservations, SHA-256 and `.bit` header validation, job persistence, and outbound gateway dispatch.
- **Ubuntu Gateway PC (`gateway/`):** Lightweight lab machine connected directly to the FPGA over USB. Runs the gateway agent, detects hardware, holds exclusive locks, invokes `openFPGALoader`, and reports outcomes.
- **PYNQ-Z2 FPGA (`XC7Z020`):** Pure programmable hardware target programmed over USB-JTAG (`FT2232H`, `0403:6010`).

# Architectural Invariants (Rules That Must Never Break)

- **Host-side bitstream generation only:** Yosys, `nextpnr-himbaechel`, and `fpga-as` must never run on the central server or gateway PC.
- **USB-JTAG configuration only (for PYNQ-Z2):** The PYNQ-Z2 does not use UART, Linux, microSD, Ethernet, or SSH to receive FPGA bitstreams.
- **Fail-safe exclusive locking:** Two users can never program the same physical board at the same time (enforced by database partial unique index plus gateway `threading.Lock` + POSIX `fcntl.flock`).
- **No arbitrary shell execution:** Neither the website nor the server may execute shell commands on the gateway PC or pass user strings into `shell=True`.
- **Honest status separation:** `openFPGALoader` returning `0` means `programmed`, never `hardware_test_passed`.

# Why the Old PYNQ Linux / SSH Architecture Was Abandoned

Earlier work explored booting Ubuntu/PYNQ Linux from a microSD card on the PYNQ-Z2, adding a dedicated USB-to-Ethernet adapter (`enx00e04c0f51a8`, Realtek RTL8153) on the gateway PC, isolating a `192.168.100.0/24` subnet, and giving users browser SSH terminals directly into the board.

That path created **avoidable hardware and security complexity**: no PYNQ Linux microSD card was available, every board needed extra cabling, static IPs, firewall rules, Ed25519 host-key pinning, OpenSSH hardening, and session-hijack protection — all before a student could even blink an LED.

> **NOTE:** Historical Work Is Preserved | The earlier `M10`, `M14`, and `M15a` experiments (including the verified `5000M` USB 3.20 Realtek RTL8153 detection and `1000Mb/s Full` L1/L2 Ethernet link) are **not deleted**. They remain preserved in `docs/` and clearly labelled **DEPRECATED** so engineering decisions remain auditable.

# Component Classification Under the New Architecture

| Category | Components |
|---|---|
| Previously Verified (Preserved) | OpenXC7 build flow (`nexus_smoke.bit`, `nexus_blink.bit`), USB/JTAG detection (`0403:6010`, `0x4ba00477`, `0x3727093`), `openFPGALoader` SRAM load (~5.6–5.9 s), M9 LED0 ~1 Hz visual confirmation |
| Reusable As-Is | `common/bitstream.py`, `common/security.py`, `common/ws.py`, `gateway/hardware/detector.py`, `gateway/services/programmer.py`, `gateway/services/job_manager.py`, `gateway/services/board_manager.py`, `gateway/services/remote_client.py`, `host/client.py` |
| Requires Modification | `common/boards.py` (deprecate SSH metadata), `server/app.py` & `server/db.py` (retire/disable `/ws/terminal` & `/api/v1/sessions*`), `web/` (remove/hide SSH Terminal tab & mock banners) |
| Deprecated / No Longer Required | PYNQ Linux microSD, `JP4=SD` requirement, `192.168.100.0/24` board NIC (`enx00e04c0f51a8`), `fpga-nexus-boards` NM profile, `ssh_coordinator.py`, `terminal.js`, OpenSSH & host-key pinning |
| Not Yet Implemented / Tested | Separate-machine WAN/LAN deployment with CA TLS certs, automated bitstream retention cleanup, multi-board physical USB hub test, clean new-arch-only regression pass |
