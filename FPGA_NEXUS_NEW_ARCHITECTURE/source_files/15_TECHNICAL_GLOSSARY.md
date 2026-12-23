---
title: Technical Glossary & Complete WH Q&A
subtitle: Plain-English Definitions, Every WH Question Answered, and Evaluator / Viva Interview Prep
label: Document 15 · Glossary & Q&A
doc_id: FNX-NA-15
version: 1.0
date: 2026-12-22
status: LEARNING REFERENCE
extra: Audience=Beginners, Students & Project Evaluators; Style=Simple Answer First + Technical Detail; Scope=New USB-JTAG Architecture
summary: A friendly, jargon-free dictionary paired with comprehensive WHAT, WHY, WHO, WHERE, WHEN, WHICH, and HOW answers — plus tough project-guide / viva interview questions with crisp two-tier answers (simple first, technical second).
highlights: Terms Defined|14 Core Terms|COMPLETE; WH Categories|All 7 Covered|COMPLETE; Viva Q&A|10 Tough Questions|PASS; Jargon-Free|Student-Friendly|PASS
---

# Plain-English Technical Glossary

| Term | Simple Meaning | Technical Note |
|---|---|---|
| FPGA | A blank electronic Lego board you rewire with code | Field-Programmable Gate Array (here Xilinx XC7Z020) |
| Bitstream (`.bit`) | The final recipe file that wires the FPGA | Binary config frames + header (`a..e`) + sync `0xAA995566` |
| Synthesis (Yosys) | Turns Verilog code into logic gates | `nexus_blink.v` → `nexus_blink.json` netlist (`Yosys 0.71`) |
| Place & Route (`nextpnr`) | Maps gates onto exact chip locations & wires | Honors pin constraints (`.xdc`) and clock timing (`.sdc`) |
| `fpga-as` | Packs routed design into `.bit` binary | openXC7 assembler reading `prjxray-db` frames |
| Gateway PC | The lab PC plugged directly into the FPGA | HP 280 Pro G4 SFF running Ubuntu 24.04.5 + agent |
| Gateway Agent | Quiet Python worker managing USB programming | `gateway/agent.py` + `GatewayRemoteClient` |
| JTAG | Standard 4-wire hardware programming/debug bus | `TCK`, `TDI`, `TDO`, `TMS` on FT2232H Channel A |
| UART | Classic 2-wire text/serial communication port | `TX`, `RX` (`/dev/ttyUSBx`) on FT2232H Channel B — **not** programming |
| FT2232H | Translator chip turning 1 USB port into JTAG + UART | USB ID `0403:6010` inside PYNQ-Z2 port J14 (`PROG/UART`) |
| `openFPGALoader` | Open-source tool that loads `.bit` into the FPGA | v`0.12.0-1` on Ubuntu, profile `-b pynq_z2` |
| Volatile SRAM | Fast chip memory that forgets when unplugged | Loaded in ~5.6–5.9 s; zero flash wear; resets cleanly |
| SHA-256 | A unique 64-character digital fingerprint of a file | Detects even a 1-bit upload/download corruption |
| `scrypt` & WAL | Password lockbox & crash-safe database mode | Slow salted hashing + SQLite Write-Ahead Logging |

# Complete WH Questions

## WHAT?
- **What is FPGA Nexus?** An open-source remote FPGA lab allowing students to build designs on their own PCs and program real lab FPGAs through a website and USB-JTAG gateway.
- **What is a gateway PC?** The lab Ubuntu PC (HP 280 Pro G4) physically wired to the FPGA via USB. It validates files, enforces locks, and runs `openFPGALoader`.
- **What is a bitstream?** The compiled binary `.bit` file produced by Yosys → `nextpnr-himbaechel` → `fpga-as` that configures the XC7Z020 fabric.
- **What is JTAG?** The 4-wire IEEE 1149.1 hardware interface used to detect and configure the FPGA over FT2232H Channel A.
- **What is UART?** A 2-wire serial port (`TX/RX`) for sending text logs or console bytes — **not** used to load PYNQ-Z2 bitstreams.
- **What is `openFPGALoader`?** The open-source command-line programmer (`0.12.0-1`) that speaks FT2232H USB-JTAG to write `.bit` files into XC7Z020 SRAM.
- **What is a reservation system?** A booking mechanism allowing only one student to own a physical FPGA board during a time window (TTL).
- **What is a gateway agent?** The Python service (`gateway/`) that connects outbound to the central server, downloads validated `.bit` files, and runs programming safely.

## WHY?
- **Why do we need a gateway?** Because browsers cannot safely talk raw USB-JTAG to a lab board across the internet, and lab boards need one trusted gatekeeper for locks and logs.
- **Why is Linux no longer needed on the PYNQ?** We program the FPGA fabric directly over USB-JTAG — no OS needs to boot on the ARM processor to run a student's Verilog design.
- **Why is an SD card unnecessary?** With `JP4=JTAG`, bitstreams stream directly over USB into volatile SRAM; nothing is loaded from microSD.
- **Why is Ethernet unnecessary on the PYNQ?** The board communicates solely through its USB-JTAG cable to the gateway PC — no board IP address, switch port, or second NIC is needed.
- **Why is bitstream generation on the Host PC?** Synthesis and routing consume heavy CPU/RAM for minutes or hours. Running them on users' PCs keeps the lab gateway fast and responsive.
- **Why is the gateway responsible for programming?** It is physically attached to the board, enforces hardware mutual exclusion, checks USB/JTAG health, and isolates hardware from untrusted users.
- **Why do we need a website?** It gives students a clean, self-service portal for login, availability, reservations, uploads, progress tracking, and logs — without SSH or CLI setup.

