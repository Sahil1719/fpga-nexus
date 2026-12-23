---
title: Complete Milestone Explanation
subtitle: All 8 New-Architecture Milestones (M1–M8) Explained With All 18 Standard Sections Each
label: Document 12 · Milestones M1–M8
doc_id: FNX-NA-12
version: 1.0
date: 2026-12-22
status: ACTIVE REFERENCE (M1–M8)
extra: Structure=8 Milestones x 18 Standard Questions; Numbering=New-Arch M1–M8 (mapped to legacy M0–M15a); Source of Truth=Actual Repository + Preserved Logs
summary: Complete beginner-friendly yet technically exact breakdown of every milestone in the new USB-JTAG architecture. Every single milestone answers all 18 operational questions and clearly separates historical verified progress from remaining new-architecture work.
highlights: Milestones Covered|M1 – M8 (Full)|COMPLETE; Sections Each|18 / 18 Standard|PASS; Mapping Included|Legacy M0–M15a|PASS; Honest Status|Evidence-Backed|PASS
---

# How New-Arch M1–M8 Map to Earlier Project Records

| New Milestone | Focus | Earlier Repo Milestone(s) | Status |
|---|---|---|---|
| M1 | Hardware Connectivity (USB-JTAG) | Legacy M0–M2 (handover) | COMPLETED AND VERIFIED (preserved) |
| M2 | Gateway PC Configuration | Legacy M0–M2 + M5 + 2026-12-22 audit | PARTIALLY COMPLETED |
| M3 | FPGA Programming Infrastructure | Legacy M3 + M9 HW confirmation | COMPLETED AND VERIFIED (preserved) |
| M4 | Gateway Agent Development | Legacy M4 + M5 + M6 | COMPLETED AND VERIFIED (core) |
| M5 | Website & Backend Integration | Legacy M7 + M11–M13 (SSH UI to retire) | REQUIRES MODIFICATION |
| M6 | Board Reservation & Resource Mgmt | Legacy M5 + M8 | COMPLETED AND VERIFIED |
| M7 | Security & Access Control | Legacy M8 + Post-M14 Hardening | PARTIALLY COMPLETED |
| M8 | Testing & Verification (Multi-PC/HW) | Legacy M9 (loopback only) | NOT STARTED (full new-arch HW/LAN) |

# Milestone 1: Hardware Connectivity

- **1. What is it?** Connecting the PYNQ-Z2 FPGA board physically to the Ubuntu gateway PC via its `PROG/UART` micro-USB port (J14) so the PC can power and detect the XC7Z020 FPGA over USB-JTAG.
- **2. Why necessary?** Without a reliable physical USB-JTAG link and clean board identification, no software layer can program anything.
- **3. Who/what is responsible?** Lab hardware operator (cables, jumpers, power) and Linux USB/udev subsystem.
- **4. Where does it happen?** On the laboratory desk at IIT Dharwad (HP 280 Pro G4 SFF + PYNQ-Z2).
- **5. When in the workflow?** One-time physical setup before any remote session begins (remains permanently connected).
- **6. Hardware involved?** HP 280 Pro G4 SFF, micro-USB cable, PYNQ-Z2 (`xc7z020clg400-1`), FTDI FT2232H (`0403:6010`), optional 12 V supply (`JP5=REG`). No SD card or board Ethernet.
- **7. Software/tools involved?** `lsusb`, `openFPGALoader --detect`, Linux USB drivers, `/lib/udev/rules.d/99-openfpgaloader.rules`.
- **8. How it works?** FT2232H presents two USB channels: Channel A carries JTAG (`TCK/TDI/TDO/TMS`) to the Zynq chain; Channel B carries optional PS UART0 serial (`/dev/ttyUSBx`). Only Channel A configures the FPGA!
- **9. What happens internally?** `openFPGALoader` opens Channel A via `libusb`, clocks a 6 MHz JTAG chain scan, shifts `IDCODE` instructions, and reads back `0x4ba00477` (ARM Cortex-A9 DAP) and `0x3727093` (XC7Z020 PL TAP).
- **10. Component communication?** USB 2.0/3.0 host controller → FT2232H (`0403:6010`) → 4-wire JTAG bus → XC7Z020 TAPs.
- **11. Expected inputs?** Powered PYNQ-Z2 with `JP4=JTAG` and `JP5` matched to power source, plugged into a working USB data cable.
- **12. Expected outputs?** `lsusb` shows `0403:6010`; `openFPGALoader --detect` returns exit code `0` with `model xc7z020`.
- **13. What can go wrong?** Charge-only USB cable, loose connector, insufficient USB power, `JP4` wrong mode, missing board power, or unplugged cable (as on 2026-12-22 audit).
- **14. How to diagnose?** Check power LED, swap USB cable/port, run `lsusb` and `openFPGALoader --detect`.
- **15. How to test?** Repeated plug/unplug detection test and `python3 -m gateway.agent scan` showing `hardware_status: "ready"`.
- **16. Acceptance criteria?** Consistent `0403:6010` + `0x4ba00477` + `0x3727093` detection across reboots without `sudo`.
- **17. Already completed?** Verified historically in handover M0–M2, M3, M4, M5, and M9 (`data/gateway.db` preserves exact JTAG output).
- **18. Remaining?** Re-attach board, confirm `JP4=JTAG`, label cable, and test multi-board USB hub power if scaling beyond one board.

