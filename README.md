# FPGA Nexus

FPGA Nexus is a remote FPGA laboratory management and programming platform. Users build bitstreams locally on their own computer, upload them through a web portal, reserve an available physical board, and program it directly over USB-JTAG through a Linux gateway agent.

The project eliminates the need to install FPGA toolchains on the lab gateway machine or run Linux, microSD cards, and SSH servers on the target FPGA board.

## Purpose and Problem Statement

Academic and research labs often have a small number of FPGA boards wired to a shared PC. Sharing them manually creates three recurring problems:

- Users overwrite each other's designs or contend for the same USB programmer.
- Boards without a full Linux environment (or labs that prefer bare-metal JTAG workflows) cannot rely on per-board SSH access.
- Running vendor synthesis tools on a shared gateway PC mixes untrusted user builds with hardware control.

FPGA Nexus separates these responsibilities: synthesis stays on the user's host machine, user and reservation management live in a central HTTPS server, and a lightweight outbound-only gateway agent handles USB-JTAG detection and programming on the lab machine.

## Architecture Overview

```mermaid
flowchart LR
    subgraph Host["Host Machine (User PC)"]
        TC["Local FPGA Toolchain\n(Synthesis, P&R, .bit generation)"]
        BR["Web Browser\n(User / Admin Portal)"]
        CLI["host/client.py\n(Optional Python CLI)"]
    end

    subgraph Server["Central Server (server/)"]
        API["HTTPS REST API + Static UI\n(server/app.py, server/main.py)"]
        WSH["Authenticated WSS Hub\n(/ws/gateway)"]
        DB["SQLite WAL Store\n(server/db.py)"]
        PA["Project Bitstream Library\n(data/server/project_artifacts/)"]
        BS["Ephemeral Job Staging\n(data/server/bitstreams/)"]
    end

    subgraph Gateway["Gateway Machine (Ubuntu Linux)"]
        RC["Remote Sync Client\n(remote_client.py)"]
        JM["Per-Board FIFO Queue\n(job_manager.py)"]
        PR["Programmer Service\n(openFPGALoader, shell=False)"]
        DT["USB / JTAG Detector\n(detector.py, inventory.py)"]
    end

    subgraph Board["FPGA Board"]
        USB["USB-JTAG (FT2232H)"]
        FPGA["PYNQ-Z2 (XC7Z020)\nJP4 = JTAG"]
    end

    TC --> BR
    TC --> CLI
    BR -->|"HTTPS"| API
    CLI -->|"HTTPS + Bearer"| API
    API <--> WSH
    API --> DB
    WSH --> DB
    DB --> PA
    DB --> BS
    RC -->|"Outbound WSS (/ws/gateway)"| WSH
    RC -->|"HTTPS GET bitstream"| API
    RC --> JM
    RC --> DT
    JM --> PR
    PR --> DT
    PR -->|"USB-JTAG"| USB
    DT -->|"lsusb / udevadm / JTAG"| USB
    USB --> FPGA
```

Key architectural boundaries:

- **Host machine:** Performs RTL synthesis, place-and-route, and `.bit` generation.
- **Website and central server:** Serves the User and Admin portals (`web/`), enforces authentication and role-based access control, tracks live board availability, manages reservations, stores project bitstreams, and dispatches jobs.
- **Gateway machine:** Opens no inbound network ports. Connects outbound to the central server over `wss://` and fetches staged bitstreams over `https://`. Serializes programming per board and invokes `openFPGALoader` without a shell.
- **FPGA development board:** Connects physically to the gateway PC via USB-JTAG. No microSD card, PYNQ Linux image, dedicated board Ethernet, or SSH-to-board session is used.

For the full multi-layer block diagram, database table layout, and component-by-component breakdown, see [docs/ARCHITECTURE_BLOCK_DIAGRAM.md](docs/ARCHITECTURE_BLOCK_DIAGRAM.md) or open [docs/architecture-block-diagram.html](docs/architecture-block-diagram.html) locally in a browser.

## End-to-End Workflow

