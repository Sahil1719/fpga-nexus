---
title: Master Project Documentation
subtitle: Complete Consolidated Technical Handbook for FPGA Nexus (New USB-JTAG Direct Architecture)
label: Document 17 · Master Handbook
doc_id: FNX-NA-17
version: 1.0
date: 2026-12-22
status: MASTER REFERENCE (NEW ARCH)
extra: Collection=Unifies Documents 00–16; Hardware=HP 280 Pro G4 + PYNQ-Z2 (USB-JTAG); Verified Tests=66 / 66 PASS (56 new-arch + 10 legacy SSH); Legacy Record=Preserved in docs/
summary: Single consolidated Master Project Documentation volume for FPGA Nexus under the new USB-JTAG direct-programming architecture. Unites the Mumbai-to-IIT-Dharwad story, overall architecture diagrams, PROG/UART vs. JTAG proof, actual tool versions, security controls, milestone map (M1–M8), old-vs-new comparison, honest roadmap, and troubleshooting summary.
highlights: Architecture|USB-JTAG Direct|PASS; Automated Tests|66 / 66 PASS|PASS; Deprecated Items|SD/Linux/ETH/SSH|BLOCKED; Next Gate|Cleanup + Multi-PC|NOT STARTED
---

# Executive Story & Purpose

A student in Mumbai builds a Verilog design (`nexus_blink.bit`) on their own laptop, logs into the **FPGA Nexus** website, reserves an available **PYNQ-Z2** at IIT Dharwad, and uploads the `.bit` file. The central server validates auth, reservation, project link, header, and SHA-256 — then pushes a typed job notice over an outbound WebSocket to the lab's **HP 280 Pro G4** Ubuntu gateway PC. The gateway downloads the raw `.bit` over HTTPS, locks the board exclusively, probes USB-JTAG, invokes `openFPGALoader -b pynq_z2`, and reports `programmed` (`rc=0`, `requires_user_confirmation`) back to the student's browser.

**Zero microSD card. Zero PYNQ Linux. Zero board Ethernet. Zero SSH.**

[[DIAGRAM:01_overall_system_architecture|Figure 17.1 — Master system architecture of FPGA Nexus (new USB-JTAG direct programming).]]

# Architecture Transition: Old vs. New

[[DIAGRAM:02_old_vs_new_architecture|Figure 17.2 — Transition from deprecated PYNQ Linux/SSH path (top) to simplified USB-JTAG gateway model (bottom).]]

- **Discarded (preserved in `docs/` as historical record):** PYNQ Linux microSD, `JP4=SD` boot, `192.168.100.0/24` second NIC (`enx00e04c0f51a8`, Realtek RTL8153), OpenSSH daemon, Ed25519 host-key pinning, `ssh_coordinator.py`, `terminal.js`, `/ws/terminal`.
- **Active core (reused):** Host-side OpenXC7 toolchain (`Yosys 0.71`, `nextpnr-himbaechel`, `fpga-as`), `common/bitstream.py`, `common/security.py`, `common/ws.py`, `gateway/` (`detector`, `programmer`, `job_manager`, `board_manager`, `remote_client`), `server/` (`app`, `db`, `main`), `host/client.py`, and `web/` SPA.

# Hardware Proof: PROG/UART Port vs. USB-JTAG

[[DIAGRAM:04_hardware_connectivity_jtag_vs_uart|Figure 17.3 — FTDI FT2232H (0403:6010) splits micro-USB J14 (PROG/UART) into Channel A (JTAG programming) and Channel B (UART serial only).]]

- **Gateway:** HP 280 Pro G4 SFF, Intel Core i7-8700 @ 3.20 GHz (12 threads), 15 GiB RAM, Ubuntu 24.04.5 LTS (`7.0.0-44-generic`), `enp1s0` (`10.240.158.21/23`).
- **FPGA:** Digilent/TUL PYNQ-Z2 (`xc7z020clg400-1`), JTAG IDs `0x4ba00477` (ARM Cortex-A9 DAP) & `0x3727093` (XC7Z020 PL TAP), `openFPGALoader 0.12.0-1` (`pynq_z2  ft2232`), `/lib/udev/rules.d/99-openfpgaloader.rules` installed.
- **Verified historical projects:** `nexus_smoke.bit` (SW0→LED0) and `nexus_blink.bit` (`4,045,667 B`, `H16` → `R14` LED0 ~1 Hz, physically confirmed in M9 job `673a8e33-efde-4c5f-9677-f8596e1991f7`).
- **Audit discrepancies logged honestly:** `Yosys 0.71` (not `0.33`), `verilator` not currently on `PATH`/`dpkg`, `openFPGALoader` lacks `--version` in `0.12.0-1`, and board was unplugged during the 2026-12-22 inspection.