# Milestone 2: Gateway PC Configuration

- **1. What is it?** Preparing Ubuntu 24.04.5 LTS on the HP 280 Pro G4 SFF with non-root USB rules, `openFPGALoader`, system Python 3, network connectivity (`enp1s0`), and an always-on service.
- **2. Why necessary?** Ensures the gateway stays lightweight, secure (non-root), predictable, and automatically recovers after power outages.
- **3. Who/what is responsible?** Lab system administrator / gateway operator.
- **4. Where?** On the HP 280 Pro G4 SFF gateway PC.
- **5. When?** Right after M1 hardware setup, before running the gateway agent continuously.
- **6. Hardware involved?** HP 280 Pro G4 SFF (i7-8700, 15 GiB RAM), built-in Ethernet (`enp1s0`).
- **7. Software/tools?** Ubuntu 24.04.5 LTS, kernel `7.0.0-44-generic`, `openfpgaloader 0.12.0-1`, `/usr/bin/python3` (`3.12.3`), `usbutils` (`lsusb`), `99-openfpgaloader.rules`, future `systemd`.
- **8. How it works?** Apt packages provide `openFPGALoader` and udev rules granting `plugdev` USB access. System Python runs the agent (never the openXC7 venv, which lacks `cryptography`).
- **9. What happens internally?** Kernel binds `usb` access nodes under `/dev/bus/usb/`; udev applies `MODE="664", GROUP="plugdev", TAG+="uaccess"`; ModemManager skips `0403` due to `ID_MM_DEVICE_MANUAL_SCAN_ONLY="1"`.
- **10. Component communication?** Gateway OS talks outbound over `enp1s0` (`10.240.158.21/23`) to the central server, and over USB to the PYNQ-Z2.
- **11. Expected inputs?** Fresh/maintained Ubuntu 24.04.5 installation and campus LAN access.
- **12. Expected outputs?** Working non-root `openFPGALoader --list-boards`, clean `/usr/bin/python3 -c "import cryptography"`, and stable `enp1s0`.
- **13. What can go wrong?** Using `openxc7/venv` Python (missing `cryptography`), user not in `plugdev`, `brltty` grabbing FTDI, gateway PC sleeping/rebooting without autostart.
- **14. How to diagnose?** Run `id`, `which python3`, `dpkg -l openfpgaloader`, `ls -l /lib/udev/rules.d/99-openfpgaloader.rules`, `systemctl status brltty`.
- **15. How to test?** Run `gateway.agent scan` as non-root user and reboot-persistence test once `systemd` unit is installed.
- **16. Acceptance criteria?** Non-root detection works, `enp1s0` stable, `systemd` auto-restarts agent on reboot/crash.
- **17. Already completed?** OS, `openfpgaloader 0.12.0-1`, `99-openfpgaloader.rules`, `/usr/bin/python3`, and `enp1s0` all verified.
- **18. Remaining?** Disable OS sleep/suspend checks, create hardened non-root `systemd` unit (`fpga-nexus-gateway.service`), optionally remove unused `fpga-nexus-boards` NM profile from deprecated M15a.

