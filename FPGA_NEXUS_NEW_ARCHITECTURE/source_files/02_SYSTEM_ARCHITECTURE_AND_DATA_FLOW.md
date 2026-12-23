---
title: System Architecture & Data Flow
subtitle: Control Plane, Binary Bitstream Data Plane, and End-to-End 8-Step Lifecycle
label: Document 02 · Architecture
doc_id: FNX-NA-02
version: 1.0
date: 2026-12-22
status: NEW ARCHITECTURE (ACTIVE)
extra: Control Channel=Outbound RFC 6455 WSS (TLS 1.2+); Binary Channel=Authenticated HTTPS (0% Base64 bloat); Persistence=SQLite WAL (central.db + gateway.db); Max Bitstream=16 MiB default cap (check common/bitstream.py)
summary: Traces a single bitstream from Verilog source on a student's Host PC all the way through the web console, central coordination server, outbound gateway agent, and USB-JTAG cable into XC7Z020 SRAM — and tracks the status report returning to the browser.
highlights: End-to-End Steps|8 Clear Stages|COMPLETE; Inbound GW Ports|0 Required|PASS; Transfer Format|Raw Binary + SHA|PASS; DB Mode|SQLite WAL|PASS
---

# Following One Bitstream Through the Whole System

Think of sending a parcel from Mumbai to a lab bench at IIT Dharwad. You pack the parcel at home (Host PC), buy a tracked shipping label and drop it at the post office (Website + Central Server), a trusted courier already inside the lab picks it up (Gateway Agent pulling over HTTPS), checks the tamper seal (SHA-256) and room booking (Reservation), places it carefully into the exact locked box (USB-JTAG into PYNQ-Z2), and sends back a signed delivery receipt (Job Result).

[[DIAGRAM:03_end_to_end_data_flow|Figure 2.1 — Complete 8-step bitstream and status data flow from Host PC to PYNQ-Z2 and back.]]

# Two Separate Planes: Control vs. Binary Data

A smart design choice carried over from Milestones 6–9 is splitting **small control messages** from **large binary files**:

- **Control Plane (`wss://.../ws/gateway`):** Pure-stdlib RFC 6455 WebSocket initiated **outbound** by the gateway PC. Carries tiny JSON messages (`register`, `heartbeat`, `board_status`, `job_assign`, `job_update`, `job_result`). Because the gateway calls out, university firewalls and NAT routers do not need open inbound ports!
- **Binary Data Plane (`https://.../api/v1/jobs` & `/api/v1/gateway/jobs/{id}/bitstream`):** Transfers raw 4 MB `.bit` files using `application/octet-stream`. Streaming directly avoids the ~33% size bloat of Base64-over-JSON and keeps WebSocket frames capped at `1 MiB` (preventing memory exhaustion).

# Step-by-Step Technical Breakdown

| Step | Location | What Happens Internally |
|---|---|---|
| 1. Build `.bit` | Host PC | Student runs Yosys 0.71, `nextpnr-himbaechel`, and `fpga-as` to generate a Xilinx 7-series `.bit` file (`4,045,667 B` for `nexus_blink.bit`). |
| 2. Client Hash | User Browser | `api.js` reads the file as an `ArrayBuffer` and computes SHA-256 via Web Crypto (`crypto.subtle.digest`) before upload. |
| 3. Server Validation | Central Server | Checks Bearer token, rate limits, reservation ownership, optional `X-Project-Id` ownership/board match, `X-Board-Id` & `X-Bitstream-SHA256` regex, file size cap, `.bit` magic bytes, tagged fields `a..e`, target part `xc7z020clg400-1`, and sync word `0xAA995566`. Stages as `.{job_id}.uploading.bit`, then atomically replaces into `{job_id}.bit`. |
| 4. Persist & Dispatch | Central Server | Inserts row in `remote_jobs` (`status='queued'`), optionally updates `projects.last_bitstream_*`, pushes `job_assign` onto the gateway's thread-safe `queue.Queue` outbox (`status='dispatched'`). |
| 5. Fetch & Re-hash | Gateway PC | `GatewayRemoteClient` downloads raw `.bit` over authenticated HTTPS to `data/jobs/{job_id}.bit.part`, verifies streaming byte cap and SHA-256, atomically replaces into `{job_id}.bit`. |
| 6. Lock & Probe | Gateway PC | `FPGAProgrammer` acquires non-blocking `threading.Lock` + POSIX `fcntl.flock`, re-validates `.bit`, runs `lsusb` (`0403:6010`) and `openFPGALoader --detect` (`xc7z020`). |
| 7. Program SRAM | PYNQ-Z2 | Runs `["/usr/bin/openFPGALoader", "-b", "pynq_z2", "<path>"]` with `shell=False`. Loads volatile SRAM in ~`5.6–5.9 s` (verified historically in M3/M4/M9). |
| 8. Report Result | Gateway -> UI | Releases locks, appends structured JSONL to `data/logs/programming.log`, sends `job_result` via WSS outbox to server. Browser's 2 s adaptive poll shows `programmed` and `requires_user_confirmation`. |

# Trust Boundaries & Component Separation

- **Untrusted zone:** User browser & Host PC (inputs validated on both client and server).
- **Coordination zone:** Central Server (`NexusServer`) — holds user credentials (`scrypt`), hashed tokens, reservations, staged bitstreams, and audit logs. Never touches USB hardware.
- **Physical lab zone:** Ubuntu Gateway PC — holds only a pre-provisioned gateway Bearer token, board locks, local job history (`data/gateway.db`), and USB access to the FPGA.
- **Hardware target:** PYNQ-Z2 — receives configuration bits only; runs zero network or Linux services in this architecture.

# Single-Thread SSL Socket Ownership (Critical Lesson from M9)

During the first live TLS end-to-end test in Milestone 9, concurrent threads calling `send_json()` and `recv_json()` on Python's `ssl.SSLSocket` caused a real OpenSSL read/write race and a 30-second timeout. The fix (ADR-010) routes **every** outbound WebSocket frame through a thread-safe `queue.Queue` drained by the single socket-owning loop (`recv_json(timeout=0.1)`). Keep that pattern intact as the platform scales.
