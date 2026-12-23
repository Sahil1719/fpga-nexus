# FPGA Nexus — Detailed System Block Diagram & Component Guide

**Snapshot:** Post-security-audit USB-JTAG architecture (Arctic White User + Admin Portals, Project Bitstream Library).

> Legacy PYNQ Linux / SD-card / direct board SSH (`ssh_coordinator.py`, `terminal.js`, `/api/v1/sessions`, `/ws/terminal`) has been **retired**. Only the dormant `ssh_sessions` SQLite table remains read-only for historical records. See [README.md](README.md) for the full docs index or open [architecture-block-diagram.html](architecture-block-diagram.html) locally for the interactive diagram with offline narration.

---

## 1. Master System Block Diagram

```mermaid
flowchart TB
    subgraph CLIENTS["1. Users & External Clients"]
        USER["Browser User (Standard)\nRegisters, logs in, reserves live boards,\nmanages projects & bitstreams, programs FPGA"]
        ADMIN["Browser Admin (admin role)\nManages users, roles, reservations, maintenance,\nanalytics, audit logs, CSV reports & settings"]
        HOSTCLI["Host CLI Client (host/client.py)\nUploads local .bit via HTTPS, registers host,\ntriggers jobs (refuses non-loopback HTTP)"]
    end

    subgraph FRONTEND["2. Web Frontend (web/) — Arctic White, Pure JS/CSS, Zero innerHTML"]
        INDEX["web/index.html & styles.css\nSPA shell, CSP-compatible markup,\nversioned assets (?v=20261223.2)"]
        APIJS["web/static/js/api.js\nFetch API wrapper, Bearer token (sessionStorage),\nSHA-256 hashing & error normalization"]
        APPJS["web/static/js/app.js — User Portal\nDashboard, Explore Boards, My Projects (upload),\n5-Step Upload & Program, My Jobs + Last-Submission, My Account"]
        ADMINJS["web/static/js/admin.js — Admin Portal\nDashboard KPIs, Users, Reservations, Hardware/Gateways,\nJobs, Projects, Analytics, Audit Log, Settings"]
    end

    subgraph SERVER["3. Central Server (server/) — HTTPS TLS 1.2+ (default 127.0.0.1:8443; --host configurable)"]
        SMAIN["server/main.py\nCLI entrypoint, pre-bind SSLContext check,\nSIGHUP TLS cert reload, --provision-gateway,\n--create-admin, --with-local-gateway supervisor"]
        SAPP["server/app.py (NexusServer + NexusRequestHandler)\nREST router, static file server with CSP/nosniff/HSTS,\nrate limiters (login/IP + upload 30/min/user),\nContent-Type/limit guards, Server banner masking, timeout=30"]
        WSHUB["/ws/gateway Hub (inside server/app.py)\nRFC 6455 WSS auth, Sec-WebSocket-Key validation,\nbounded outbox (256), heartbeats, board_status,\njob_dispatch, job_update/job_result allowlist validation"]
        SDB["server/db.py (CentralStore)\nParameterized SQLite WAL store, scrypt login + timing equalization,\nstrict RBAC & ownership checks, live board availability rules,\nreservations, project library quotas, retention purge, audit log"]
    end

    subgraph STORAGE["4. Server Storage & Security Artifacts (data/server/)"]
        CDB[("central.db (0600, SQLite WAL)\n12 app tables + sqlite_sequence + dormant ssh_sessions")]
        PART[("project_artifacts/ (0700)\nPermanent .bit library per project\n(100 files / 512 MiB quota; never TTL-purged)")]
        BSTG[("bitstreams/ (0700)\nEphemeral job staging .bit files\n(168 h TTL, 2 GiB quota, 1 h orphan cleanup)")]
        TLS["tls/*.crt & *.key (0600)\nTLS cert/key (dev LAN cert; CA planned)"]
    end

    subgraph SHARED["5. Shared Core Library (common/)"]
        SEC["common/security.py\nscrypt hash/verify (bounded n/r/p) + dummy verify,\nSHA-256 bearer tokens, 0600 atomic secret/key I/O,\ncert expiry inspection & secret redaction"]
        BIT["common/bitstream.py\nXilinx 7-series .bit header parser, sync-word check,\nSHA-256 compute, size cap (64 MiB), safe path checks"]
        BRD["common/boards.py\nBoard profile allowlist (e.g. pynq_z2 -> xc7z020)"]
        WS["common/ws.py\nPure-stdlib RFC 6455 WebSocket client/framing\nwith IPv6-safe Host header formatting"]
    end

    subgraph GATEWAY["6. Gateway Agent (gateway/) — Outbound-Only, No Inbound Ports"]
        GAGENT["gateway/agent.py & gateway/config.py\nCLI (scan, list-usb, program, run-agent),\nSIGTERM clean shutdown, token-file/env loading,\nisolated paths & timeouts (120 s default)"]
        RCLIENT["gateway/services/remote_client.py\nOutbound WSS/HTTPS client, strict download URL regex,\nbounded queues (outbox 512 / intake 64),\nnon-blocking scan lock, heartbeats & log streaming"]
        BMGR["gateway/services/board_manager.py\nPer-board live state tracking & availability checks"]
        JMGR["gateway/services/job_manager.py\nPersistent FIFO queue per board, cancellation,\nlog capture, gateway.db (0600) management"]
        PROG["gateway/services/programmer.py\nCross-process flock + in-process lock, bitstream validation,\nprocess-group timeout kill, openFPGALoader argv (shell=False)"]
        DET["gateway/hardware/detector.py & inventory.py\nUSB/FTDI (lsusb/udevadm) & JTAG chain detection,\nvalidated busdev/serial/usb_path selectors,\noptional boards.json fail-closed mapping"]
        GDB[("gateway.db (0600) & data/{jobs,locks,logs,gateway.token}\nLocal job queue, logs, flock locks, 0600 token")]
    end

    subgraph HARDWARE["7. Physical Hardware Layer"]
        USB["USB-JTAG Cable (FTDI Dual-Channel)\nVerified busdev/usb_path via udev rules (plugdev)"]
        FPGA["PYNQ-Z2 Board (XC7Z020-1CLG400)\nJP4 in JTAG mode; receives bitstream directly\n(no SD card, Linux, or board SSH required)"]
    end

    subgraph DEPLOY["8. Production Templates (deploy/ — Not Installed)"]
        SYS["systemd units + gateway.env.example\n+ boards.json.example\n(non-root fpga-nexus, LoadCredential, ProtectSystem=strict)"]
    end

    USER -->|"HTTPS (Browser)"| INDEX
    ADMIN -->|"HTTPS (Browser)"| INDEX
    HOSTCLI -->|"HTTPS REST + Bearer"| SAPP

    INDEX --> APIJS
    APPJS --> APIJS
    ADMINJS --> APIJS
    APIJS -->|"HTTPS REST JSON / Binary"| SAPP

    SMAIN -->|"Creates & supervises"| SAPP
    SMAIN -.->|"Optional --with-local-gateway"| GAGENT
    SAPP <--> WSHUB
    SAPP --> SDB
    WSHUB --> SDB

    SDB --> CDB
    SDB --> PART
    SDB --> BSTG
    SMAIN --> TLS

    RCLIENT -->|"Outbound WSS (/ws/gateway)\n+ HTTPS GET bitstream (no-store)"| WSHUB
    RCLIENT -->|"HTTPS Bearer GET\n/api/v1/gateway/jobs/{id}/bitstream"| SAPP

    GAGENT --> RCLIENT
    GAGENT --> BMGR
    GAGENT --> JMGR
    GAGENT --> DET
    RCLIENT --> JMGR
    RCLIENT --> BMGR
    RCLIENT --> DET
    JMGR --> PROG
    JMGR --> GDB
    PROG --> DET
    PROG -->|"openFPGALoader (shell=False)"| USB
    USB -->|"JTAG Configuration"| FPGA
    DET -->|"lsusb / udevadm / JTAG scan"| USB

    SAPP -.-> SHARED
    SDB -.-> SEC
    SDB -.-> BIT
    SDB -.-> BRD
    RCLIENT -.-> WS
    PROG -.-> BIT
    PROG -.-> BRD
    GAGENT -.-> SEC
    HOSTCLI -.-> BIT
    DEPLOY -.->|"Templates targeting /opt/fpga-nexus"| SMAIN
    DEPLOY -.->|"Templates targeting /opt/fpga-nexus"| GAGENT
```