1. **Build locally:** Generate a Xilinx 7-series `.bit` file on your own computer.
2. **Sign in and inspect availability:** Authenticate in the web portal. A board appears as available only when its gateway is online, the physical USB-JTAG interface and expected FPGA JTAG ID are detected, and the board is neither reserved, busy, nor in maintenance.
3. **Reserve a board:** Acquire an exclusive time-limited reservation for an available board.
4. **Store bitstreams in a project:** Upload one or more `.bit` files into **My Projects**. Each file receives a unique internal `artifact_id`, preventing name collisions and avoiding re-uploads across runs. Files are stored in server-side `project_artifacts/` (capped at 100 files and 512 MiB per project).
5. **Submit a programming job:** In **Upload & Program**, choose the reserved board, project, and stored bitstream. The server verifies ownership and reservation state, copies the file to ephemeral job staging (`data/server/bitstreams/`), and dispatches the job to the owning gateway over WebSocket.
6. **Gateway validation and programming:** The gateway validates the download path, fetches the `.bit`, enqueues it in a per-board FIFO queue backed by `gateway.db`, acquires an in-process lock and cross-process `flock`, checks the SHA-256 digest and FPGA header/JTAG ID, and runs `openFPGALoader` with `shell=False` and a 120-second timeout.
7. **Inspect logs, verify hardware, and release:** Job state and logs stream back to the portal. Confirm physical hardware behavior (for example, LED blink) and release the reservation.

## Supported Hardware

Only hardware-verified boards are enabled in the allowlist in [common/boards.py](common/boards.py):

| Board ID | Model | FPGA Part | USB-JTAG Interface | Programmer Mode | Status |
|---|---|---|---|---|---|
| `pynq_z2` | Digilent / TUL PYNQ-Z2 | `xc7z020clg400-1` (`xc7z020`) | FTDI FT2232H Channel A (`0403:6010`, port J14) | `openFPGALoader -b pynq_z2` (volatile SRAM) | Verified on hardware (JP4=JTAG; LED0 ~1 Hz blink confirmed) |

Hardware detection checks for ARM Cortex-A9 DAP (`0x4ba00477`) and XC7Z020 PL TAP (`0x3727093`). Other boards (such as Artix-7 boards) are not enabled until their constraints, JTAG IDs, and programming commands are tested on physical hardware.

For labs with multiple identical boards sharing a factory FTDI serial number, `gateway/hardware/inventory.py` supports an optional `boards.json` file mapping board instance IDs to stable sysfs `usb_path` values (see [deploy/boards.json.example](deploy/boards.json.example)). Unpinned ambiguous devices fail closed.

## Technology Stack

- **Backend and gateway:** Python 3.12 standard library (`http.server`, `ssl`, `sqlite3`, `subprocess`, `fcntl`, `hashlib`, `hmac`). Only [common/security.py](common/security.py) imports `cryptography` (optional distro package used for `--dev-self-signed` certificate generation and certificate expiry checks).
- **Storage:** SQLite in WAL mode (`central.db` on the server, `gateway.db` on the gateway) plus filesystem artifact directories (`0700`).
- **Web frontend:** Vanilla HTML5, CSS3, and ES2022 JavaScript (`web/`), served same-origin with no Node.js/npm build step and no external CDNs.
- **Hardware tooling:** `openFPGALoader` (`0.12.0-1` tested), `lsusb`, and `udevadm` on Ubuntu 24.04.5 LTS.
- **Reference HDL projects:** Verilog sources, constraints, and fixture `.bit` files in `projects/pynq_blink/` and `projects/pynq_smoke/`.
- **Tests:** Python standard `unittest` (`tests/`).

## Repository Structure

```text
.
├── common/                        # Shared security, bitstream, board allowlist, and RFC 6455 WS client
├── deploy/                        # Uninstalled systemd templates, gateway.env.example, boards.json.example
├── docs/                          # Active specs, status, security reports, interactive diagram, PDFs
│   ├── README.md                  # Documentation index (active vs historical/deprecated)
│   ├── architecture-audio/        # Offline MP3 narration clips for architecture-block-diagram.html
│   ├── milestone-reports/         # Historical milestone PDFs (M3-M15) and legacy master report
│   ├── tools/                     # PDF report generator scripts
│   └── ui-screenshots/            # Captured browser verification screenshots
├── FPGA_NEXUS_NEW_ARCHITECTURE/   # Architecture transition PDFs, Markdown sources, and Mermaid diagrams
├── gateway/                       # Gateway CLI, config, USB/JTAG detector, FIFO queue, programmer, WSS client
├── host/                          # Optional Python API and CLI client for uploading local bitstreams
├── projects/                      # Reference PYNQ-Z2 Verilog/constraint sources and test .bit fixtures
├── server/                        # Central server CLI, TLS reload, HTTPS REST + WSS hub, SQLite WAL store
├── tests/                         # 22 unittest modules (127 tests)
└── web/                           # Separated User and Admin portals (Arctic White theme, zero innerHTML)
```

