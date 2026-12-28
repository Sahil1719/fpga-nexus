---
title: Project Implementation Roadmap
subtitle: Honest 5-Category Status Matrix and Milestone Dependency Graph (No Inflated Claims)
label: Document 14 · Roadmap
doc_id: FNX-NA-14
version: 1.0
date: 2026-12-22
status: EVIDENCE-BASED ROADMAP
extra: Categories=5 Strict Labels; Source=Verified Code + Logs (2026-12-22); Unverified Rule=Docs Alone Never Equal Complete
summary: Provides an honest, audit-grade roadmap for completing FPGA Nexus under the new USB-JTAG architecture. Strictly separates previously verified hardware work from active code requiring modification, unstarted multi-machine work, and deprecated PYNQ Linux/SSH work.
highlights: Dependency Graph|M1 -> M8 DAG|COMPLETE; Core Prog Pipeline|Verified (Prev)|PASS; SSH Cleanup|Requires Mod|WARN; Multi-PC + HW|Not Started|NOT STARTED
---

# Milestone Dependency Graph

[[DIAGRAM:11_milestone_dependency_dag|Figure 14.1 — Sequential dependency DAG showing what must finish before each milestone can be signed off.]]

# Complete Honest Status Matrix

> **IMPORTANT:** Strict Rule Applied | No item below is marked **COMPLETED AND VERIFIED** simply because documentation exists. Every status matches actual repository code, automated tests, and preserved physical hardware logs verified through 2026-12-22.

| Activity | Classification | Evidence / Exact Gap |
|---|---|---|
| Host-side OpenXC7 build (`nexus_smoke.bit`, `nexus_blink.bit`) | COMPLETED AND VERIFIED | Real `4,045,667 B` bitstreams, `bitread_verify.log`, Yosys `0.71` verified. |
| USB/JTAG detection (`0403:6010`, `0x4ba00477`, `0x3727093`) | COMPLETED AND VERIFIED | Re-verified live 2026-12-22 (`JP4=JTAG`, `ID_SERIAL_SHORT=1234-tul`). |
| `openFPGALoader` SRAM programming + LED0 ~1 Hz | COMPLETED AND VERIFIED | Non-root `5.57 s`, `rc=0` (2026-12-22); **LED0 ~1 Hz visually confirmed**! |
| `udev` non-root rule (`99-openfpgaloader.rules`) | COMPLETED AND VERIFIED | Confirmed live without `sudo` (`sahiln` in `plugdev`). |
| `FPGAProgrammer` + `.bit` parser + dual lock + `killpg` | COMPLETED AND VERIFIED | Step B hardened + `test_m3` + `test_new_arch_gateway_hardening` PASS. |
| `GatewayJobManager` FIFO + `BoardManager` 6-axis | COMPLETED AND VERIFIED | SQLite PRAGMAs, non-fault user errors, `usb_identity` tracking PASS. |
| Outbound WSS + HTTPS transfer + Step B/C controls | COMPLETED AND VERIFIED | Per-board FIFO intake/exec, cleanup, `/cancel`, `/logs`, `/hardware-confirm`, `/scan`, `/gateways` (**79/79 PASS**). |
| `scrypt` auth, hashed tokens, SQLi PRAGMAs, `429` limit | COMPLETED AND VERIFIED | `test_m8` (3), `test_security_sqli_hardening` (3) PASS. |
| Website (`web/`) auth, dashboard, boards, projects, `X-Project-Id`, jobs, audit | COMPLETED AND VERIFIED | Step C UI wired (`textContent` only); zero `innerHTML`/`eval`. |
| Gateway 24/7 `systemd` service & sleep prevention | PARTIALLY COMPLETED | CLI works manually; `systemd` unit not yet created or tested across reboot. |
| `common/boards.py` cleanup (retire SSH metadata fields) | COMPLETED AND VERIFIED | Retired in Step D; `access_modes=("jtag_sram",)` only. |
| `server/` cleanup (disable `/api/v1/sessions*`, `/ws/terminal`) | COMPLETED AND VERIFIED | Retired in Step D (`404`); `ssh_sessions` kept dormant, auth `sessions` intact. |
| `web/` cleanup (hide SSH Terminal tab & Mock Mode badges) | COMPLETED AND VERIFIED | Retired in Step D; DOM ID check clean, `api.listSessions()` removed. |
| `host/client.py` optional `project_id` parameter | REQUIRES MODIFICATION | Web console sends `X-Project-Id`; CLI client does not expose `--project-id` yet. |
| Verilator installation check (optional Host sim) | NOT STARTED | `verilator` was not found on `PATH` or `dpkg` on 2026-12-22. |
| USB selector pinning (`--busdev-num` / `--ftdi-serial`) | COMPLETED AND VERIFIED | Implemented in `detector.py` & `programmer.py` (Step B); note `1234-tul` is shared on TUL boards. |
| Automated gateway `.bit` artifact cleanup | COMPLETED AND VERIFIED | `remote_client.py` removes `data/jobs/{job_id}.bit` after completion (server retention still pending). |
| Separate-machine LAN/WAN deploy with CA TLS certs | NOT STARTED | Current testing is localhost TLS 1.2+ loopback with self-signed cert. |
| Live web-to-PYNQ-Z2 test (new arch, post-SSH cleanup) | NOT STARTED | Needed after approved Step D cleanup. |
| GUI browser screenshot / mobile responsive audit | NOT STARTED | Chromium/Playwright not installed in current headless environment. |
| Git repository initialization (`.git`) | COMPLETED AND VERIFIED | Initialized 2026-12-22 with rollback tag `pre-step-b-baseline`. |
| PYNQ Linux microSD, `JP4=SD` boot, OpenSSH | DEPRECATED | No longer part of FPGA Nexus architecture. |
| RTL8153 2nd USB NIC (`enx00e04c0f51a8`, `192.168.100.1/24`) | DEPRECATED | Historical M15a experiment preserved; no longer required. |
| `ssh_coordinator.py`, `MockBoardSSHSession`, `terminal.js` | DEPRECATED | Preserved until clean retirement PR/task approved. |

# Recommended Execution Sequence (Next 6 Actions)

- **Step 1 (Code Cleanup):** After user approval, remove/feature-flag legacy SSH UI, `/api/v1/sessions*`, `/ws/terminal`, and `ssh_coordinator.py` while keeping a single clean new-arch test suite.
- **Step 2 (Optional Host Sim Check):** Verify whether `verilator` is installed elsewhere or install it if student simulation is desired on the Host PC.
- **Step 3 (Gateway Service):** Package `gateway.agent run-agent` as a hardened non-root `systemd` unit on the HP 280 Pro G4 SFF (`plugdev`).
- **Step 4 (Live Web-to-HW Check):** Re-attach PYNQ-Z2 (`JP4=JTAG`), launch server + gateway, upload `nexus_blink.bit` through the web UI, confirm `programmed` + LED0 ~1 Hz.
- **Step 5 (Multi-Machine Deployment):** Place Central Server and Host PC on separate machines with CA-issued TLS certificates and automated `.bit` cleanup.
- **Step 6 (Scale & Evaluate):** Add `--ftdi-serial` multi-board support, optional webcam/UART self-test harness, and real browser screenshots for final evaluation.