# Milestone 3: FPGA Programming Infrastructure

- **1. What is it?** The safe wrapper (`FPGAProgrammer` + `common/bitstream.py` + `common/boards.py`) that validates `.bit` files, locks hardware, runs `openFPGALoader`, and logs outcomes.
- **2. Why necessary?** Prevents corrupt files, wrong-chip bitstreams, path traversal, concurrent JTAG collisions, and misleading "passed" statuses.
- **3. Who/what is responsible?** Gateway PC (`FPGAProgrammer`) and shared validator (`common/bitstream.py`, `common/boards.py`).
- **4. Where?** Executes on the Gateway PC (with header/SHA validation mirrored on the Central Server).
- **5. When?** Every time a programming job leaves the queue and enters `validating` → `programming`.
- **6. Hardware involved?** Gateway PC USB port + PYNQ-Z2 XC7Z020 SRAM.
- **7. Software/tools?** `openFPGALoader -b pynq_z2`, Python stdlib (`fcntl`, `threading`, `hashlib`, `subprocess`).
- **8. How it works?** Checks allowlist → path containment → `.bit` header (`a..e`, part `xc7z020clg400-1`, sync `0xAA995566`) → SHA-256 → acquires `threading.Lock` + `flock` → scans USB/JTAG → executes `openFPGALoader` with `shell=False` and `120 s` timeout.
- **9. What happens internally?** Reads leading 4 KiB + file size for fast header verification, streams SHA-256, spawns `/usr/bin/openFPGALoader`, strips `\x00` bytes from stdout/stderr, writes JSONL audit record, releases locks in `finally`.
- **10. Component communication?** `JobManager` calls `FPGAProgrammer.program(req)` → invokes `openFPGALoader` subprocess → USB-JTAG writes XC7Z020 SRAM.
- **11. Expected inputs?** `ProgrammingRequest(board_id, bitstream_path, job_id, expected_sha256, timeout_seconds, requested_by)`.
- **12. Expected outputs?** Structured result JSON (`status`, `hardware_test_status`, `return_code`, `duration_ms`, `error`) + JSONL entry in `data/logs/programming.log`.
- **13. What can go wrong?** Wrong part, corrupt header, SHA mismatch, symlink escape, busy lock, missing `openFPGALoader`, timeout, non-zero exit code.
- **14. How to diagnose?** Inspect `result.error.code`, `result.programming.stderr`, `data/logs/programming.log`, and run `gateway.agent validate`.
- **15. How to test?** `tests/test_m3_programmer.py` (24 unit tests) + live SRAM load of `nexus_blink.bit`.
- **16. Acceptance criteria?** Bad inputs rejected before touching USB; valid `nexus_blink.bit` loads cleanly with `rc=0` and `requires_user_confirmation`.
- **17. Already completed?** 24/24 unit tests PASS + 4 live physical SRAM loads preserved (`m3-live-probe-001/002`, `m4-live-001`, M9 `673a8e33...` with LED0 ~1 Hz visually confirmed).
- **18. Remaining?** Remove legacy SSH fields from `common/boards.py`; add `--ftdi-serial` pinning before enabling multiple identical boards.

# Milestone 4: Gateway Agent Development