Runtime directories (`data/`, `build/`, `toolchain/`) and secrets (`*.key`, `*.crt`, `*.pem`, `*.token`, `*.env`) are excluded via `.gitignore`.

## Implementation Status

| Area | Status | Notes |
|---|---|---|
| Local bitstream validation and `openFPGALoader` wrapper | Implemented and tested | Xilinx 7-series header/sync check, 64 MiB cap, `shell=False`, dual lock, timeout process-group kill |
| Persistent gateway FIFO job queue and USB/JTAG detection | Implemented and tested | Backed by `gateway.db`; validated `busdev_num`, `ftdi_serial`, and `usb_path` selectors |
| Outbound WSS/HTTPS gateway-server communication | Implemented and tested | Bearer auth, bounded queues, strict download path regex, heartbeats |
| User auth, RBAC, reservations, and project bitstream library | Implemented and tested | `scrypt` hashing, SHA-256 session tokens, permanent `project_artifacts/`, audit log |
| Separated User Portal and Admin Portal | Implemented and tested | 6 user views (no raw USB-JTAG diagnostics) and 9 admin views (server-enforced RBAC) |
| Hardware programming on PYNQ-Z2 | Verified on hardware | `nexus_blink.bit` SRAM load (`rc=0`, ~5.6-5.9 s); LED0 ~1 Hz visual confirmation |
| Code-level security audit and hardening | Completed | 8 regression tests added; full suite 127/127 passing |
| LAN HTTPS testing | Dev / prototype only | Tested with a self-signed dev certificate on a local lab network |
| Multi-machine production deployment (`systemd` + CA TLS) | Planned | Templates exist in `deploy/`; not installed; institutional CA/FQDN pending |
| Multi-board hardware validation | Planned | Software `boards.json` pinning is implemented and unit-tested; tested with one physical board |
| PYNQ Linux, microSD boot, board Ethernet, direct SSH | Deprecated | Retired from active architecture (see [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md), ADR-016) |

See [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) for the milestone history.

## Setup and Installation

Tested environment: **Ubuntu 24.04.5 LTS** with `/usr/bin/python3` (Python 3.12).

1. Install system tools on the gateway machine:

   ```bash
   sudo apt update
   sudo apt install -y python3 python3-cryptography openfpgaloader usbutils
   ```

   If your lab runs a separate Python virtualenv (for example, an HDL toolchain venv), keep using `/usr/bin/python3` for FPGA Nexus so `cryptography` is available for `--dev-self-signed` and certificate expiry checks.

2. Allow non-root USB-JTAG access on the gateway machine:

   Confirm the `openFPGALoader` udev rule assigns group `plugdev` (on Ubuntu packages this is typically `/lib/udev/rules.d/99-openfpgaloader.rules`), add your gateway account to `plugdev`, and re-login:

   ```bash
   sudo usermod -aG plugdev "$USER"
   ```

3. Verify USB and JTAG detection with the PYNQ-Z2 connected (jumper JP4 in JTAG mode):

   ```bash
   python3 -m gateway.agent list-usb
   python3 -m gateway.agent scan
   ```

## Running Locally

These commands start a self-contained localhost development instance on `127.0.0.1:8443` with a temporary self-signed TLS certificate and a co-located gateway subprocess.

1. Create an administrator account (choose your own strong password):

   ```bash
   python3 -m server.main --data-dir data/server --create-admin <username> '<password>'
   ```

2. Provision a gateway token file (written atomically with mode `0600`; the token is never printed):

   ```bash
   python3 -m server.main --data-dir data/server \
     --provision-gateway gw-local-01 \
     --token-out data/gateway.token
   ```

3. Start the central server with a co-located gateway agent:

   ```bash
   python3 -m server.main \
     --host 127.0.0.1 \
     --port 8443 \
     --data-dir data/server \
     --dev-self-signed \
     --with-local-gateway \
     --gateway-id gw-local-01 \
     --gateway-token-file data/gateway.token \
     --gateway-data-dir data
   ```

   Open `https://127.0.0.1:8443` in a browser and accept the local self-signed development certificate warning. Standard users can register from the login page (self-registration always creates `role = user`).