---

## 2. End-to-End Programming Workflow Sequence

```mermaid
sequenceDiagram
    participant U as User (Browser / app.js)
    participant S as Central Server (server/app.py + db.py)
    participant FS as Server Storage (project_artifacts/ & bitstreams/)
    participant G as Gateway Agent (remote_client.py + job_manager.py)
    participant P as Programmer (programmer.py + openFPGALoader)
    participant B as PYNQ-Z2 (USB-JTAG)

    U->>S: POST /api/v1/auth/login (scrypt verified + rate limited)
    S-->>U: 200 Bearer token (stored in sessionStorage)
    G->>S: WSS /ws/gateway heartbeat + live USB/JTAG scan
    S-->>S: Mark gateway online & board available (live hardware only)
    U->>S: POST /api/v1/boards/{id}/reserve
    S-->>U: 201 Active reservation (unique per board)
    U->>S: POST /api/v1/projects/{pid}/artifacts (.bit + SHA-256)
    S->>FS: Validate header/size/ext, atomic save to project_artifacts/{aid}.bit
    S-->>U: 201 Saved permanently in project library
    U->>S: POST /api/v1/jobs/from-artifact (board_id, project_id, artifact_id)
    S->>FS: Verify ownership & reservation, stage copy to bitstreams/{jid}.bit
    S->>G: WSS job_dispatch (job_id, download_path, sha256, board_id)
    S-->>U: 202 Job queued
    G->>S: HTTPS GET /api/v1/gateway/jobs/{jid}/bitstream (symlink-safe, no-store)
    S-->>G: .bit stream
    G->>P: Enqueue in per-board FIFO -> acquire flock -> validate SHA-256 & JTAG ID
    P->>B: Execute openFPGALoader (fixed argv, shell=False, timeout 120 s)
    B-->>P: Exit code + stdout/stderr
    P-->>G: Result + logs (stored in gateway.db)
    G->>S: WSS job_update / job_result (allowlisted status, immutable terminal state)
    U->>S: Poll GET /api/v1/jobs/{jid} & /logs
    U->>S: POST /api/v1/jobs/{jid}/hardware-confirm
    U->>S: POST /api/v1/boards/{id}/release
```

