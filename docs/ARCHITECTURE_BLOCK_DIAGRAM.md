# FPGA Nexus — Current System Architecture & Block Diagram

**Canonical Snapshot:** Commit `468f8afa3a0ea02e928ee8c27f784dfa93c264ff` (M16–M24 P2.1: Multi-Board Fleet, Persistent FTDI Serial Identity, iCE40 CRC-16, Universal Cleanup Foundation & Hardened Gateway Job Orchestration)

> This is the **single current Markdown block diagram** for FPGA Nexus. The superseded PYNQ-only duplicate HTML (`docs/architecture-block-diagram.html`) has been removed; historical assets in `docs/architecture-audio/` and `FPGA_NEXUS_MAIN_ARCHITECTURE/` are **preserved intact**. For the interactive HTML version, open [architecture-block-diagram-multiboard.html](architecture-block-diagram-multiboard.html). For the full documentation index, see [README.md](README.md).
>
> **Legacy note:** Direct PYNQ Linux / microSD / board Ethernet / SSH (`ssh_coordinator.py`, `terminal.js`, `/api/v1/sessions`, `/ws/terminal`) is retired. Only the dormant `ssh_sessions` SQLite table remains read-only for historical records.

---

## 1. Master System Block Diagram (Current — M24 P2.1)