4. To run the gateway agent separately on a different machine (after supplying proper TLS certificates):

   ```bash
   python3 -m gateway.agent run-agent \
     --server-ws wss://<server-host>:8443/ws/gateway \
     --gateway-id gw-lab-01 \
     --token-file /path/to/gateway.token \
     --ca-cert /path/to/ca-bundle.crt \
     --strict-security
   ```

5. Optional host CLI usage ([host/client.py](host/client.py)):

   ```bash
   python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> boards
   python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> reserve pynq_z2 --ttl 1800
   python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> submit --board pynq_z2 --bitstream projects/pynq_blink/nexus_blink.bit --wait
   python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> release pynq_z2
   ```

6. For LAN testing on another interface, generate a certificate whose SAN includes that interface IP, pass `--host <lan-ip> --tls-cert <cert> --tls-key <key>`, and keep non-loopback plain HTTP/WS disabled.

## Testing and Verification

Run the full automated suite using the system Python interpreter:

```bash
/usr/bin/python3 -m unittest discover -s tests -v
```

Latest recorded run: **127 tests in 216.388 s — OK** (0 failures, 0 errors across 22 modules). Tests use isolated temporary directories and SQLite databases and do not modify live `data/` files. See [docs/SECURITY_TEST_RESULTS.md](docs/SECURITY_TEST_RESULTS.md) for the module-by-module breakdown.

Physical hardware verification is tracked separately from unit tests. Automated tests mock hardware subprocesses unless explicitly running against an attached PYNQ-Z2.

## Security Considerations

Implemented controls include:

- `scrypt` password hashing with bounded cost parameters and dummy verification on unknown usernames.
- SHA-256-hashed 256-bit bearer tokens, server-enforced RBAC, and per-user ownership checks on projects, artifacts, reservations, and jobs.
- Parameterized SQLite queries, `0600` database/token/key file permissions, `0700` artifact directories, and atomic temp-file writes.
- Strict Content Security Policy (`default-src 'self'`), `X-Content-Type-Options: nosniff`, masked `Server` header, per-user upload rate limiting (`30/min`), bounded WebSocket/limiter queues, and symlink-safe bitstream downloads.
- Non-shell `subprocess` execution (`shell=False`) with allowlisted board profiles, validated USB selectors, and cross-process `flock` locking.
- Pre-bind TLS `SSLContext` validation, `SIGHUP` certificate reload with rollback, and refusal of non-loopback plain HTTP/WS unless dev flags are explicitly passed.

Current deployment caveats:

- This repository is currently verified as a **local/LAN prototype**, not a hardened public internet service.
- Do not expose the built-in Python `ThreadingHTTPServer` directly to the public internet; place a reverse proxy and firewall in front of port `8443` and provision CA-issued TLS certificates.
- Session tokens in the browser are stored in `sessionStorage` rather than `HttpOnly` cookies (mitigated by strict CSP and zero `innerHTML`, but cookie + CSRF migration is recommended for public multi-tenant hosting).
- Offline static scanners (`bandit`, `semgrep`, `pip-audit`) were not installed on the development machine.

See [SECURITY.md](SECURITY.md), [docs/SECURITY_AUDIT_REPORT.md](docs/SECURITY_AUDIT_REPORT.md), and [docs/SECURITY_REMEDIATION_REPORT.md](docs/SECURITY_REMEDIATION_REPORT.md) for full details.

## Known Limitations and Roadmap

- **Single verified board model:** Only `pynq_z2` is enabled and physically tested.
- **Volatile SRAM loading only:** Boards lose their bitstream when power-cycled; flash programming is not enabled.
- **Production deployment pending:** `deploy/systemd/*.service` templates and institutional CA TLS certificates have not yet been installed.
- **Host CLI parity:** `host/client.py` supports legacy direct job submission; it does not yet expose subcommands for the project bitstream library, logs, cancellation, or hardware confirmation.
- **Backups and CI:** Automated SQLite online backups and CI workflows (tests + SAST) are not configured yet.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for coding conventions, hardware verification expectations, and pull request requirements.

## License

No license file has been added to this repository yet. All rights are reserved by the repository owner until an explicit license is chosen and added.
