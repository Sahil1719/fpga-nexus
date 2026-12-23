# FPGA Nexus — Architecture Decision Record (ADR)

## ADR-001: Host-Side Bitstream Generation
- **Status:** Accepted (handover invariant)
- **Decision:** Verilog simulation, Yosys synthesis, `nextpnr-himbaechel` place-and-route, and `fpga-as` bitstream assembly always run on the user's host PC — never on the central server or gateway PC.
- **Reason:** Implementation runs can take minutes to hours and consume substantial CPU/RAM. Keeping the gateway lightweight ensures responsive remote hardware access.

## ADR-002: Allowlisted Board Profiles & Strict Target Validation
- **Status:** Accepted (Milestone 3)
- **Decision:** `common/boards.py` maintains an immutable allowlist (`SUPPORTED_BOARDS`). Only hardware-verified boards (`pynq_z2`) are enabled. Every `.bit` header field `b` must match the board's exact `fpga_part` (`xc7z020clg400-1`), and the live JTAG scan must match `jtag_model` (`xc7z020`).

## ADR-003: Pure-Python Xilinx `.bit` Header Verification
- **Status:** Accepted (Milestone 3)
- **Decision:** Validate Xilinx `.bit` magic bytes, tagged fields `a..e`, declared payload length vs. file size, and sync word (`0xAA995566`) directly in `common/bitstream.py` using only leading 4 KiB + `stat` size.

## ADR-004: Dual Per-Board Locking (`threading.Lock` + `fcntl.flock`)
- **Status:** Accepted (Milestone 3)
- **Decision:** Acquire both an in-process `threading.Lock` and a non-blocking POSIX `fcntl.flock(LOCK_EX | LOCK_NB)` lock file per board before probing JTAG or invoking `openFPGALoader`.

## ADR-005: Separate `programmed` Status from Hardware Functional Testing
- **Status:** Accepted (Milestone 3)
- **Decision:** `openFPGALoader` exit code 0 sets job status to `programmed` and `hardware_test_status` to `requires_user_confirmation` — never `hardware_test_passed`.

## ADR-006: Zero-Install PDF Report Engine & Stdlib Test Runner
- **Status:** Accepted (Milestone 3)
- **Decision:** Use Python stdlib `unittest` and pre-installed `pycairo` + `PangoCairo` + `pygments` (`docs/tools/pdf_builder.py`) rather than downloading `pytest`/`reportlab` or altering system Python.

## ADR-007: SQLite WAL Mode for Gateway & Central Server Persistence
- **Status:** Accepted (Milestones 4, 5, 6–8)
- **Decision:** Use stdlib `sqlite3` in WAL mode with foreign keys enabled for `data/gateway.db` and `central.db`, avoiding external database daemons while preserving ACID safety and indexed queries.

## ADR-008: Six-Axis Board State Model
- **Status:** Accepted (Milestone 5)
- **Decision:** Keep `hardware_detected`, `operational_status`, `reservation_state`, `programming_state`, `error_state`, and derived `availability` (`busy > unavailable > reserved > available`) strictly separate.

## ADR-009: Outbound Authenticated RFC 6455 WSS + HTTPS Binary Transfer
- **Status:** Accepted (Milestone 6)
- **Decision:** Gateway initiates outbound `wss://` (TLS 1.2+, pure-stdlib `common/ws.py`) for JSON control/heartbeat/dispatch and uses authenticated `https://` for raw binary `.bit` transfer (0% base64 bloat, streaming size cap, SHA-256 verify). No inbound gateway ports required; no shell execution message types.

## ADR-010: Single-Thread `ssl.SSLSocket` Ownership via Outbox Queues
- **Status:** Accepted (Milestone 9 fix)
- **Decision:** Both `GatewayRemoteClient` and `NexusServer` route all outbound WebSocket frames through thread-safe `queue.Queue` outboxes drained by the single socket-owning loop (`recv_json(timeout=0.1)`).
- **Reason:** Eliminates OpenSSL concurrent `SSL_read`/`SSL_write` and `settimeout` races caught during the first live physical PYNQ-Z2 TLS E2E test.

## ADR-011: `scrypt` Password Hashing, Hashed Tokens & Partial Unique Reservation Index
- **Status:** Accepted (Milestone 8)
- **Decision:** Hash passwords with salted `hashlib.scrypt` (`N=16384, r=8, p=1`), store only SHA-256 digests of user session and gateway bearer tokens, and enforce single-owner reservations via SQLite partial unique index `ON reservations(board_id) WHERE status = 'active'`.

