# FPGA Nexus — Project Status

_Last updated: 2026-12-22 (Direct USB-JTAG architecture active; **Steps B, C, D, E1, E2, E3-A, and E3-B COMPLETE**. Full suite: **94/94 PASS** under `/usr/bin/python3`. No `sudo`, no systemd install, no NetworkManager changes, and no production certs deployed — **awaiting IIT IT FQDN/SAN/CA details for deployment & E4/E5**.)_

## Active Documentation References
- **Active Architecture Docs (New):** [`FPGA_NEXUS_NEW_ARCHITECTURE/00_README_AND_DOCUMENT_INDEX.pdf`](../FPGA_NEXUS_NEW_ARCHITECTURE/00_README_AND_DOCUMENT_INDEX.pdf)
- **Step E3-B TLS Hardening Report:** [STEP_E3B_TLS_HARDENING_REPORT.md](STEP_E3B_TLS_HARDENING_REPORT.md)
- **Step E3-A TLS Preparation Report:** [STEP_E3_TLS_PREPARATION_REPORT.md](STEP_E3_TLS_PREPARATION_REPORT.md)
- **Step E1/E2 Completion Report:** [STEP_E1_E2_COMPLETION_REPORT.md](STEP_E1_E2_COMPLETION_REPORT.md)
- **Production TLS & CA Plan:** [PRODUCTION_TLS_CA_PLAN.md](PRODUCTION_TLS_CA_PLAN.md)
- **Step D Completion Report:** [STEP_D_COMPLETION_REPORT.md](STEP_D_COMPLETION_REPORT.md)
- **Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) (ADR-001 to ADR-020)

## New-Architecture Implementation Track (M1–M8)

| Milestone | Scope | Current Status | Notes |
|---|---|---|---|
| New M1 | Hardware Connectivity (USB-JTAG) | **COMPLETED & VERIFIED** | Revalidated 2026-12-22: `0403:6010`, `If 0`/`If 1`, `0x4ba00477`, `0x3727093`, `usb_path=pci-0000:00:14.0-usb-0:10`, `1234-tul` warning, `JP4=JTAG` confirmed |
| New M2 | Gateway PC Configuration | **COMPLETED (E1/E2 templates ready)** | `--data-dir`, `SIGTERM`, `--token-file`/`LoadCredential`, `deploy/systemd/*.service` targeting `/opt/fpga-nexus`; **not yet installed (E3)** |
| New M3 | FPGA Programming Infrastructure | **COMPLETED & VERIFIED** | Non-root `nexus_blink.bit` `100.00%`, `5.57 s` / `5.93 s` E2E, `rc=0`; **LED0 ~1 Hz visually PASSED (`passed_user_visual_confirmation`)** |
| New M4 | Gateway Agent Development | **COMPLETED & VERIFIED (Step B + E1/E2)** | Per-board FIFO, `killpg`, `boards.json` `usb_path` pinning, `ambiguous_usb_device` fail-closed, `list-usb`, token redaction |
| New M5 | Website & Backend Integration | **COMPLETED & VERIFIED (Steps C, D, E1)** | `/cancel`, `/logs`, `/hardware-confirm`, `/scan`, `/gateways` (+ storage stats), `410 Gone` purged `.bit`; legacy SSH retired |
| New M6 | Board Reservation & Resource Mgmt | **COMPLETED & VERIFIED** | Partial unique index + FIFO + dual locking (`threading.Lock` + `fcntl.flock`); SSH reservation hooks removed |
| New M7 | Security & Access Control | **COMPLETED (code-side; E3 deploy pending)** | `scrypt`, SQLi PRAGMAs, `429`, CSP, HSTS, pre-bind `SSLContext`, `SIGHUP` TLS reload, non-loopback HTTP/WS refusal, IPv6 `Host` brackets, `--token-out` `0600` |
| New M8 | Testing & Verification | **PARTIALLY COMPLETED** | **94/94 automated suite PASS** + live E2E & `list-usb` verified; CA cert deployment & GUI screenshots pending |

## Historical Milestone Summary (M0–M17 — Preserved Untouched)