```mermaid
flowchart TB
    subgraph CLIENTS["1. Users, Launcher & External Clients"]
        USER["Browser User (Standard)\nReserves live boards, manages projects &\n.bit/.bin artifacts, programs & verifies HW"]
        ADMIN["Browser Admin (admin role)\nUsers, roles, reservations, physical slot CRUD,\nunassigned USB devices, maintenance & audit logs"]
        HOSTCLI["Host CLI Client (host/client.py)\nUploads local .bit/.bin via HTTPS + Bearer\n(refuses non-loopback plain HTTP)"]
        LN["Launcher (scripts/fpga-nexus)\nStarts/stops server + local gateway via\n/usr/bin/python3 (clean PATH, SAN auto-detect)"]
    end

    subgraph FRONTEND["2. Web Frontend (web/) — Arctic White SPA (?v=20261230.3, Zero innerHTML)"]
        INDEX["web/index.html & styles.css\nUser (6 views) + Admin (9 views) portals,\nCSP script-src 'self', .bit/.bin pickers"]
        APIJS["web/static/js/api.js\nFetch wrapper, Bearer (sessionStorage),\nbrowser-side SHA-256 & error normalization"]
        APPJS["web/static/js/app.js — User Portal\nDashboard, Explore Boards, My Projects,\nUpload & Program (2 s live logs), My Jobs, Account"]
        ADMINJS["web/static/js/admin.js — Admin Portal\nSlot registry CRUD, unassigned USB assignment,\nJTAG/REPL/SPI diagnostics, audit & CSV exports"]
    end

    subgraph SERVER["3. Central Server (server/) — HTTPS TLS 1.2+ (:8443)"]
        SMAIN["server/main.py\nPre-bind SSLContext, SIGHUP TLS reload,\n--provision-gateway, --with-local-gateway"]
        SAPP["server/app.py (NexusServer + NexusRequestHandler)\nREST API, CSP/nosniff/HSTS, rate limiters,\natomic dispatch CAS (_gw_lock -> store._lock)"]
        WSHUB["/ws/gateway Hub (inside server/app.py)\nRFC 6455 WSS auth, outbox (256), slot_registry_sync,\njob_assign / cleanup_assign, job_ack, job_result_ack,\ngateway_boot_id reconnect reconciliation"]
        SDB["server/db.py (CentralStore)\nSQLite WAL (0600), scrypt + RBAC/IDOR guards,\nphysical_slots registry, job state machines,\n15 s unacked expiry sweep, cleanup foundation\n(enforce_dirty_state=False default)"]
    end

    subgraph STORAGE["4. Server Storage & Security Artifacts (data/server/)"]
        CDB[("central.db (0600, SQLite WAL)\n13 active app tables (incl. physical_slots)\n+ dormant ssh_sessions + sqlite_sequence")]
        PART[("project_artifacts/ (0700)\nPermanent .bit/.bin library\n(100 files / 512 MiB per project)")]
        BSTG[("bitstreams/ (0700)\nEphemeral job staging copies\n(168 h TTL, 2 GiB cap, 1 h orphan)")]
        TLS["tls/*.crt & *.key (0600)\nLAN dev cert (exp 2027-01-21; CA planned)"]
    end

    subgraph SHARED["5. Shared Core Library (common/) — Pure Stdlib"]
        SEC["common/security.py\nBounded scrypt + dummy verify, SHA-256 tokens,\n0600 atomic I/O, cert expiry & redaction"]
        BIT["common/bitstream.py\nBITSTREAM_VALIDATORS: Xilinx .bit, ECP5 .bit,\nForgeFPGA 46,408 B .bin, iCE40 .bin +\ntoken-aware CRC-16-CCITT (M23)"]
        BRD["common/boards.py, mdp_configs.py & slot_configs.py\n5 board profiles (4 enabled + DE10 enabled=False)\n+ 3 MDP configs + 7 multi-family slot configs"]
        JOBS["common/jobs.py (M24 P2.1)\nProgram & cleanup state machines,\nidempotency keys, 15 s ACK / 30 s mock timeouts"]
        BASE["common/baselines.py (M24 P1)\n7 immutable baseline specs\n(ALL auto_cleanup_supported=False, pending)"]
        WS["common/ws.py\nRFC 6455 WebSocket client/framing"]
    end

    subgraph GATEWAY["6. Gateway Agent (gateway/) — Outbound-Only (Zero Inbound Ports)"]
        GAGENT["gateway/agent.py & config.py\nCLI + run-agent, SIGTERM shutdown,\ntoken-file/env, persistent gateway_boot_id"]
        RCLIENT["gateway/services/remote_client.py\nWSS/HTTPS client, outbox 512 / intake 64,\ndurable job_ack, conflict reject (accepted=False),\nfail_acknowledged_job(), cleanup_assign stub path"]
        BMGR["gateway/services/board_manager.py\nMulti-bus live state (JTAG, CDC, SPI)\n& board_states table"]
        JMGR["gateway/services/job_manager.py\nPer-board FIFO queue, durable SQLite ACK,\nimmutable identity conflict checks, conditional\ncleanup result writes, cancel & log streaming"]
        PROG["Programming Adapters (programmer.py)\n4 adapters: Xilinx, ECP5 (+ispClock),\nShrike (mpremote), Ice40IceprogAdapter (-S).\nflock + shell=False + process-group kill"]
        CLN["Cleanup Adapters (cleanup.py — STUB ONLY)\nSeparate from programmer.py; fail-closed USB\nselector & verified is True; 7/7 DISABLED"]
        DET["gateway/hardware/detector.py & inventory.py\nShared 0403:6010 vendor/model matching,\nserial-first + usb_path fallback (slots.json),\nJTAG IDCODE & /dev/ttyACM* REPL probe"]
        GDB[("gateway.db (0600) + slots.json (0600)\njobs, job_logs, board_states, locks/, logs/")]
    end

    subgraph HARDWARE["7. Physical FPGA Fleet (13 Physical Boards Across 5 Families)"]
        PYNQ["PYNQ-Z2 x1 (XC7Z020)\n0403:6010 Xilinx/TUL, 1234-tul\nvia usb_path (openFPGALoader -b pynq_z2)"]
        ECP5["Lattice ECP5-5G Versa x4\n0403:6010 FTDI, unique serials,\nispClock J50 (openFPGALoader -c ft2232)"]
        SHRIKE["Vicharak Shrike-lite v1.0 x1\nRP2040 + SLG47910V, 2e8a:0005\nUSB-CDC -> mpremote -> SPI0 (M17-F pending)"]
        MDP["iCE40UP5K-MDP Rev D x3 (0403:6010)\nmdp_spi_flash / MDP01SPI (disabled; M23 manual U37)\nmdp_u3_rgb_led / MDP02RGB (U3 CRAM)\nmdp_u1_display / MDP03DSP (U1 Display CRAM)"]
        DE10["Terasic DE10-Standard x4 (de10_standard_01..04)\nCyclone V — Software Ready, HW PENDING (enabled=False)"]
    end

    USER -->|"HTTPS"| INDEX
    ADMIN -->|"HTTPS"| INDEX
    HOSTCLI -->|"HTTPS + Bearer"| SAPP
    LN -.->|"starts"| SMAIN
    LN -.->|"starts"| GAGENT

    INDEX --> APIJS
    APPJS --> APIJS
    ADMINJS --> APIJS
    APIJS -->|"HTTPS REST"| SAPP

    SMAIN --> SAPP
    SAPP <--> WSHUB
    SAPP --> SDB
    WSHUB --> SDB
    SDB --> CDB
    SDB --> PART
    SDB --> BSTG
    SMAIN --> TLS

    RCLIENT -->|"Outbound WSS (/ws/gateway)"| WSHUB
    RCLIENT -->|"HTTPS GET bitstream (no-store)"| SAPP

    GAGENT --> RCLIENT
    GAGENT --> BMGR
    GAGENT --> JMGR
    GAGENT --> DET
    RCLIENT --> JMGR
    RCLIENT --> BMGR
    RCLIENT --> DET
    RCLIENT --> CLN
    JMGR --> PROG
    JMGR --> GDB
    BMGR --> GDB
    PROG --> DET
    DET -->|"lsusb / udev / JTAG / REPL"| HARDWARE
    PROG -->|"openFPGALoader (shell=False)"| PYNQ
    PROG -->|"openFPGALoader (shell=False)"| ECP5
    PROG -.->|"mpremote (shell=False)"| SHRIKE
    PROG -->|"iceprog -S CRAM (shell=False)"| MDP

    SAPP -.-> SHARED
    SDB -.-> JOBS
    SDB -.-> BASE
    RCLIENT -.-> JOBS
    RCLIENT -.-> WS
    JMGR -.-> JOBS
    CLN -.-> BASE
    PROG -.-> BIT
    PROG -.-> BRD
```