## ADR-012: `.uploading.bit` Staging Extension on Central Server
- **Status:** Accepted (Milestone 7 fix)
- **Decision:** Stage incoming uploads as `.{job_id}.uploading.bit` so `validate_bitstream_file()` enforces the strict `.bit` extension allowlist prior to atomic `replace()` into `{job_id}.bit`.

## ADR-013: Zero-Install Vanilla ES2022 Web Frontend Served Same-Origin
- **Status:** Accepted (Milestone 11)
- **Decision:** Build the FPGA Nexus user-facing website in `web/` using vanilla ES2022 JavaScript, semantic HTML5, and modern CSS3 with zero Node.js/npm build chain and zero external CDN dependencies, served statically by `NexusServer` with strict CSP (`default-src 'self'`), `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.
- **Reason:** Node.js/npm are not installed on the target Ubuntu 24.04 machine, and keeping zero-install consistency with ADR-006 ensures immediate offline/lab operation while keeping `web/` cleanly decoupled behind `/api/v1/*` and `/ws/terminal`.

## ADR-014: Direct Board PS SSH with Single-Use First-Frame Ticketed WSS Terminal
- **Status:** **SUPERSEDED by ADR-016** (2026-12-22 — preserved historically; code still present pending approved retirement)
- **Decision:** Never expose the gateway PC's own shell. Support direct SSH only to Linux-capable FPGA board Processing Systems (`has_linux_ps=True` and `ssh_supported=True`), coordinated through reservation-bound session records in `CentralStore` and browser WebSocket terminals (`/ws/terminal`) authenticated via a single-use 30-second SHA-256-hashed ticket passed in the first JSON frame (never in URL query parameters).
- **Reason:** Prevents credential leakage into logs, eliminates unrestricted gateway shell risk, guarantees cross-user isolation, and binds terminal lifetimes strictly to board reservations.

## ADR-015: Mock-First Hardware Gate for PYNQ Linux SSH
- **Status:** **SUPERSEDED by ADR-016** (2026-12-22 — preserved historically; code still present pending approved retirement)
- **Decision:** Provide `MockBoardSSHSession` (pure-Python safe simulator, visibly labeled, zero OS execution) for development and automated testing while no PYNQ Linux microSD card or dedicated Ethernet NIC is available. Keep `OpenSSHBoardSession` gated to fail closed (`ssh_hardware_unavailable`) until physically tested in Milestone 15.

## ADR-016: Direct USB-JTAG Architecture (Deprecating PYNQ Linux, microSD, Board Ethernet & Direct SSH)
- **Status:** Accepted (2026-12-22)
- **Decision:** Standardize FPGA Nexus on **Host PC (`.bit` build) → Website (`web/`) → Central Server (`server/`) → Ubuntu Gateway PC (`gateway/`) → USB-JTAG (`openFPGALoader -b pynq_z2`) → PYNQ-Z2 (`XC7Z020`)**. PYNQ Linux, microSD boot, dedicated board Ethernet (`192.168.100.0/24`), direct SSH, `ssh_coordinator.py`, `terminal.js`, `/api/v1/sessions*`, and `/ws/terminal` are **DEPRECATED**. Existing files and M10/M14/M15a reports are preserved untouched until replacement verification and explicit user approval for retirement.
- **Hardware Verification Note:** PYNQ-Z2 micro-USB connector J14 is silkscreened `PROG/UART` and hosts an FTDI FT2232H (`0403:6010`). Channel A (`If 0`) drives **USB-JTAG** (`0x4ba00477`, `0x3727093`, actual bitstream programming path); Channel B (`If 1`, `/dev/ttyUSB1`) is PS UART0 serial only and **never** configures FPGA SRAM.

## ADR-017: Non-Root USB-JTAG Access & USB Physical Path Pinning for Multi-Board Readiness
- **Status:** Accepted (2026-12-22)
- **Decision:** Run the gateway programming service as a non-root user in group `plugdev` relying on `/lib/udev/rules.d/99-openfpgaloader.rules` (`MODE="664", GROUP="plugdev", TAG+="uaccess"`), verified live on 2026-12-22 (`openFPGALoader --detect` and `Load SRAM 100.00%`, `5.57 s`, `rc=0` without `sudo`). For future multi-board deployments, pin boards by physical USB port path (`ID_PATH` / `--busdev-num`) or reprogrammed EEPROM serials rather than relying on `ID_SERIAL_SHORT`.
- **Reason:** Live `udevadm info` inspection proved the PYNQ-Z2 ships with the generic TUL factory serial `1234-tul` (`Xilinx_TUL_1234-tul`), which collides if two identical PYNQ-Z2 boards are plugged into one gateway.

## ADR-018: Gateway Service Reliability Hardening, New REST Controls & Atomic SSH Retirement
- **Status:** Accepted & Implemented (2026-12-22 — Steps B, C, and D complete; **69/69 tests PASS** + live post-Step-D TLS+WSS+PYNQ-Z2 E2E PASS)
- **Decision:** (1) In `gateway/services/remote_client.py`, serialize `job_assign` through a per-board FIFO intake queue + single per-board executor worker so concurrent requests queue cleanly without `board_busy`; initialize `result` safely before `try/finally`; mark `fault=False` on user validation errors/`board_busy`; relay `on_status_update` transitions over WSS; support `job_cancel` and `board_scan`; and remove staged `data/jobs/{job_id}.bit` artifacts after completion. (2) In `gateway/services/programmer.py` and `detector.py`, use `start_new_session=True` + process-group `SIGTERM`/`SIGKILL` on timeout and strict regex-validated `--busdev-num` / `--ftdi-serial` / `usb_path` selectors. (3) Add `job_events` table plus additive `usb_identity_json` column in `server/db.py` and `POST`-only/read REST endpoints `POST /api/v1/jobs/{id}/cancel`, `GET /api/v1/jobs/{id}/logs`, `POST /api/v1/jobs/{id}/hardware-confirm`, `POST /api/v1/boards/{id}/scan`, and `GET /api/v1/gateways` (without token hashes). (4) Atomically retired obsolete SSH files, routes, hooks, CSS, UI, polling, and standalone tests (`pre-step-d-baseline` → `post-step-d`) while keeping auth `sessions` intact, `ssh_sessions` dormant, historical PDFs preserved, and OS networking untouched.

## ADR-019: Production Hardening Code Controls — Token Files, Retention, CA TLS Policy & `usb_path` Inventory
- **Status:** Accepted & Implemented — Stages E1 & E2 (2026-12-22, **84/84 tests PASS**; Stage E3 OS/CA deployment pending approval)
- **Decision:** (1) **Runtime & `systemd`:** Support `--data-dir` / `FPGA_NEXUS_DATA_DIR`, deterministic `SIGTERM`/`SIGINT` shutdown, and unit templates targeting `/opt/fpga-nexus` (`User=fpga-nexus`, `SupplementaryGroups=plugdev`, `LoadCredential=gateway_token`, `ProtectSystem=strict`). (2) **Zero-print secrets:** `server.main --provision-gateway` requires `--token-out` (`O_EXCL`, `0600`) and never prints raw tokens; `gateway.agent` resolves `--token-file` (`0600`/`0400`/`0640`, no symlinks) → `$CREDENTIALS_DIRECTORY/gateway_token` → `FPGA_NEXUS_GATEWAY_TOKEN` → deprecated `--token` (forbidden under `--strict-security`) → TTY `getpass`, redacting secrets in diagnostics. (3) **Server artifact retention:** Configurable TTL (`168 h`), LRU terminal quota (`2 GiB`), `1 h` orphan `.uploading.bit` cleanup, strict containment/no-symlink checks, additive `bitstream_purged_at` column, DB history preserved, `410 Gone` on purged download. (4) **TLS policy:** Institutional/IT CA primary (offline private Root CA fallback); refuse non-loopback plain `http://` & `ws://` without explicit dev flags; check key perms (`0600`/`0640`) without reading key bytes; emit `<30 d` cert expiry warnings and HSTS header on TLS. (5) **Multi-board identity:** Keep default `pynq_z2`; add optional `boards.json` mapping (`pynq_z2_slot1`, etc.) to stable sysfs `usb_path` (since `1234-tul` is shared and `busdev_num` shifted `001:035 → 001:036 → 001:037`) and **fail closed** with `ambiguous_usb_device` whenever >1 identical board appears unpinned.

## ADR-020: Pre-Bind `SSLContext`, Atomic `SIGHUP` Reload & Client TLS Parity (Stage E3-B)
- **Status:** Accepted & Implemented (2026-12-22, **94/94 tests PASS**; production cert deployment pending IIT IT FQDN/SAN/CA)
- **Decision:** Build and validate `SSLContext` **before** binding the server TCP socket; perform per-connection TLS wrapping inside `process_request_thread()` with an atomically swapped `self._ssl_ctx` triggered by `SIGHUP` (keeping previous valid context on error and never interrupting existing `wss://` sockets); enforce non-loopback plain `http://` refusal in `host/client.py`; and bracket bare IPv6 literals in `common/ws.py` `Host:` headers. Initial direct TLS port is `8443` with Institutional CA primary / Offline Private Root CA fallback; FQDN and SAN IP remain pending IIT IT confirmation.