| Milestone | Title | Implementation | Automated Tests | Physical Hardware | PDF Report |
|---|---|---|---|---|---|
| M0–M2 | Toolchain, Yosys, nextpnr, `fpga-as`, `bitread`, USB/JTAG, Manual Blink | Complete (handover) | Handover logs verified | Manually verified 2026-12-18 (LED0 ~1 Hz) | Pre-handover |
| M3 | Automated FPGA Programming | Complete | 24 / 24 PASS | `m3-live-probe-001/002`: SRAM 100.00%, `rc=0`, 5.61 s | [FPGA_Nexus_Milestone_03_Automated_Programming.pdf](milestone-reports/FPGA_Nexus_Milestone_03_Automated_Programming.pdf) |
| M4 | Gateway Job Management | Complete | 7 / 7 PASS | `m4-live-001`: SRAM 100.00%, `rc=0`, 5.85 s; `m4-cancel-001` cancelled | [FPGA_Nexus_Milestone_04_Job_Management.pdf](milestone-reports/FPGA_Nexus_Milestone_04_Job_Management.pdf) |
| M5 | Board Management | Complete | 4 / 4 PASS | Live `board-status --refresh`: `operational` / `available`, NUL-clean | [FPGA_Nexus_Milestone_05_Board_Management.pdf](milestone-reports/FPGA_Nexus_Milestone_05_Board_Management.pdf) |
| M6 | Gateway-Server Communication | Complete | 2 / 2 PASS (TLS `wss://`) | Connected `gw-hp280-01` over TLS loopback | [FPGA_Nexus_Milestone_06_Gateway_Server_Communication.pdf](milestone-reports/FPGA_Nexus_Milestone_06_Gateway_Server_Communication.pdf) |
| M7 | Host-Server Communication | Complete | 3 / 3 PASS (TLS `https://`) | Uploaded real 4,045,667 B `nexus_blink.bit` | [FPGA_Nexus_Milestone_07_Host_Server_Communication.pdf](milestone-reports/FPGA_Nexus_Milestone_07_Host_Server_Communication.pdf) |
| M8 | Authentication & FPGA Reservation | Complete (flaky test fixed) | 3 / 3 PASS (scrypt/isolation) | Reservation + release enforced in live E2E | [FPGA_Nexus_Milestone_08_Authentication_Reservation.pdf](milestone-reports/FPGA_Nexus_Milestone_08_Authentication_Reservation.pdf) |
| M9 | End-to-End Remote FPGA Access | Complete | 1 / 1 PASS | Job `673a8e33-...`: SRAM 100.00%, `rc=0`, 5.90 s over localhost TLS loopback; **LED0 visual PASSED (~1 Hz)** (`passed_user_visual_confirmation`) | [FPGA_Nexus_Milestone_09_End_to_End_Remote_Access.pdf](milestone-reports/FPGA_Nexus_Milestone_09_End_to_End_Remote_Access.pdf) |
| M10 | Network & Controlled SSH Architecture (**DEPRECATED**) | Superseded by ADR-016 (kept until approval) | 5 / 5 PASS (historical) | Not required in new arch | [FPGA_Nexus_Milestone_10_Network_SSH_Architecture.pdf](milestone-reports/FPGA_Nexus_Milestone_10_Network_SSH_Architecture.pdf) |
| M11 | FPGA Nexus Website Frontend (`web/`) | Complete (SSH tab to retire) | Asset/XSS/CSP verified | N/A (browser UI) | [FPGA_Nexus_Milestone_11_Website_Frontend.pdf](milestone-reports/FPGA_Nexus_Milestone_11_Website_Frontend.pdf) |
| M12 | Website & Backend API Integration | Complete (`X-Project-Id` fixed) | 9 / 9 PASS (M11–M12) | N/A (TLS loopback API) | [FPGA_Nexus_Milestone_12_Backend_API_Integration.pdf](milestone-reports/FPGA_Nexus_Milestone_12_Backend_API_Integration.pdf) |
| M13 | Dashboard, Reservations & Jobs UI | Complete (`Last Bitstream` col added) | Covered by M11–M12 + 63/63 regression | N/A (GUI screenshots pending browser install) | [FPGA_Nexus_Milestone_13_Dashboard_Reservations_Jobs_UI.pdf](milestone-reports/FPGA_Nexus_Milestone_13_Dashboard_Reservations_Jobs_UI.pdf) |
| M14 | Browser Terminal & SSH Session Management (**DEPRECATED**) | Superseded by ADR-016 (kept until approval) | 5 / 5 PASS (Mock TLS `wss://`) | **NOT tested on HW** (retired direction) | [FPGA_Nexus_Milestone_14_Browser_Terminal_SSH_Management.pdf](milestone-reports/FPGA_Nexus_Milestone_14_Browser_Terminal_SSH_Management.pdf) |
| M15 | PYNQ Linux & Dedicated Board Ethernet (**DEPRECATED**) | Historical experiment preserved (`5000M` + `1000Mb/s Full` PHY link verified; [Checklist](M15_HARDWARE_INTEGRATION_CHECKLIST.md)) | — (no code change) | No longer required for USB-JTAG | [FPGA_Nexus_Milestone_15_USB_Ethernet_Preparation.pdf](milestone-reports/FPGA_Nexus_Milestone_15_USB_Ethernet_Preparation.pdf) |
| M16 | Multi-Machine Deployment | Planned (new arch: no board NIC/SSH) | — | Separate host/server/gateway machines + CA certs | Pending |
| M17 | Full Security & Hardware Validation | Planned (new arch) | — | Post-cleanup E2E & multi-board validation | Pending |
| Master | Consolidated Technical Record (v2.5, legacy) | Preserved historically | 66 / 66 PASS (2026-12-20) | Superseded for new arch by `FPGA_NEXUS_NEW_ARCHITECTURE/` | [FPGA_Nexus_Master_Technical_Report.pdf](milestone-reports/FPGA_Nexus_Master_Technical_Report.pdf) |