> **Physical Inventory vs. Database Records (do not conflate):** Confirmed physical inventory is **13 boards** (`PYNQ-Z2` ×1, `Lattice ECP5-5G Versa` ×4, `Vicharak Shrike-lite` ×1, `Lattice iCE40UP5K-MDP` ×3, `Terasic DE10-Standard` ×4 [not yet integrated]). Historical offline rows in `central.db` (`pynq_z2_slot2`, `pynq_z2_slot3`, and legacy pre-M19 `lattice_ice40up5k_mdp` / `_slot2` / `_slot3` records) are preserved for audit/FK history only and do **not** represent additional physical boards.

---

## 2. Current Programming Flow + M24 P2.1 Durable ACK & Reconciliation

```mermaid
sequenceDiagram
    participant U as User (Browser / app.js)
    participant S as Central Server (app.py + db.py)
    participant G as Gateway Agent (remote_client.py + job_manager.py)
    participant P as Programmer (4 Adapters, shell=False)
    participant B as Target Board (PYNQ / ECP5 / Shrike / MDP-02,03)

    U->>S: POST /api/v1/boards/{id}/reserve
    S-->>U: 201 Active reservation (unique per board)
    U->>S: POST /api/v1/projects/{pid}/artifacts (.bit/.bin + SHA-256)
    S-->>U: 201 Validated (incl. iCE40 CRC-16) & saved in project_artifacts/
    U->>S: POST /api/v1/jobs/from-artifact
    S->>S: Insert remote_jobs (status=queued, idempotency_key)
    Note over S: Under _gw_lock -> store._lock:<br/>CAS queued -> dispatched, re-verify active outbox
    S->>G: WSS job_assign (job_id, idempotency_key, sha256, download_path)
    S-->>U: 202 Job queued / dispatched

    alt Identity conflict on gateway
        G->>G: _ack_row_matches_request() mismatch
        G->>S: WSS job_ack (accepted=False, error=idempotency_conflict)
        Note over S: Audited as job_ack_rejected; never executes
    else Normal durable ACK (within 15 s)
        G->>G: Durable SQLite INSERT (status=acknowledged)
        G->>S: WSS job_ack (accepted=True, gateway_boot_id)
        S->>S: dispatched -> acknowledged
        Note over G: If intake/enqueue/download fails after ACK:<br/>fail_acknowledged_job() -> interrupted/failed + job_result
        G->>S: HTTPS GET /api/v1/gateway/jobs/{jid}/bitstream (no-store)
        G->>P: FIFO queue -> flock -> verify SHA-256 & serial/usb_path
        P->>B: Execute board adapter (openFPGALoader / mpremote / iceprog -S)
        B-->>P: Exit code + stdout/stderr
        P-->>G: Terminal result (saved in gateway.db, result_acked=0)
        G->>S: WSS job_result (idempotency_key, board_id, job_type)
        S->>S: Validate metadata + forward-only transition
        S-->>G: WSS job_result_ack (only if applied or exact terminal duplicate)
        G->>G: mark_result_acked()
    else ACK missing after 15 s
        S->>S: expire_unacked_dispatches() -> interrupted (dispatch_ack_timeout)
        Note over S: Late ACK stays rejected (no blind redispatch)
    end

    Note over S,G: On WSS reconnect (register): reconcile_gateway_jobs()<br/>validates gateway_id, job_id, idempotency_key, board_id, job_type,<br/>cleanup_cycle_id & gateway_boot_id across unacked_results, recovered_jobs, active_jobs.<br/>Mismatches record errors + audit without mutating rows or ACKing.
```

