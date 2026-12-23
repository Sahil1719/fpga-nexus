# FPGA Nexus — Network & Controlled SSH Architecture (Milestone 10)

_Status: Architecture Finalized (Hardware SSH Integration Pending M15)_
_Last Updated: 2026-12-19_

## 1. Verified Hardware & Network Baseline

| Component | Verified State (2026-12-19) | Impact |
|---|---|---|
| Gateway Host OS | Ubuntu 24.04 (`Python 3.12.3`) | Uses `/usr/bin/python3` (`cryptography`, `pycairo`, `PangoCairo`, `pygments`). Note: openXC7 venv lacks `cryptography`. |
| Network Interfaces | `lo` (`127.0.0.1/8`), `enp1s0` (`10.240.158.21/23`) | Single physical Ethernet NIC only — **no dedicated board NIC available yet**. |
| PYNQ-Z2 microSD | **Not prepared** (no PYNQ Linux image) | Direct board SSH cannot be tested on hardware yet. |
| USB/JTAG Attachment | Currently detached (`lsusb` shows mouse + keyboard only) | Earlier M3/M4/M5/M9 live programming runs are preserved in `data/gateway.db` and `data/logs/programming.log`. |
| Node.js / npm | **Not installed** | Repository keeps zero-install pure-stdlib Python backend + zero-build ES2022/HTML5/CSS3 frontend. |

## 2. Chosen SSH Architecture: Direct Board PS SSH (Gateway-Coordinated)

Users **never** receive shell access on the Ubuntu gateway PC. Wherever a board includes a Linux-capable Processing System (PS), SSH sessions target **the FPGA board directly**, coordinated and authorized through the central server and gateway:

```text
+---------------+    HTTPS / WSS     +-------------------+    Outbound WSS    +---------------------+
| User Browser  | -----------------> | FPGA Nexus Server | <----------------- | Ubuntu Gateway PC   |
| (Web SPA +    |  REST /api/v1/*    | (Auth, Reserve,   |  control + status  | (Board Discovery,   |
|  Terminal UI) |  WSS /ws/terminal  |  Projects, Audit, |  job_assign        |  USB/JTAG Program,  |
|               |  (single-use 30s   |  Session Ticket)  |                    |  SSH Coordinator)   |
|               |   WS ticket auth)  +-------------------+                    +----+-----------+----+
+---------------+                                                                  |           |
                                                                          USB/JTAG |           | Isolated Board
                                                                   (openFPGALoader)|           | Ethernet (M15)
                                                                                   v           v
                                                                              +---------------------+
                                                                              | PYNQ-Z2 (XC7Z020)   |
                                                                              | PL SRAM + PS Linux  |
                                                                              | OpenSSH (:22) [M15] |
                                                                              +---------------------+
```

### Non-Linux FPGA Boards
For FPGA boards without a Linux-capable PS (e.g., future Artix-7 boards such as Numato Mimas A7 once hardware is acquired):
- `has_linux_ps = False`, `ssh_supported = False`, `access_modes = ("jtag_sram",)`.
- SSH session creation is rejected with HTTP `400 ssh_not_supported`.
- Only gateway-managed JTAG programming (and future read-only UART/telemetry if added) is allowed.
- Gateway host shell access remains **strictly prohibited**.

## 3. Target Lab Network Topology (When Hardware Arrives — M15)

### Option A (Recommended): Dedicated USB-to-Gigabit Ethernet Adapter
- Keep `enp1s0` on the campus/lab LAN (`10.240.158.0/23`) for outbound `wss://` / `https://` communication with the central server.
- Plug a USB 3.0 Gigabit Ethernet adapter (e.g., `enx...`) into the gateway PC and connect the PYNQ-Z2 Ethernet port (directly or via an unmanaged switch for multiple boards).
- Assign an isolated private subnet:
  - Gateway board NIC: `192.168.100.1/24` (no default route, no IP forwarding / NAT to campus LAN by default).
  - PYNQ-Z2 PS Linux: `192.168.100.10/24` (static IP or `dnsmasq` static DHCP lease keyed by MAC).
  - Firewall (`nftables`/`ufw`): allow SSH (`tcp/22`) only from `192.168.100.1` to `192.168.100.0/24`.

### Option B (Alternative): Managed Switch VLAN
- If an extra NIC is unavailable and a managed switch is available, place the PYNQ-Z2 on an isolated VLAN reachable only by the gateway host via firewall ACLs.

## 4. Security Controls for Controlled SSH Sessions

| Control | Implementation |
|---|---|
| Authentication | User must hold a valid Bearer session token (`scrypt`-backed login). |
| Reservation Binding | `POST /api/v1/sessions` requires an **active reservation owned by the requesting user** for the target board. |
| Single-Use WS Ticket | Browser requests `POST /api/v1/sessions/{id}/ticket` (30 s TTL, stored as SHA-256 hash). Sent inside the **first WebSocket JSON frame** (`{"type": "auth", "ticket": "..."}`), never in query strings or server logs. Ticket is atomically consumed on first use. |
| Zero Gateway Shell | `gateway/services/ssh_coordinator.py` never executes `/bin/bash`, `/bin/sh`, or `subprocess(..., shell=True)`. Only allowlisted board targets are accepted. |
| SSRF / Subnet Allowlist | `SSHPolicy` validates target host IP against `allowed_cidrs` (default `192.168.100.0/24`, rejecting loopback, metadata `169.254.169.254`, and arbitrary external IPs). |
| Username & Port Validation | Strict regex `^[a-z_][a-z0-9_-]{0,31}$` and port allowlist (default `{22}`). |
| Lifecycle & Auto-Kill | Session TTL is capped to the reservation's `expires_at`. Releasing or expiring a reservation immediately terminates attached SSH sessions (`reason=reservation_released` / `reservation_expired`) and closes the active WebSocket relay. |
| Idle Timeout | Configurable idle timeout (default 300 s) closes abandoned sessions. |
| Audit Trail | `session_create`, `session_ticket`, `session_connect`, `session_denied`, `session_terminate`, and `session_expired` are recorded in `audit_log`. |

## 5. Development Mode vs. Hardware Mode

Because no PYNQ Linux microSD card or dedicated Ethernet NIC is available yet:
- **`mode = "mock"` (Active in M10–M14):** Uses `MockBoardSSHSession`, a pure-Python deterministic simulator of a PYNQ-Z2 Linux console. Every banner and response is visibly labeled `[MOCK SSH SIMULATOR — NO HARDWARE]`. Zero OS commands are executed.
- **`mode = "direct_ssh"` (Prepared Stub for M15):** `OpenSSHBoardSession` raises `SSHHardwareUnavailableError` until real board Ethernet, PYNQ Linux image, OpenSSH server, and per-board host-key pinning are verified on hardware.