---

## 3. Storage & Database Architecture

```mermaid
flowchart LR
    subgraph CDB["data/server/central.db (0600, SQLite WAL)"]
        T1["Identity & Auth\nusers, sessions, hosts, audit_log"]
        T2["Hardware & Reservations\ngateways, boards, reservations"]
        T3["Projects & Jobs\nprojects, project_artifacts,\nremote_jobs, job_events"]
        T4["Config & Legacy\nplatform_settings,\nssh_sessions (dormant read-only)"]
    end

    subgraph SFS["data/server/ Artifact & TLS Dirs"]
        PA["project_artifacts/ (0700)\nPermanent user .bit library\n(max 100 files / 512 MiB per project)"]
        BS["bitstreams/ (0700)\nEphemeral job copies\n(168 h TTL / 2 GiB quota / 1 h orphan)"]
        TL["tls/\nlan_dev.crt & lan_dev.key (0600)"]
    end

    subgraph GFS["data/ Gateway Local State"]
        GD["gateway.db (0600)\njobs, job_logs, board_states"]
        GK["gateway.token (0600)\nPre-shared gateway bearer token"]
        GL["jobs/, locks/, logs/\nTemp .bit downloads, flock files, programming.log"]
    end

    T3 ---|"artifact_id -> file"| PA
    T3 ---|"job_id -> staged file"| BS
    T2 ---|"gateway token hash"| GK
    GD ---|"job execution & logs"| GL
```

---

## 4. Component-by-Component Responsibility Reference

### A. Web Frontend (`web/`)
| Component | Work Performed |
|---|---|
| `web/index.html` | Single-page shell containing `#user-portal` (`u-view-*`), `#admin-portal` (`a-view-*`), Arctic White structure, and versioned asset links (`?v=20261223.2`). |
| `web/static/css/styles.css` | Arctic White theme (`#F4F7FA` / `#FFFFFF` / `#172B4D` / `#1769AA`), responsive layouts (1366x768, 1920x1080, tablet), accessible badges/tables/dialogs. |
| `web/static/js/api.js` | Centralized REST wrapper, Bearer auth header injection (`sessionStorage`), browser-side SHA-256 hashing, JSON/binary upload helpers, strict error parsing. |
| `web/static/js/app.js` | User Portal logic: Dashboard, Explore Boards (live availability only, no USB-JTAG badge), My Projects (multi-file permanent `.bit` library), 5-step Upload & Program, My Jobs + persistent `#last-submission-card`, My Account. |
| `web/static/js/admin.js` | Admin Portal logic: platform KPIs & charts, User Management (approve/reject/suspend/reactivate/role), Reservations, Hardware & Gateways diagnostics + maintenance toggle, Jobs, Projects, Analytics, Audit Log, Settings, CSV exports. |

### B. Host CLI (`host/`)
| Component | Work Performed |
|---|---|
| `host/client.py` | Local engineer CLI/SDK (`NexusHostClient`) for host registration, auth, board checks, and `.bit` uploads over HTTPS; refuses non-loopback plain HTTP. |