> **Cleanup & Phase Boundary (M24 P1 + P2.1 vs. P2.2 / P2.3):**
> - **Implemented & tested (`468f8af`):** `cleanup_assign` wire handling, `common/jobs.py` cleanup state machine, `record_cleanup_result()` immutability, strict literal `verified is True` check, and `CleanupDispatcher` stub in `gateway/services/cleanup.py` (completely separate from `programmer.py`). **No board family has automatic cleanup enabled** — all **7/7** baselines (`mdp_spi_flash_u37_erase_s0_s1`, `mdp_u3_rgb_led_idle`, `mdp_u1_display_idle`, `pynq_z2_idle`, `lattice_ecp5_versa_idle`, `vicharak_shrike_lite_manual`, `intel_de10_standard_manual`) have `auto_cleanup_supported=False` and `physical_validation_status=pending`.
> - **MDP-01 SPI Flash vs. Cleanup (do not conflate):** Manual `U37` (`M25P80`) SPI Flash programming/readback/cold-boot passed in M23 (`u3_led_blink.bin`), **but** the live gateway SPI Flash programming adapter is **not implemented** (`mdp-01` stays `enabled=False`, `programming_enabled=False`, discovery-only), and the separate MDP-01 cleanup baseline (`mdp_spi_flash_u37_erase_s0_s1`: erase sectors `0–1` = `131,072 B`, preserve sectors `2–15`) is **disabled and physically pending**.
> - **P2.2 (`7509ccd`) & P2.3a (`59ce6ca`) — Committed:** `mark_board_dirty()` on `create_remote_job()`, release/logout/logout-all/expiry cleanup orchestration, `owner_session_id`, startup reconciliation gate (`startup_reconciling`), Option B `recovery_blocked`, and F1–F10/S1–S6 hardening.
> - **P2.3b — Uncommitted (pending review):** gateway durable continuity mirror, passive-only recovery discovery, dirty-before-mutate callbacks, protocol-v2 5-check reconciliation, and non-MDP local selector fallback (see [M24_P23B_CONTINUITY_MIRROR.md](M24_P23B_CONTINUITY_MIRROR.md)).
> - **Still Deferred:** dual-control manual quarantine/cleanup verification (Workflow A/B), frontend UI status fields, live DB rollout, and enabling `enforce_dirty_state` (default stays **`False`**; `7/7` baselines stay disabled + `pending`).

---

## 3. Storage & Database Architecture

