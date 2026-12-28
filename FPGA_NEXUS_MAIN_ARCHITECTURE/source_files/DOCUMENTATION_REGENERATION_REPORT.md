---
title: Documentation Regeneration Report
subtitle: Final Audit of Created PDFs, Preserved Legacy Evidence, Technical Corrections & Open Verifications
label: Final Audit Report
doc_id: FNX-NA-AUDIT
version: 1.0
date: 2026-12-22
status: COMPLETE (VERIFICATION PASSED)
extra: New Folder=FPGA_NEXUS_MAIN_ARCHITECTURE/; New PDFs=19 PDFs (00–17 + This Report); Diagrams=11 PNG + 11 Mermaid (.mmd); Legacy Docs=100% Untouched
summary: Audit certificate for the FPGA Nexus New Architecture documentation regeneration. Records every new PDF and editable Markdown source created, every historical PDF and log preserved unchanged, technical corrections caught against live system checks, missing information, items needing human verification, and remaining implementation work.
highlights: New PDFs Built|19 PDFs|COMPLETE; Legacy PDFs|0 Modified|PASS; Diagrams|11 PNG + 11 MMD|PASS; Truth Audit|Actual Versions|PASS
---

# Executive Audit Summary

All 18 numbered documents (`00`–`17`) plus this `DOCUMENTATION_REGENERATION_REPORT.pdf`, 11 crisp architecture diagrams (PNG + editable Mermaid `.mmd`), and all 19 editable Markdown source files have been generated inside the **completely separate** folder `FPGA_NEXUS_MAIN_ARCHITECTURE/`. **Zero original documentation files, milestone PDFs, source code files, databases, or hardware logs were modified or overwritten.**

# Documents Created (`FPGA_NEXUS_MAIN_ARCHITECTURE/`)

| PDF Document | Editable Source | Primary Coverage |
|---|---|---|
| `00_README_AND_DOCUMENT_INDEX.pdf` | `source_files/00_*.md` | Reading paths, index, status legend, layout |
| `01_NEW_ARCHITECTURE_OVERVIEW.pdf` | `source_files/01_*.md` | Story mode, invariants, deprecation, reuse matrix |
| `02_SYSTEM_ARCHITECTURE_AND_DATA_FLOW.pdf` | `source_files/02_*.md` | 8-step lifecycle, control/data planes, SSL outbox |
| `03_HARDWARE_ARCHITECTURE_AND_CONNECTIVITY.pdf` | `source_files/03_*.md` | HP 280 Pro G4, PYNQ-Z2, FT2232H, PROG/UART vs JTAG |
| `04_GATEWAY_PC_CONFIGURATION.pdf` | `source_files/04_*.md` | Ubuntu 24.04.5, udev, Python split, `systemd` plan |
| `05_OPEN_SOURCE_SOFTWARE_STACK.pdf` | `source_files/05_*.md` | Verified tool versions, `export.sh`, reference projects |
| `06_WEBSITE_TO_GATEWAY_COMMUNICATION.pdf` | `source_files/06_*.md` | REST APIs, JSON payloads, outbound WSS messages |
| `07_FPGA_PROGRAMMING_WORKFLOW.pdf` | `source_files/07_*.md` | `.bit` checks, `openFPGALoader`, SRAM vs HW test |
| `08_GATEWAY_AGENT_DESIGN.pdf` | `source_files/08_*.md` | Modules, dual locks, CLI, crash recovery, logs |
| `09_BOARD_RESERVATION_AND_JOB_MANAGEMENT.pdf` | `source_files/09_*.md` | 6-axis states, partial UNIQUE index, FIFO queue |
| `10_SECURITY_AND_ACCESS_CONTROL.pdf` | `source_files/10_*.md` | `scrypt`, SQLi PRAGMAs, `429`, CSP, `shell=False` |
| `11_TESTING_AND_VERIFICATION_STRATEGY.pdf` | `source_files/11_*.md` | 66/66 suite map + pending HW/LAN test cases |
| `12_COMPLETE_MILESTONE_EXPLANATION.pdf` | `source_files/12_*.md` | All 8 milestones (M1–M8) x 18 standard sections |
| `13_OLD_VS_NEW_ARCHITECTURE_COMPARISON.pdf` | `source_files/13_*.md` | 14-dimension comparison, trade-offs, deprecations |
| `14_PROJECT_IMPLEMENTATION_ROADMAP.pdf` | `source_files/14_*.md` | 5-category status matrix + dependency DAG |
| `15_TECHNICAL_GLOSSARY.pdf` | `source_files/15_*.md` | Glossary, all WH Q&A, 10 viva/evaluator questions |
| `16_POSSIBLE_FAILURES_AND_TROUBLESHOOTING.pdf` | `source_files/16_*.md` | Failure flowchart, diagnostic table, real fixes |
| `17_MASTER_PROJECT_DOCUMENTATION.pdf` | `source_files/17_*.md` | Consolidated single-volume Master Handbook |
| `DOCUMENTATION_REGENERATION_REPORT.pdf` | `source_files/DOCUMENTATION_*.md` | This verification & audit report |

# Existing Documents & Evidence Preserved Untouched