### C. Central Server (`server/`)
| Component | Work Performed |
|---|---|
| `server/main.py` | CLI launcher: validates/initializes TLS `SSLContext` **before** socket bind, registers `SIGHUP` atomic TLS cert reload, runs `--provision-gateway` / `--revoke-gateway` / `--create-admin` / `--set-user-role`, configures retention flags, and optionally spawns/stops `--with-local-gateway`. |
| `server/app.py` | `NexusServer` + `NexusRequestHandler`: serves static UI with CSP/`nosniff`/`Cache-Control`/HSTS, masks `Server:` header, enforces `timeout=30`, rate limits logins and per-user uploads (`30/min`), validates `Content-Type: application/json`, `?limit=`, `X-Filename`, and symlink-safe bitstream downloads; hosts authenticated `/ws/gateway` WebSocket hub with bounded outboxes and strict message allowlists. |
| `server/db.py` | `CentralStore` over parameterized SQLite WAL (`0600`): `scrypt` login with dummy timing equalization, SHA-256 session tokens, strict RBAC & IDOR checks, cross-gateway board hijack blocking, live-only board availability (offline/stale gateway = unavailable), reservation exclusivity, project artifact quotas (`100` files / `512 MiB`), job lifecycle & immutable terminal states, retention purge, CSV formula neutralization, and append-only audit log. |

### D. Gateway Agent (`gateway/`)
| Component | Work Performed |
|---|---|
| `gateway/config.py` | `GatewayConfig` dataclass defining paths (`data/`, `jobs/`, `locks/`, `logs/`, `gateway.db`), allowed bitstream dirs, `64 MiB` max size, `120 s` timeout, `gateway_id`, and optional `boards.json` path. |
| `gateway/agent.py` | CLI entrypoint (`scan`, `list-usb`, `boards`, `validate`, `program`, `jobs`, `board-status`, `run-agent`), token resolution (`--token-file` / env), `SIGTERM` graceful stop loop. |
| `gateway/services/remote_client.py` | Outbound-only WSS/HTTPS client: sends heartbeats + hardware scans, enforces `SAFE_DOWNLOAD_PATH_RE` when fetching bitstreams, bounds `_outbox` (`512`) and `_intake_queues` (`64`), prevents concurrent scan-thread flooding via `_scan_lock`, dispatches jobs to `GatewayJobManager`, streams logs & terminal results back. |
| `gateway/services/board_manager.py` | Tracks per-board operational state, busy/idle transitions, and availability checks on the gateway side. |
| `gateway/services/job_manager.py` | Persistent per-board FIFO job queue backed by `gateway.db` (`0600`), duplicate/invalid ID guards, cancellation, log capture, and serialized background execution. |
| `gateway/services/programmer.py` | Safe programming executor: validates `.bit`, acquires in-process lock + cross-process `flock`, builds fixed `openFPGALoader` argv (`shell=False`), runs with `start_new_session=True` and process-group timeout termination, captures exit code/stdout/stderr/duration. |
| `gateway/hardware/detector.py` | Runs `lsusb`, `udevadm`, and JTAG chain detection; validates `busdev_num` and `ftdi_serial` selectors against injection/traversal. |
| `gateway/hardware/inventory.py` | Loads optional `boards.json` mapping physical USB paths (`validate_usb_path`) to board instance IDs; fails closed when shared FTDI serials are ambiguous. |

### E. Shared Core (`common/`) & Deployment (`deploy/`)
| Component | Work Performed |
|---|---|
| `common/security.py` | `scrypt` hashing/verification with bounded `n`/`r`/`p` + `dummy_verify_password`, 256-bit token helpers, atomic `0600` secret/key file writes, cert expiry check, secret redaction, loopback helper. |
| `common/bitstream.py` | Xilinx 7-series `.bit` header parsing, sync-word verification, SHA-256 helpers, safe path checks, and `64 MiB` size limit. |
| `common/boards.py` | Allowlisted board profiles (`pynq_z2` → `xc7z020clg400-1`, `openFPGALoader` board target, expected JTAG model). |
| `common/ws.py` | Pure-stdlib RFC 6455 WebSocket framing over TCP/TLS with IPv6-safe `Host` header formatting. |
| `deploy/` | Uninstalled production templates: `systemd/fpga-nexus-{server,gateway}.service` (`/opt/fpga-nexus`, non-root `fpga-nexus`, `LoadCredential=`, `UMask=0027`, `ProtectSystem=strict`, `SupplementaryGroups=plugdev`), `env/gateway.env.example`, and `boards.json.example`. |