## WHO / WHERE / WHEN / WHICH / HOW?
- **Who generates / uploads / validates / programs / manages reservations?** Host PC (student) generates → student uploads via browser → server **and** gateway validate → gateway programs → central server manages reservations (gateway enforces physical lock).
- **Where does each step run?** Build on Host PC; `.bit` staged in server `data/server/bitstreams/` & gateway `data/jobs/`; programming executes via USB-JTAG on Gateway PC; logs live in `data/logs/programming.log`, `data/gateway.db`, and `central.db` `audit_log`.
- **When does each event happen?** Reserve **before** upload → gateway downloads immediately upon WSS `job_assign` → programming begins once lock + JTAG probe pass → board releases manually by owner/admin (if idle) or automatically when TTL expires.
- **Which interface / tools / protocols?** USB-JTAG (FT2232H Channel A); Yosys `0.71` + `nextpnr-himbaechel` + `fpga-as` (host), `openFPGALoader 0.12.0-1` + Python `3.12.3` (gateway); HTTPS REST + outbound RFC 6455 WSS (`TLS >= 1.2`).
- **How does it work end to end?** Browser hashes `.bit` → HTTPS POST to server → server validates + dispatches WSS `job_assign` → gateway pulls `.bit` over HTTPS + re-hashes + locks + runs `openFPGALoader -b pynq_z2` → returns `job_result` → UI updates status and reports `programmed` (`requires_user_confirmation`) or explicit failure!
- **How are multiple boards managed (future)?** Each physical board gets a unique `board_id`, per-board lock, FIFO queue, and FTDI serial number (`--ftdi-serial`).

# Viva / Project Evaluator Interview Q&A

| Question | Simple Answer | Technical Detail |
|---|---|---|
| 1. Isn't PYNQ's port called PROG/UART? So are you programming over UART? | No — the port shares one chip for two jobs, and JTAG does the programming. | FT2232H Ch. A carries 4-wire JTAG (`0x4ba00477`, `0x3727093`); Ch. B is PS UART0 (`/dev/ttyUSBx`). `openFPGALoader --list-boards` confirms `pynq_z2  ft2232`. |
| 2. Why did you drop SSH into PYNQ Linux? | Too much hardware/security setup just to load a `.bit` file. | Removed microSD, 2nd NIC, `192.168.100.0/24`, OpenSSH, host-key pinning, and WS terminal relay while keeping JTAG programming intact. |
| 3. How do two students not overwrite each other? | Three locks stop collisions at every layer. | SQLite partial unique index + gateway FIFO queue + `threading.Lock` & POSIX `fcntl.flock(LOCK_EX \| LOCK_NB)`. |
| 4. What stops a hacker uploading a virus or running shell commands? | Strict `.bit` checking and zero shell parsing. | Header magic/part/sync word/SHA-256 checks, size cap, `shell=False` argv list, non-root `plugdev` udev rule, allowlisted boards only. |
| 5. How do you know the LED actually blinked? | `openFPGALoader` returning `0` does **not** prove the LED blinked! | ADR-005 emits `status="programmed"` with `hardware_test_status="requires_user_confirmation"`. M9's LED0 ~1 Hz was confirmed visually by the user. |
| 6. Why doesn't the lab firewall block remote jobs? | The gateway calls out instead of waiting for inbound calls. | Outbound `wss://.../ws/gateway` works behind NAT with zero open inbound ports on the gateway PC. |
| 7. What happens if power dies mid-programming? | Volatile SRAM resets cleanly, and startup marks stuck jobs failed. | `recover_interrupted_jobs()` cleans `validating`/`programming` states in `data/gateway.db`. |
| 8. Why does your backend use zero external web frameworks? | Fewer installs, smaller attack surface, works offline. | Pure Python `3.12.3` stdlib (`ThreadingHTTPServer`, `ssl`, `sqlite3`, `scrypt`, RFC 6455 `common/ws.py`) + vanilla ES2022 JS. |
| 9. Why did the old M15a USB-Ethernet work show `480M` at first? | It was plugged into a USB 2.0-only rear port. | Sysfs showed `1-14` had `peer=none`; moving to `usb2-port4` (`2-4`) gave `5000M` (`3.20`). Preserved as historical note; no longer needed. |
| 10. What is still NOT finished? | Multi-machine CA deployment, SSH cleanup, and multi-board pinning. | Loopback TLS E2E + 66/66 tests pass; separate-PC CA TLS, `systemd`, `.bit` cleanup, and retiring legacy SSH code remain pending. |
