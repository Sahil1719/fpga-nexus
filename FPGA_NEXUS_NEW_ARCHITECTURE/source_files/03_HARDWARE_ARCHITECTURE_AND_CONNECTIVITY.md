---
title: Hardware Architecture & Connectivity
subtitle: HP 280 Pro G4 Gateway, PYNQ-Z2 Hardware, FTDI FT2232H, and PROG/UART vs. USB-JTAG Proof
label: Document 03 · Hardware
doc_id: FNX-NA-03
version: 1.0
date: 2026-12-22
status: VERIFIED (HISTORICAL HW LOGS)
extra: Gateway=HP 280 Pro G4 SFF (i7-8700, 12 threads, 15 GiB RAM); FPGA=TUL / Digilent PYNQ-Z2 (XC7Z020-1CLG400C); Bridge=FTDI FT2232H (VID:PID 0403:6010); JTAG IDs=ARM 0x4ba00477 / PL 0x3727093
summary: Details every physical component in the new architecture and settles the critical PROG UART vs. USB-JTAG terminology question using verified openFPGALoader board definitions and real hardware scan records. Explains power jumpers, boot mode, and why no SD card or board Ethernet is needed.
highlights: JTAG ID ARM A9|0x4ba00477|PASS; JTAG ID XC7Z020|0x3727093|PASS; Config Path|USB-JTAG Ch. A|PASS; SD / Board ETH|Not Needed|PASS
---

# The Physical Desk Setup at IIT Dharwad

Walk up to the lab bench in the new architecture and look how remarkably simple it is:

- **One desktop PC** (HP 280 Pro G4 SFF Business PC) plugged into the campus network via its built-in Ethernet port (`enp1s0`).
- **One PYNQ-Z2 board** sitting beside it.
- **One micro-USB cable** connecting a USB port on the PC to the PYNQ-Z2 port silkscreened **`PROG/UART`** (connector J14).
- **Optional 12 V barrel power adapter** (recommended for heavy PL designs, though USB power works for small blink/smoke tests).

No microSD card slot is needed. No second USB-to-Ethernet adapter is needed. No Ethernet patch cable goes into the PYNQ-Z2.

# Critical Hardware Verification: PROG/UART vs. USB-JTAG

The user prompt asked us to verify the term **"PROG UART"** and confirm whether FPGA configuration happens over UART or USB-JTAG. **Here is the verified engineering truth:**

[[DIAGRAM:04_hardware_connectivity_jtag_vs_uart|Figure 3.1 — Inside the PYNQ-Z2 micro-USB PROG/UART port: FTDI FT2232H splits USB into Channel A (JTAG programming) and Channel B (UART serial).]]

The micro-USB port on the PYNQ-Z2 **is physically labelled `PROG/UART`** (which explains where the name came from!). Inside the board, that single USB cable feeds a dual-channel bridge chip: **FTDI FT2232H** (`0403:6010`, reported by `lsusb` as `FTDI FT2232C/D/H Dual UART/FIFO IC`):

- **Channel A — USB-JTAG (THE ACTUAL PROGRAMMING PATH):** Drives `TCK`, `TDI`, `TDO`, and `TMS` directly into the Zynq-7000 JTAG scan chain. `openFPGALoader --list-boards` explicitly confirms: `pynq_z2   ft2232`. Every verified programming run in this project used Channel A JTAG to load volatile SRAM!
- **Channel B — USB-UART (SERIAL CONSOLE ONLY):** Appears on Ubuntu as `/dev/ttyUSBx` and connects `TX`/`RX` to the Zynq-7000 Processing System UART0. It is strictly for text/serial communication (if a soft-core or PS program sends bytes). It **cannot** configure the XC7Z020 FPGA fabric with a `.bit` bitstream!

> **WARNING:** Do Not Confuse UART With JTAG | There is **no** supported UART-based bitstream configuration workflow for the PYNQ-Z2 in `openFPGALoader 0.12.0-1`. Keep describing the physical connector as "PROG/UART micro-USB port", and always describe the programming protocol accurately as **USB-JTAG (via FTDI FT2232H Channel A)**. Never replace the working JTAG path with a fictitious UART loader.

| Comparison Axis | USB-JTAG (FT2232H Channel A) | USB-UART (FT2232H Channel B) |
|---|---|---|
| Signals | 4-wire synchronous (`TCK`, `TDI`, `TDO`, `TMS`) | 2-wire async (`TX`, `RX`) |
| Typical Linux view | Raw USB via `libusb` / `openFPGALoader` | Serial TTY device (`/dev/ttyUSBx`) |
| Target on PYNQ-Z2 | Zynq-7000 DAP + XC7Z020 PL TAP | Zynq-7000 PS UART0 |
| Loads `.bit` bitstreams? | **Yes** (`openFPGALoader -b pynq_z2`) | **No** (serial data only) |
| Role in FPGA Nexus | Primary automated configuration path | Optional future read-only test log channel |

# Verified Hardware Inventory & JTAG IDs

| Component | Verified Specification / Evidence |
|---|---|
| Gateway PC | HP 280 Pro G4 SFF Business PC |
| CPU / RAM | `Intel(R) Core(TM) i7-8700 CPU @ 3.20GHz` (12 logical CPUs), `15 GiB` RAM |
| OS / Kernel | `Ubuntu 24.04.5 LTS`, kernel `7.0.0-44-generic` |
| IIT Network NIC | `enp1s0` (`10.240.158.21/23`, default route `via 10.240.158.2`) |
| Target Board | Digilent / TUL PYNQ-Z2 (`xc7z020clg400-1`, Zynq-7000 family) |
| USB Bridge | FTDI FT2232H — Vendor ID `0403`, Product ID `6010` |
| JTAG Chain Index 0 | `idcode 0x4ba00477`, `type ARM cortex A9`, `irlength 4` (preserved in `gateway.db`) |
| JTAG Chain Index 1 | `idcode 0x3727093`, `manufacturer xilinx`, `family zynq`, `model xc7z020`, `irlength 6` |
| Verified Pins (`nexus_blink`) | `H16` (`clk_125mhz`, `LVCMOS33`), `R14` (`led` / LED0, `LVCMOS33`) |

> **NOTE:** Live Attachment State on 2026-12-22 | During this documentation audit, `lsusb` showed only the mouse, keyboard, and root hubs (the PYNQ-Z2 and the previously tested RTL8153 adapter were unplugged). All JTAG IDs above come directly from preserved `data/gateway.db` and handover PDF records — never fabricated.

# Jumpers, Power & Volatile SRAM Behaviour

- **Boot Mode Jumper (`JP4`):** Set to **`JTAG`** in the new architecture (no SD card required!).
- **Power Jumper (`JP5`):** Set to **`USB`** when powered from the micro-USB port, or **`REG`** when using an external 12 V barrel supply (recommended for higher-current designs or multi-board labs using powered USB hubs).
- **Volatile SRAM Warning:** `openFPGALoader -b pynq_z2` defaults to `--write-sram` (`true`). SRAM loads are **fast (~5.6–5.9 s)** and wear-free, unlike flash writes — but the design disappears immediately if the board loses power. That is actually ideal for a shared student lab because power-cycling resets the board cleanly!