- `docs/FPGA_Nexus_PYNQ_Z2_Technical_Record.pdf` (13 pages) & `docs/FPGA_Nexus_PYNQ_Z2_Gateway_Milestone_Documentation_v2.pdf` (15 pages)
- `docs/milestone-reports/FPGA_Nexus_Milestone_03_*.pdf` through `FPGA_Nexus_Milestone_15_USB_Ethernet_Preparation.pdf` and `FPGA_Nexus_Master_Technical_Report.pdf` (v2.5)
- `docs/PROJECT_STATUS.md`, `docs/ARCHITECTURE_DECISIONS.md`, `docs/NETWORK_AND_SSH_ARCHITECTURE.md`, `docs/M15_HARDWARE_INTEGRATION_CHECKLIST.md`
- `data/gateway.db`, `data/logs/programming.log`, `data/server/central.db`, and all source files under `common/`, `gateway/`, `server/`, `host/`, `web/`, and `tests/`.

# Architecture Changes Documented

- **Discarded & marked DEPRECATED:** PYNQ-Z2 Linux OS, microSD card requirement, `JP4=SD` boot requirement, dedicated gateway USB-Ethernet NIC (`enx00e04c0f51a8`, Realtek RTL8153, `192.168.100.1/24`, `fpga-nexus-boards` profile), PYNQ Ethernet (`192.168.100.10/24`), direct board OpenSSH, Ed25519 host-key pinning, `ssh_coordinator.py`, `terminal.js`, `/ws/terminal`, and `/api/v1/sessions*`.
- **Retained & documented as ACTIVE:** Host-side OpenXC7 bitstream builds, `web/` SPA, `NexusServer` HTTPS/WSS coordinator, `scrypt` + SQLi-hardened SQLite WAL, exclusive reservations + FIFO + dual locking, `GatewayRemoteClient` outbound WSS + HTTPS fetch, and direct **USB-JTAG** programming via `openFPGALoader -b pynq_z2`.

# Technical Corrections Made Against Live Evidence

- **PROG/UART vs. USB-JTAG:** Verified PYNQ-Z2 micro-USB port J14 is silkscreened `PROG/UART` and houses a dual-channel FTDI FT2232H (`0403:6010`). Channel A is **USB-JTAG** (verified actual programming path; `openFPGALoader --list-boards` shows `pynq_z2  ft2232`). Channel B is **USB-UART** (`/dev/ttyUSBx`, serial data only — **not** bitstream loading).
- **Yosys version:** Live check (`~/opt/openxc7/bin/yosys -V`) and both handover PDFs report **`Yosys 0.71 (git sha1 b4c586fd3)`** — **not** `0.33` as stated in the transition prompt.
- **Verilator availability:** Prompt listed `Verilator 5.020`. Live check on 2026-12-22 found `verilator` **absent** from `PATH` and `dpkg` (handover PDF notes it existed in a wider environment, unused for PYNQ builds).
- **`openFPGALoader` version flag:** Installed apt package is **`0.12.0-1`**; `--version` is unsupported in `0.12.0-1` (use `dpkg -l openfpgaloader`).
- **udev permission rule:** Confirmed `/lib/udev/rules.d/99-openfpgaloader.rules` line 14 already grants `MODE="664", GROUP="plugdev", TAG+="uaccess"` for `0403:6010` — non-root programming works when in `plugdev`.
- **Python environment split:** Explicitly flagged `/usr/bin/python3` (`3.12.3` + `cryptography`) vs. `~/opt/openxc7/venv` (lacks `cryptography`).

# Missing Information & Items Requiring Human Verification

- **Current physical attachment:** Neither the PYNQ-Z2 (`0403:6010`) nor the RTL8153 adapter (`0bda:8153`) was plugged into the gateway PC on 2026-12-22 (`lsusb`). Re-attach PYNQ-Z2 and confirm `JP4=JTAG` before running live tests.
- **User group membership (`plugdev`):** Verify non-root `openFPGALoader --detect` runs cleanly without `sudo` under the intended service account.
- **Verilator location:** Confirm whether `verilator` is installed on a separate Host PC or in another path if Host simulation is required.
- **PYNQ-Z2 RJ45 / LEDs & board serial number:** Record the PYNQ-Z2's FTDI USB serial number if multiple identical boards will be attached later.
- **Optional cleanup of deprecated NM profile:** Decide whether to remove the unused `fpga-nexus-boards` profile (`sudo nmcli connection delete fpga-nexus-boards`) since PYNQ Ethernet is no longer required.

# Remaining Implementation Work (Not Modified Yet)

- Retire/remove legacy SSH UI tab, "SSH: Mock Mode" banners, `/api/v1/sessions*`, `/ws/terminal`, `ssh_coordinator.py`, `terminal.js`, and SSH metadata fields in `common/boards.py` (awaiting user approval before editing original code/docs).
- Update `docs/PROJECT_STATUS.md` and `docs/ARCHITECTURE_DECISIONS.md` to cross-link this new collection **after** this collection is reviewed and approved.
- Add hardened non-root `systemd` service unit for `gateway.agent run-agent`, automated `.bit` retention cleanup, `--ftdi-serial` multi-board pinning, CA-issued TLS certificates for multi-machine deployment, live GUI browser screenshots, and Git initialization (`.git`).