# Complete End-to-End Sequence

[[DIAGRAM:07_fpga_programming_sequence|Figure 17.4 — Reservation, upload, WSS dispatch, HTTPS fetch, JTAG programming, and result reporting.]]

# Security & Reliability Pillars

- **Auth & Sessions:** Salted `scrypt` (`N=16384, r=8, p=1`), SHA-256 hashed tokens, `429` sliding-window rate limiters, `sessionStorage` in browser.
- **SQL & Upload Safety:** 100% parameterized SQLite WAL queries, `trusted_schema=OFF`, `secure_delete=ON`, `busy_timeout=5000`, strict ASCII/ID/SHA-256 allowlists, `.uploading.bit` staging, Xilinx header/part/sync verification.
- **Web & Process Safety:** Strict CSP (`default-src 'self'`), zero `innerHTML`/`eval`/inline JS, `COOP`/`Permissions-Policy`/`X-Frame-Options: DENY`, non-root `plugdev` USB access, `shell=False`.
- **Single-Owner Concurrency:** Partial UNIQUE index (`reservations`), per-board FIFO queue, `threading.Lock` + `fcntl.flock`, single-thread SSL outbox queues (ADR-010).

# Consolidated Milestone Status (M1–M8)

| Milestone | Scope | Status |
|---|---|---|
| M1: Hardware Connectivity | USB-JTAG (`0403:6010`, `0x4ba00477`, `0x3727093`, `JP4=JTAG`) | COMPLETED AND VERIFIED |
| M2: Gateway PC Config | Ubuntu 24.04.5, `openfpgaloader 0.12.0-1`, non-root `plugdev`, `/usr/bin/python3` | PARTIALLY COMPLETED (systemd pending) |
| M3: Programming Infra | `FPGAProgrammer`, `.bit` validator, `killpg`, LED0 ~1 Hz PASSED | COMPLETED AND VERIFIED |
| M4: Gateway Agent | Per-board FIFO, USB selector, artifact cleanup, JSONL logs | COMPLETED AND VERIFIED (Step B) |
| M5: Website & Backend | `web/` SPA + Step C endpoints; legacy SSH retired in Step D | COMPLETED AND VERIFIED |
| M6: Reservations & Locking | 6-axis states, TTL expiry, partial UNIQUE index | COMPLETED AND VERIFIED |
| M7: Security & Access Control | `scrypt`, SQLi PRAGMAs (server+gateway), `429`, CSP, `shell=False` | PARTIALLY COMPLETED (CA certs pending) |
| M8: Testing & Verification | 69/69 suite PASS + live post-Step-D TLS+WSS+PYNQ-Z2 E2E PASS | PARTIALLY COMPLETED (multi-PC pending) |

# Verified Key Commands

```terminal:Essential operational commands (use /usr/bin/python3)
# Host PC bitstream environment (build on Host PC ONLY)
source "$HOME/opt/openxc7/export.sh"

# Gateway hardware check & programming (USB-JTAG Channel A)
openFPGALoader --list-boards | grep pynq
openFPGALoader --detect
/usr/bin/python3 -m gateway.agent scan
openFPGALoader -b pynq_z2 nexus_blink.bit

# Launch Central Server + Website locally
/usr/bin/python3 -m server.main --host 127.0.0.1 --port 8443 --dev-self-signed

# Run full automated regression suite
/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v
```

# Where to Go Next

Follow Documents `12` (all 18 sections per milestone), `14` (next 6 execution steps), and `16` (troubleshooting), plus `DOCUMENTATION_REGENERATION_REPORT.pdf` for the complete verification audit of this documentation set.