```mermaid
flowchart LR
    subgraph CDB["data/server/central.db (0600, SQLite WAL) — 14 Tables + sqlite_sequence"]
        T1["Identity & Audit\nusers, sessions, hosts, audit_log"]
        T2["Hardware, Slots & Reservations\ngateways, boards, physical_slots, reservations"]
        T3["Projects & Jobs\nprojects, project_artifacts,\nremote_jobs, job_events"]
        T4["Config & Legacy\nplatform_settings (enforce_dirty_state=False),\nssh_sessions (dormant read-only)"]
    end

    subgraph SFS["data/server/ Artifact & TLS Dirs"]
        PA["project_artifacts/ (0700)\nPermanent .bit/.bin library\n(max 100 files / 512 MiB per project)"]
        BS["bitstreams/ (0700)\nEphemeral job copies\n(168 h TTL / 2 GiB / 1 h orphan)"]
        TL["tls/\nlan_dev.crt & lan_dev.key (0600)"]
    end

    subgraph GFS["data/ Gateway Local State"]
        GD["gateway.db (0600)\njobs (incl. idempotency_key, result_acked),\njob_logs, board_states"]
        SL["slots.json (0600)\nSynced physical slot registry\n(serial-first + usb_path fallback)"]
        GK["gateway.token (0600)\nPre-shared gateway bearer token"]
        GL["jobs/, locks/, logs/\nTemp .bit/.bin, flock files, launcher/prog logs"]
    end

    T2 ---|"slot_registry_sync"| SL
    T3 ---|"artifact_id -> file"| PA
    T3 ---|"job_id -> staged file"| BS
    T2 ---|"gateway token hash"| GK
    GD ---|"job execution & logs"| GL
```

---

## 4. Key Component Responsibilities

| Layer | Files | Responsibility |
| :--- | :--- | :--- |
| **Clients & UI** | `host/client.py`, `scripts/fpga-nexus`, `web/index.html`, `web/static/js/{api,app,admin}.js`, `web/static/css/styles.css` | Host CLI, one-click launcher (`/usr/bin/python3`), Arctic White User (6 views) & Admin (9 views) portals with `?v=20261230.3`, Admin slot CRUD/unassigned USB assignment, live upload logs. |
| **Central Server** | `server/main.py`, `server/app.py`, `server/db.py` | Pre-bind TLS + `SIGHUP` reload, REST/WSS hub, multi-family `physical_slots` registry (all 5 families; `mdp_configs` preserved + `slot_configs` added), atomic `queued -> dispatched` CAS (`_gw_lock -> store._lock`), `15 s` unacked expiry sweep, `job_ack`/`job_result_ack` metadata validation, `reconcile_gateway_jobs()` with `rejected_job_ids`. |
| **Shared Core** | `common/{security,bitstream,boards,mdp_configs,jobs,baselines,ws}.py` | `scrypt`/token/TLS helpers, 4 bitstream validators (incl. M23 token-aware iCE40 CRC-16-CCITT), 5 board profiles, 3 MDP Rev D config profiles, job state machines (`15 s`/`30 s` timeouts), 7 disabled cleanup baselines, RFC 6455 WS framing. |
| **Gateway Agent** | `gateway/{agent,config}.py`, `gateway/services/{remote_client,board_manager,job_manager}.py`, `gateway/hardware/{detector,inventory}.py` | Outbound-only WSS client, persistent `gateway_boot_id`, durable SQLite ACK + identity conflict rejection, `fail_acknowledged_job()`, serial-first + `usb_path` matching, `gateway.db` (`jobs`, `job_logs`, `board_states`). |
| **Programming Adapters** | `gateway/services/programmer.py` | 4 **programming** adapters (`XilinxOpenFPGALoaderAdapter`, `LatticeECP5OpenFPGALoaderAdapter`, `ShrikeMpremoteAdapter`, `Ice40IceprogAdapter` `-S` CRAM only; no live SPI Flash adapter). `flock`, `shell=False`, PG kill. |
| **Cleanup Adapters (Stub)** | `gateway/services/cleanup.py` | Separate **cleanup** dispatcher stub with fail-closed USB selector matching and strict `verified is True`; **7/7 adapters disabled/pending** (returns `not_supported`). |
| **Deploy Templates** | `deploy/systemd/*.service`, `deploy/env/gateway.env.example`, `deploy/boards.json.example` | Uninstalled non-root `systemd` hardening templates targeting `/opt/fpga-nexus`. |
