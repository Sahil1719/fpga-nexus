---
title: Old vs. New Architecture Comparison
subtitle: Side-by-Side Analysis, Why PYNQ Linux/SSH Was Deprecated, and Honest Trade-Offs
label: Document 13 · Comparison
doc_id: FNX-NA-13
version: 1.0
date: 2026-12-22
status: ARCHITECTURE TRANSITION
extra: Old Status=DEPRECATED / SUPERSEDED (Preserved in docs/); New Status=ACTIVE DIRECTION (USB-JTAG Direct); Eliminated Hardware=microSD + 2nd USB NIC + ETH Cable
summary: Compares the discarded PYNQ Linux/Ethernet/SSH design against the new USB-JTAG gateway architecture across 14 engineering dimensions. Clearly explains why the transition simplifies hardware, maintenance, and security — while honestly noting the new trade-offs and limitations.
highlights: Dimensions Compared|14 Core Axes|COMPLETE; Board OS Needed|None (New)|PASS; Attack Surface|Much Smaller|PASS; Interactive Board Shell|Removed (Trade-Off)|WARN
---

# Visual Comparison: Deprecated vs. New

[[DIAGRAM:02_old_vs_new_architecture|Figure 13.1 — Top: Deprecated PYNQ Linux/SSH chain (5 hops, extra NIC + SD). Bottom: New USB-JTAG chain (simpler, direct).]]

# Complete 14-Dimension Comparison Table

| Dimension | Old Architecture (DEPRECATED) | New Architecture (ACTIVE) |
|---|---|---|
| Board Operating System | PYNQ Linux (Ubuntu ARMv7l) on board | **None required** (bare-metal FPGA fabric) |
| SD Card | Required (16 GB+ flashed microSD) | **Not required** (boot jumper `JP4=JTAG`) |
| PYNQ Ethernet | Required (`192.168.100.10/24` + cable) | **Not required** |
| Gateway 2nd USB NIC | Required (RTL8153 `enx00e04c0f51a8`, `192.168.100.1/24`) | **Not required** (single IIT NIC `enp1s0`) |
| SSH Access | Direct board SSH + OpenSSH + host-key pinning | **Eliminated** (no SSH daemon or keys) |
| Programming Interface | Linux overlay loader / SSH + optional JTAG | **USB-JTAG directly** (`openFPGALoader -b pynq_z2`) |
| Bitstream Generation | Host PC only | Host PC only (unchanged invariant) |
| Programming Location | Gateway / PYNQ PS | **Gateway PC only** |
| Gateway Responsibility | Discovery + JTAG + SSH coordination + board subnet | Discovery + validation + queues + locks + JTAG |
| Network Architecture | Dual-NIC isolated `192.168.100.0/24` + firewall | Single campus NIC + outbound `wss://` |
| Software Complexity | High (`ssh_coordinator`, tickets, `terminal.js`, PTY) | **Much lower** (REST + WSS + `openFPGALoader`) |
| Maintenance | OS patches, SD corruption, SSH keys, NIC cabling | **Minimal** (just Ubuntu gateway + USB cable) |
| Security Surface | Linux OS + OpenSSH + WS terminal relay + subnet | **Smaller** (no board OS, no shell relay) |
| Scalability & Hardware | Extra NIC/switch port + SD card per board | **USB hub + JTAG cable per board** (with serial pin) |

# Why the New Architecture Was Chosen

- **Eliminates the hardware blocker immediately:** Without a PYNQ Linux microSD card, M15 could not finish. The new architecture works immediately with the PYNQ-Z2 hardware we already verified in M3–M9!
- **Dramatically fewer moving parts:** Removing Linux, `systemd` services on the board, `netplan`/`ifupdown`, OpenSSH, Ed25519 pinning, and WS terminal relaying eliminates the most fragile components.
- **Better fit for pure FPGA courses:** Students learning digital logic, Verilog, FSMs, and timing only need to upload `.bit` files and observe results — not administer an embedded ARM Linux distribution.
- **Stronger security posture:** Fewer open services, zero SSH credentials, zero interactive shell surface, and volatile SRAM resets automatically on power cycle.

# Honest Limitations & Trade-Offs of the New Architecture

Engineering transitions always trade something away. Be transparent about these limitations:

- **No Linux Processing System shell for students:** Designs that require running Python/Jupyter/C programs on the ARM Cortex-A9 PS (PYNQ overlays) cannot use this minimal JTAG-only workflow unless a future optional PS mode is added.
- **No automatic visual feedback yet:** Programming `nexus_blink.bit` confirms `return_code: 0` (`requires_user_confirmation`), **not** that LED0 visibly blinked — a webcam, GPIO probe, or UART logger would be needed for automated functional checks.
- **Volatile SRAM only:** Designs vanish if the PYNQ-Z2 loses power (ideal for resetting between students, less ideal for persistent demos).
- **Single-board verification so far:** Multiple identical PYNQ-Z2 boards require `--ftdi-serial` pinning (not implemented yet).

# Deprecated Artifacts Preserved (NOT Deleted)

The following files remain untouched in the repository solely as historical record and are **no longer required**:

- `docs/NETWORK_AND_SSH_ARCHITECTURE.md`
- `docs/M15_HARDWARE_INTEGRATION_CHECKLIST.md`
- `docs/milestone-reports/FPGA_Nexus_Milestone_10_Network_SSH_Architecture.pdf`
- `docs/milestone-reports/FPGA_Nexus_Milestone_14_Browser_Terminal_SSH_Management.pdf`
- `docs/milestone-reports/FPGA_Nexus_Milestone_15_USB_Ethernet_Preparation.pdf`
- `gateway/services/ssh_coordinator.py` and `web/static/js/terminal.js`
- NetworkManager profile `fpga-nexus-boards` on `enx00e04c0f51a8` (user can optionally remove with `sudo nmcli connection delete fpga-nexus-boards` whenever desired; never removed automatically!).