- **1. What is it?** The persistent Python service (`gateway/agent.py` + `GatewayRemoteClient` + `GatewayJobManager` + `BoardManager`) bridging the central server to `FPGAProgrammer`.
- **2. Why necessary?** Automates board discovery, heartbeats, job downloading, FIFO queuing, crash recovery, and result reporting with zero inbound ports.
- **3. Who/what is responsible?** Python gateway agent daemon running on the HP 280 Pro G4 SFF.
- **4. Where?** Gateway PC (`~/fpga-nexus/gateway/`).
- **5. When?** Continuously running while the lab is open.
- **6. Hardware involved?** Gateway PC + attached USB-JTAG boards.
- **7. Software/tools?** Python 3.12.3 stdlib (`sqlite3` WAL, `queue.Queue`, `threading`, `ssl`, `urllib`), `common/ws.py`.
- **8. How it works?** Opens outbound `wss://.../ws/gateway` with Bearer token, sends `register` + 6-axis board snapshot, heartbeats periodically, receives `job_assign`, downloads `.bit` over HTTPS, re-hashes SHA-256, runs FIFO job manager, posts `job_update`/`job_result` to thread-safe outbox.
- **9. What happens internally?** Single socket-owning loop drains `_outbox` and calls `ws.recv_json(timeout=0.1)` (eliminating M9 SSLSocket r/w races). Exponential backoff (`0.2 s` → `15 s`) handles network blips.
- **10. Component communication?** Outbound WSS control channel + HTTPS GET `/api/v1/gateway/jobs/{id}/bitstream` to central server.
- **11. Expected inputs?** Server WS URL, `gateway_id`, pre-provisioned Bearer token, optional CA cert.
- **12. Expected outputs?** Live board presence on server, downloaded `.bit` in `data/jobs/`, updated `data/gateway.db`, WSS `job_result`.
- **13. What can go wrong?** Invalid token (`401`), server down, SHA mismatch on download, power loss mid-job, disk full.
- **14. How to diagnose?** Check agent stdout, `gateway.agent jobs list`, `gateway.agent jobs logs <id>`, and server `audit_log`.
- **15. How to test?** `tests/test_m4_job_manager.py` (7), `test_m5_board_manager.py` (4), `test_m6_gateway_server.py` (2).
- **16. Acceptance criteria?** Auto-reconnect works, queued jobs run after reconnect, interrupted jobs recovered safely on restart.
- **17. Already completed?** All 13 gateway-layer tests PASS + verified live in M9 localhost TLS loopback.
- **18. Remaining?** Archive/stop using `ssh_coordinator.py`; add disk cleanup for `data/jobs/*.bit`; test across two separate PCs.

# Milestone 5: Website & Backend Integration

- **1. What is it?** The user-facing FPGA Nexus website (`web/`) and central HTTP/WSS server (`server/`) handling login, boards, reservations, projects, `.bit` upload, job tracking, and audit logs.
- **2. Why necessary?** Gives students a simple browser interface instead of requiring CLI scripts or lab credentials.
- **3. Who/what is responsible?** Central server (`NexusServer`) serving static ES2022 SPA (`web/`).
- **4. Where?** Central server host (currently localhost `:8443`; separate host in M8 deployment).
- **5. When?** Every time a student interacts with the platform before and after programming.
- **6. Hardware involved?** Server CPU/disk/NIC only (zero FPGA USB access, zero synthesis!).
- **7. Software/tools?** Python stdlib `ThreadingHTTPServer`, `ssl`, `sqlite3` WAL, vanilla HTML5/CSS3/ES2022 JS (`web/`).
- **8. How it works?** Same-origin SPA calls `/api/v1/*` with Bearer token in `sessionStorage`, computes SHA-256 via Web Crypto, posts raw `.bit` with optional `X-Project-Id`, and polls every 2 s while jobs are active.
- **9. What happens internally?** `_handle_job_submit` validates auth, reservation, headers, optional project ownership/board match, stages `.{id}.uploading.bit`, validates header/SHA, inserts `remote_jobs`, links project metadata, dispatches WSS `job_assign`.
- **10. Component communication?** Browser HTTPS ↔ `NexusServer` ↔ SQLite `central.db` ↔ WSS `GatewayRemoteClient`.
- **11. Expected inputs?** User form actions and Xilinx `.bit` binary uploads.
- **12. Expected outputs?** `200`/`201`/`202` JSON responses, updated UI tables, lifecycle stepper, and clear error toasts.
- **13. What can go wrong?** Non-`.bit` file, missing reservation, wrong board project link, invalid SHA, expired session (`401`), offline gateway (job stays `queued`).
- **14. How to diagnose?** Check browser DevTools Network tab, job detail JSON drawer, and admin `Audit Log` view.
- **15. How to test?** `tests/test_m7_host_server.py` (3) and `tests/test_m11_m12_web_api.py` (9).
- **16. Acceptance criteria?** Complete register → login → reserve → project → upload → status flow works with zero rewrite of gateway pipeline.
- **17. Already completed?** Core SPA + REST + `X-Project-Id` + UI/UX redesign all PASS (12/12 tests).
- **18. Remaining?** Hide/remove deprecated SSH Terminal tab, `/api/v1/sessions*`, `/ws/terminal`, and "SSH: Mock Mode" banners; run real GUI browser screenshot check.

