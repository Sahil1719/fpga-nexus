---
title: Website-to-Gateway Communication
subtitle: HTTPS REST APIs, Outbound Authenticated WSS Control Channel, and Raw Binary Bitstream Transfer
label: Document 06 · Communication
doc_id: FNX-NA-06
version: 1.0
date: 2026-12-22
status: COMPLETED AND VERIFIED (LOOPBACK)
extra: REST=HTTPS :8443 (/api/v1/*); Control WS=Outbound wss:// /ws/gateway; Auth=scrypt User Bearer + Hashed GW Bearer; Deprecated=/ws/terminal & /api/v1/sessions*
summary: Documents the actual REST API endpoints, JSON payloads, WebSocket message types, and binary upload contract connecting the browser SPA, central server, and outbound Ubuntu gateway agent. Marks the deprecated SSH terminal endpoints clearly so future cleanup knows exactly what to retire.
highlights: Gateway Ports Open|0 Inbound|PASS; REST Endpoints|10+ Verified|PASS; Binary Bloat|0% (Raw Stream)|PASS; WAN / CA Certs|Not Yet Done|NOT STARTED
---

# How Two Distant Computers Talk Without Opening Firewall Holes

In a university lab like IIT Dharwad, opening random incoming ports on a lab PC invites trouble and usually violates campus network rules. FPGA Nexus solves this with an **outbound call**: the gateway PC calls *out* to the central server over `wss://` (encrypted WebSocket) and keeps that line open, just like calling a reception desk and saying, "I'm ready — hand me jobs whenever a student uploads one!"

[[DIAGRAM:06_website_backend_communication|Figure 6.1 — Active HTTPS REST and outbound WSS communication channels (deprecated terminal channel marked).]]

# Implemented Website <-> Server REST APIs

| Method & Endpoint | Status | Purpose / Headers |
|---|---|---|
| `GET /health` | COMPLETED AND VERIFIED | Returns `service`, `status: "ok"`, `build_location: "host_pc_only"`. |
| `POST /api/v1/auth/register` | COMPLETED AND VERIFIED | Creates standard user (`scrypt` hash, rate-limited `429`). |
| `POST /api/v1/auth/login` | COMPLETED AND VERIFIED | Returns Bearer token (stored as SHA-256 hash in SQLite; `429` on brute force). |
| `POST /api/v1/auth/logout` | COMPLETED AND VERIFIED | Revokes active session token immediately. |
| `GET /api/v1/auth/me` | COMPLETED AND VERIFIED | Returns authenticated user profile. |
| `GET /api/v1/board-profiles` | REQUIRES MODIFICATION | Lists allowlisted boards (`pynq_z2`). Still includes legacy SSH fields to retire later. |
| `GET /api/v1/boards` | REQUIRES MODIFICATION | Live 6-axis board inventory (`availability`, `reservation`, `gateway_status`). |
| `POST /api/v1/boards/{id}/reserve` | COMPLETED AND VERIFIED | Reserves board with TTL (`1–86400 s`). Single owner enforced by partial UNIQUE index. |
| `POST /api/v1/boards/{id}/release` | COMPLETED AND VERIFIED | Releases board if no active job is running. |
| `GET/POST/DELETE /api/v1/projects[/{id}]` | COMPLETED AND VERIFIED | User-scoped project metadata CRUD (never runs synthesis). |
| `POST /api/v1/jobs` | COMPLETED AND VERIFIED | Raw `application/octet-stream` `.bit` upload with `X-Board-Id`, `X-Filename`, `X-Bitstream-SHA256`, optional `X-Project-Id` / `X-Host-Id`. |
| `GET /api/v1/jobs[/{id}]` | COMPLETED AND VERIFIED | Lists viewer's jobs (all for admin) or fetches single job detail. |
| `GET /api/v1/audit?limit=N` | COMPLETED AND VERIFIED | Admin-only structured security/operations audit trail (`400` on non-int `limit`). |
| `POST /api/v1/sessions*`, `GET /ws/terminal` | DEPRECATED | Belong to discarded PYNQ Linux SSH design; still present in code pending cleanup. |

# Example JSON Payloads (Implemented Contracts)

```json:Job submission response (HTTP 202 — actual server/app.py format)
{
  "job": {
    "job_id": "673a8e33-efde-4c5f-9677-f8596e1991f7",
    "board_id": "pynq_z2",
    "filename": "nexus_blink.bit",
    "size_bytes": 4045667,
    "sha256": "7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747",
    "fpga_part": "xc7z020clg400-1",
    "status": "dispatched",
    "hardware_test_status": "not_run"
  },
  "dispatched": true
}
```

When the optional `X-Project-Id` header is provided on `POST /api/v1/jobs`, the response also includes `"project"` showing the updated `last_bitstream_name`, `last_bitstream_sha256`, and `last_bitstream_size` (only updated after validation and job creation succeed).

# Implemented Gateway <-> Server WSS Protocol (`/ws/gateway`)

- **`register` (GW → Server):** Publishes `gateway_id`, `capabilities`, and current `boards` snapshot. Triggers server to dispatch any queued jobs waiting for that gateway.
- **`heartbeat` (GW → Server):** Keeps gateway `online` and refreshes `last_heartbeat_at`; server replies `heartbeat_ack`.
- **`board_status` (GW → Server):** Updates live USB/JTAG detection, `operational_status`, and `programming_state`.
- **`job_assign` (Server → GW):** Sends `job_id`, `board_id`, `filename`, `sha256`, `size_bytes`, `fpga_part`, and `download_path` (`/api/v1/gateway/jobs/{job_id}/bitstream`).
- **`job_cancel` (Server → GW, Step C):** Requests cancellation of a queued/downloading job before programming starts.
- **`board_scan` (Server → GW, Step C):** Admin-triggered on-demand USB/JTAG refresh; gateway replies with fresh `board_status`.
- **`job_update` (GW → Server):** Streams `validating`, `programming`, `programmed`, `failed`, or `cancelled` transitions (with optional `note` recorded in `job_events`).
- **`job_result` (GW → Server):** Delivers full result JSON (`status`, `hardware_test_status`, `return_code`, `error`); server replies `job_result_ack`.

Additional Step C REST endpoints implemented and active post-Step-D (69/69 automated tests PASS, legacy `/api/v1/sessions*` & `/ws/terminal` retired): `POST /api/v1/jobs/{id}/cancel`, `GET /api/v1/jobs/{id}/logs`, `POST /api/v1/jobs/{id}/hardware-confirm`, `POST /api/v1/boards/{id}/scan` (admin), and `GET /api/v1/gateways` (admin, zero token hashes).

Unknown message types are **safely ignored** — there is zero remote shell execution message type.

> **NOTE:** Current Network Verification Scope | All automated and live tests so far ran over **localhost TLS 1.2+ loopback** with a self-signed X.509 certificate. Multi-machine campus LAN / WAN deployment with CA-signed certificates is **NOT STARTED**.