## Verified Environment Reality (2026-12-22 Update)
- **Python Environment:** Always use `/usr/bin/python3` (`3.12.3`) for server, gateway, tests, and PDF generation; `~/opt/openxc7/venv` lacks `cryptography`.
- **Toolchain Note:** `~/opt/openxc7/bin/yosys -V` reports `Yosys 0.71` (host-side only); `verilator` is not currently on `PATH`/`dpkg`; `openFPGALoader` is `0.12.0-1` (no `--version` flag).
- **Live PYNQ-Z2 USB-JTAG Revalidation (2026-12-22):** Connected on Bus 001 Port 010 (`0403:6010`, FT2232H, `480M`, `ID_SERIAL_SHORT=1234-tul`). Interface 0 (`If 0`, `/dev/ttyUSB0`) & Interface 1 (`If 1`, `/dev/ttyUSB1`) are group `plugdev`. Non-root `sahiln` (`plugdev`) ran `openFPGALoader --detect` (`0x4ba00477`, `0x3727093`, 6.00 MHz) and `openFPGALoader -b pynq_z2 projects/pynq_blink/nexus_blink.bit` (`Load SRAM: 100.00%`, `real 5.57 s`, `EXIT_CODE=0`). **Operator confirmed `JP4=JTAG` and LED0 visibly blinking at ~1 Hz (`passed_user_visual_confirmation`).**
- **Network Interfaces (2026-12-22):**
  - `lo` (`127.0.0.1/8`)
  - `enp1s0` (`10.240.158.21/23`, default route `via 10.240.158.2`) — **untouched**
  - `enx00e04c0f51a8` (deprecated RTL8153 adapter) — currently **unplugged**; NM profile `fpga-nexus-boards` (`bcd1fd62-...`) still exists on disk pending user cleanup decision.
- **IP Forwarding:** `net.ipv4.ip_forward = 0` (disabled).
- **Historical Record (2026-12-21 M15a, now deprecated):** RTL8153 was previously verified at USB 3.20 `5000M` on `usb2-port4` with a `1000Mb/s Full` L1/L2 PHY link and `192.168.100.1/24` active (no microSD/OS/SSH ever installed). Preserved in `docs/` as historical reference only.
- **UI/UX & Security Hardening:** Completed after M14 (`trusted_schema=OFF`, `secure_delete=ON`, `busy_timeout=5000`, strict ASCII/ID/SHA-256 validation, auth `429` rate limiters, COOP/PP headers, redesigned UI) — **66 / 66 automated tests PASS** (2026-12-20).
- **Frontend Tooling:** `node`/`npm` are not installed; `web/` uses zero-install vanilla ES2022 JS, HTML5, and CSS3 with strict CSP and zero external CDNs.

## Hardware Execution Confirmation (Milestone 9 — Preserved)
- **Original Runtime Output (Preserved):** `hardware_test_status: "requires_user_confirmation"` (emitted at programming time by `gateway/services/programmer.py`; original test logs in `data/logs/programming.log` and `data/gateway.db` remain unmodified).
- **Verified Hardware Test Status:** `passed_user_visual_confirmation` (**PASSED**).
- **Physical Observation (2026-12-19):** User physically observed LED0 on the PYNQ-Z2 blinking at approximately **1 Hz** after Milestone 9 end-to-end remote programming job `673a8e33-efde-4c5f-9677-f8596e1991f7`.

## Remaining / Pending Work (New Architecture)
- **Stage E3+ (NOT started — awaiting explicit approval):** Create `fpga-nexus` account (`plugdev`), install `deploy/systemd/*.service` at `/opt/fpga-nexus`, issue/install Institutional/IT CA TLS certs (fallback: offline private Root CA), run multi-machine deployment verification, update `FPGA_NEXUS_NEW_ARCHITECTURE/` PDFs for Step E, and capture real browser GUI screenshots.
- **Additional Follow-Ups:** `host/client.py` Step C CLI parity, SQLite online backups, and optional removal of unused `fpga-nexus-boards` NM profile.