# Milestone 6: Board Reservation & Resource Management

- **1. What is it?** Exclusive single-owner reservations, TTL expiry, busy guards, 6-axis board states, and per-board FIFO queues preventing multi-user conflicts.
- **2. Why necessary?** Multiple students share limited physical FPGAs; uncoordinated writes would destroy ongoing experiments.
- **3. Who/what is responsible?** `CentralStore` (`server/db.py`) + `BoardManager` + `GatewayJobManager`.
- **4. Where?** Central server DB (`reservations`, `boards`, `remote_jobs`) and gateway DB (`board_states`, `jobs`).
- **5. When?** Before any upload (`POST /api/v1/jobs`) and continuously until release or TTL expiration.
- **6. Hardware involved?** Shared physical PYNQ-Z2 boards.
- **7. Software/tools?** SQLite WAL partial unique index, background `_sweep_loop`, `threading.Lock` + `fcntl.flock`.
- **8. How it works?** First user claiming `available` board gets an `active` row with `expires_at`. DB index rejects any concurrent second claim (`409`). Release is blocked while jobs are active (`409 board_busy`).
- **9. What happens internally?** Partial index `ON reservations(board_id) WHERE status = 'active'` guarantees atomicity. UI shows live `MM:SS` countdown pill (amber `<5m`, red `<1m`).
- **10. Component communication?** Browser reserves/releases via HTTPS REST; gateway reports `programming_state` via WSS `board_status`.
- **11. Expected inputs?** `board_id`, authenticated `user_id`, `ttl_seconds` (`1–86400`).
- **12. Expected outputs?** Updated 6-axis board object (`availability`, `reservation`) and `audit_log` events.
- **13. What can go wrong?** Forgotten reservation (solved by TTL expiry), crash mid-job (solved by startup recovery), release race (solved by `board_busy`).
- **14. How to diagnose?** Inspect `GET /api/v1/boards`, `audit_log`, and `gateway.agent board-status`.
- **15. How to test?** `tests/test_m5_board_manager.py` (4) and `tests/test_m8_auth_reservation.py` (3).
- **16. Acceptance criteria?** Two concurrent users can never reserve or program the same board simultaneously; expired reservations auto-free.
- **17. Already completed?** Implemented and verified across all unit and TLS integration tests (including fixed M8 query flake).
- **18. Remaining?** Remove harmless legacy `terminate_board_ssh_sessions()` hook during SSH retirement cleanup.

# Milestone 7: Security & Access Control

