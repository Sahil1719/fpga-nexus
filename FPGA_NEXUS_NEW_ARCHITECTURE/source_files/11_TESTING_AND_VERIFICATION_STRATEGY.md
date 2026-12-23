---
title: Testing & Verification Strategy
subtitle: Unit, Integration, Security, Hardware, Multi-User, and End-to-End Test Matrix
label: Document 11 · Testing
doc_id: FNX-NA-11
version: 1.0
date: 2026-12-22
status: 66/66 AUTOMATED PASS
extra: Runner=/usr/bin/python3 -m unittest discover -s tests -v; Last Full Run=66 tests in 59.053s — OK (2026-12-20); HW Live Run=M9 Job 673a8e33... (LED0 ~1 Hz)
summary: Maps every test category required for FPGA Nexus — unit, integration, security/SQLi, multi-user, hardware, failure, and end-to-end — separating already-passed automated tests from pending multi-machine and multi-board hardware validation.
highlights: Automated Suite|66 / 66 PASS|PASS; M9 Loopback HW|LED0 ~1 Hz|PASS; Multi-PC E2E|Not Yet Run|NOT STARTED; Multi-Board HW|Not Yet Run|NOT STARTED
---

# How We Prove the System Works (Without Fooling Ourselves)

Testing a remote hardware platform requires **four different kinds of proof**:

- **Unit tests (mocked hardware):** Fast, repeatable checks of `.bit` parsing, locks, queues, state machines, and security rules — safe to run even when no board is plugged in!
- **TLS loopback integration tests:** Real HTTPS and WSS sockets with real SQLite databases proving components cooperate securely.
- **Physical hardware tests (single board):** Real `openFPGALoader` programming the real PYNQ-Z2 over USB-JTAG, with honest human visual confirmation.
- **Multi-machine & multi-board tests (pending):** Separate Host PC, Central Server, and Gateway PC over the real lab/campus network.

# Existing Verified Automated Test Suite (66 / 66 PASS)

Note: 10 of these 66 tests (`test_m10` and `test_m14`) cover the **deprecated** SSH architecture and will be archived/skipped once legacy SSH routes are retired. The remaining **56 tests** directly validate the new architecture!

| Test File | Tests | Scope | Status |
|---|---|---|---|
| `tests/test_m3_programmer.py` | 24 | Board allowlist, `.bit` parser, SHA-256, traversal, symlinks, dual locks, timeout, `shell=False`, errors | COMPLETED AND VERIFIED |
| `tests/test_m4_job_manager.py` | 7 | FIFO queue, logs, persistence, cancel, duplicate ID, validation error, crash recovery | COMPLETED AND VERIFIED |
| `tests/test_m5_board_manager.py` | 4 | 6-axis states, USB-only != available, reserve/expiry, fault override | COMPLETED AND VERIFIED |
| `tests/test_m6_gateway_server.py` | 2 | Unauthenticated WSS rejection, register/heartbeat/status/reconnect | COMPLETED AND VERIFIED |
| `tests/test_m7_host_server.py` | 3 | Host register, offline-GW queue, no synthesis endpoint, bad SHA/part rejection | COMPLETED AND VERIFIED |
| `tests/test_m8_auth_reservation.py` | 3 | `scrypt`/hashed tokens, cross-user isolation & audit, logout & expiry (flake fixed) | COMPLETED AND VERIFIED |
| `tests/test_m9_e2e_remote_access.py` | 1 | Full localhost TLS E2E with real 4 MB `nexus_blink.bit` (mocked loader) | COMPLETED AND VERIFIED |
| `tests/test_m11_m12_web_api.py` | 9 | Static SPA + CSP, traversal block, board profiles, project CRUD, `X-Project-Id` upload & failure non-mutation | COMPLETED AND VERIFIED |
| `tests/test_security_sqli_hardening.py` | 3 | SQLite PRAGMAs, SQLi payloads across all inputs/headers, `429` rate limit + COOP/PP | COMPLETED AND VERIFIED |
| `tests/test_m10_ssh_architecture.py` | 5 | Legacy SSH policy/mock tests | DEPRECATED |
| `tests/test_m14_sessions_terminal.py` | 5 | Legacy WS terminal tests | DEPRECATED |

# Exact Command to Run the Suite

```terminal:Run full automated regression suite (always system /usr/bin/python3)
/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v
# Last verified run (2026-12-20): Ran 66 tests in 59.053s — OK
```

# Pending New-Architecture Hardware & Multi-Machine Test Cases

| Test ID | Scenario | Expected Result | Status |
|---|---|---|---|
| `HW-01` | Re-run live USB-JTAG E2E via **new web console** (no SSH) | Upload `nexus_blink.bit` in browser → `programmed`, `rc=0`, LED0 ~1 Hz | NOT STARTED |
| `HW-02` | Unplug USB cable mid-reservation and submit job | Gateway reports `usb_not_detected` / `failed`, lock released, board `unavailable` | NOT STARTED |
| `HW-03` | Two simultaneous browser users click Reserve | Exactly one gets `200`; second gets `409 already_reserved` | PARTIALLY COMPLETED (API tested) |
| `HW-04` | Power-cycle PYNQ-Z2 after SRAM load | LED0 stops (volatile SRAM cleared); board re-detects `available` | NOT STARTED |
| `HW-05` | Separate Host PC + Server + Gateway over IIT LAN | Real CA cert TLS verified, `wss://` reconnect on network blip | NOT STARTED |
| `HW-06` | Two PYNQ-Z2 boards on powered USB hub | Serial-pinned `--ftdi-serial` routes each job to exact right board | NOT STARTED |
| `UI-01` | Real GUI browser visual/responsive audit | Desktop + mobile screenshots checked (Chromium/Playwright needed) | NOT STARTED |
| `SEC-01` | External penetration & upload fuzzing audit | Zero bypasses, clean `400`/`401`/`403`/`429` handling | NOT STARTED |