- **1. What is it?** Authentication, authorization, SQLi protection, rate limiting, TLS transport, file validation, web security headers, and audit logging.
- **2. Why necessary?** Protects campus network, gateway PC, user accounts, and physical hardware from misuse or attack.
- **3. Who/what is responsible?** `common/security.py`, `common/bitstream.py`, `server/db.py`, `server/app.py`, `gateway/services/programmer.py`, `web/`.
- **4. Where?** Enforced at every trust boundary (browser, server, gateway).
- **5. When?** On every single HTTP request, WebSocket handshake, file upload, and subprocess call.
- **6. Hardware involved?** Server/gateway OS permissions (`0600` TLS key, `plugdev` USB rule).
- **7. Software/tools?** `hashlib.scrypt`, `hmac.compare_digest`, `secrets`, `ssl` TLS 1.2+, `SlidingWindowLimiter`, CSP headers.
- **8. How it works?** Layered defense-in-depth: never trust one check alone. Parameterized SQL + strict allowlists + PRAGMAs stop SQLi; `shell=False` stops command injection; hashed tokens protect DB leaks.
- **9. What happens internally?** Failed logins increment per-IP & per-IP+user sliding windows (`429` + `Retry-After`). Invalid uploads fail before touching disk. Audit log strips control characters.
- **10. Component communication?** Encrypted HTTPS/WSS everywhere (`TLSv1.2` minimum).
- **11. Expected inputs?** Passwords, Bearer tokens, raw `.bit` streams, REST JSON bodies, query params.
- **12. Expected outputs?** Authorized actions or clean `400`/`401`/`403`/`409`/`413`/`429` JSON errors (never stack traces).
- **13. What can go wrong?** Self-signed cert warnings on WAN, leaked gateway token, stale `.bit` files filling disk, CSRF if cookies are ever added later.
- **14. How to diagnose?** Review admin `Audit Log`, inspect TLS cert dates/perms, run `test_security_sqli_hardening.py`.
- **15. How to test?** `tests/test_security_sqli_hardening.py` (3) + `test_m8` + `test_m3` traversal tests.
- **16. Acceptance criteria?** Zero SQLi, zero XSS sinks, zero `shell=True`, TLS >= 1.2 with CA cert, automated cleanup active.
- **17. Already completed?** `scrypt`, hashed tokens, SQLi PRAGMAs, `429` rate limiters, COOP/PP/CSP headers, traversal guards — all PASS (`66/66` suite).
- **18. Remaining?** CA-issued TLS certs, automated bitstream retention cleanup, gateway token rotation procedure, external pen-test, retiring deprecated SSH code.

# Milestone 8: Testing & Verification

- **1. What is it?** Complete validation of the **new** USB-JTAG architecture end-to-end across separate Host PC, Central Server, and Gateway PC with real physical hardware.
- **2. Why necessary?** Loopback tests and mocked loaders cannot catch real campus firewall issues, TLS CA errors, USB disconnects, or browser rendering bugs.
- **3. Who/what is responsible?** QA / project team + lab evaluator.
- **4. Where?** Across real Host PC, Central Server host, HP 280 Pro G4 gateway, and PYNQ-Z2 board.
- **5. When?** Final gate after M5 cleanup and M7 production TLS setup.
- **6. Hardware involved?** Separate machines + PYNQ-Z2 (+ optional 2nd board on powered USB hub).
- **7. Software/tools?** `/usr/bin/python3 -m unittest`, real browser, `openFPGALoader`, `curl`/`openssl s_client`.
- **8. How it works?** Runs unit tests → TLS integration tests → failure injection → multi-user conflict test → live web-to-PYNQ-Z2 `nexus_blink.bit` programming → evaluator sign-off.
- **9. What happens internally?** Records exact timestamps, job IDs, SHA-256 digests, `return_code`, `audit_log` rows, and physical LED/behavior observations without altering runtime logs.
- **10. Component communication?** Real network paths across separate hosts (`wss://`, `https://`, USB-JTAG).
- **11. Expected inputs?** Clean deployed M1–M7 system + test `.bit` files (valid, wrong-part, corrupt).
- **12. Expected outputs?** Signed test report with real captured logs, screenshots, and pass/fail matrix.
- **13. What can go wrong?** Campus firewall blocking server port, expired CA cert, browser Web Crypto blocked over plain HTTP (must use HTTPS or localhost!).
- **14. How to diagnose?** Check `openssl s_client`, `ss -tlnp`, server/gateway logs, and browser console.
- **15. How to test?** Execute `HW-01`..`HW-06`, `UI-01`, `SEC-01` from Document 11 (`11_TESTING_AND_VERIFICATION_STRATEGY.pdf`).
- **16. Acceptance criteria?** 100% pass on new-arch automated suite + live multi-machine upload-to-LED0 confirmation + failure/conflict tests.
- **17. Already completed?** Localhost TLS loopback E2E (M9) and 66/66 automated unit/TLS tests verified historically.
- **18. Remaining?** **NOT STARTED** for the new architecture across separate machines, with CA certs, GUI screenshots, and SSH code retired.
