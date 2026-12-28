# FPGA Nexus

FPGA Nexus is a multi-board remote FPGA laboratory management and programming platform. Users build bitstreams locally on their own computer, upload them through a web portal, reserve an available physical board, and program it through a Linux gateway agent — over FTDI USB-JTAG (`.bit`) or USB-CDC / MicroPython SPI (`.bin`).

The project eliminates the need to run FPGA synthesis on the lab gateway machine or maintain Linux, microSD cards, and SSH servers on target FPGA boards.

## Purpose and Problem Statement

Academic and research labs often share a small pool of heterogeneous FPGA boards connected to a lab PC. Sharing them manually creates three recurring problems:

- Users overwrite each other's designs or contend for the same USB programmer.
- Boards without a full Linux environment (or labs preferring bare-metal JTAG / microcontroller-assisted flashing) cannot rely on per-board SSH access.
- Running vendor synthesis tools on a shared gateway PC mixes untrusted user builds with hardware control and risks toolchain conflicts.

FPGA Nexus separates these responsibilities: synthesis stays on the user's host machine (or in isolated `~/opt/` toolchains), user and reservation management live in a central HTTPS server, and a lightweight outbound-only gateway agent handles board detection, queuing, validation, and programming on the lab machine.

## Architecture Overview

```mermaid
flowchart LR
    subgraph Host["Host Machine (User PC)"]
        TC["Local FPGA Toolchain\n(Vivado/openXC7, OSS CAD, ForgeFPGA)"]
        BR["Web Browser\n(User / Admin Portal)"]
        CLI["host/client.py\n(Optional Python CLI)"]
        LN["scripts/fpga-nexus\n(Desktop Icon + CLI Launcher)"]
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
        PR["Modular Programmer\n(Xilinx, ECP5, Shrike adapters)"]
        DT["Multi-Bus Detector\n(detector.py, inventory.py)"]
    end

    subgraph Boards["Physical FPGA Fleet"]
        PYNQ["PYNQ-Z2 x2 (XC7Z020)\n0403:6010 Xilinx/TUL · USB-JTAG"]
        ECP5["Lattice ECP5-5G Versa x4\n0403:6010 FTDI · ispClock J50"]
        SHRIKE["Vicharak Shrike-lite v1.0\nRP2040 + SLG47910V · USB-CDC -> SPI0"]
    end

    TC --> BR
    TC --> CLI
    LN -.->|"starts"| API
    LN -.->|"starts"| RC
    BR -->|"HTTPS"| API
    CLI -->|"HTTPS + Bearer"| API
    API <--> WSH
    API --> DB
    WSH --> DB
    DB --> PA
    DB --> BS
    RC -->|"Outbound WSS (/ws/gateway)"| WSH
    RC -->|"HTTPS GET .bit / .bin"| API
    RC --> JM
    RC --> DT
    JM --> PR
    PR --> DT
    PR -->|"openFPGALoader -b pynq_z2"| PYNQ
    PR -->|"openFPGALoader -c ft2232"| ECP5
    PR -.->|"mpremote -> shrike.flash()"| SHRIKE
    DT -->|"lsusb / udevadm / JTAG / REPL"| Boards
```

Key architectural boundaries:

- **Host machine:** Performs RTL synthesis, place-and-route, and `.bit` / `.bin` generation.
- **Website and central server:** Serves the User and Admin portals (`web/`), enforces authentication and role-based access control, tracks live board availability, manages reservations, validates and stores `.bit`/`.bin` project bitstreams using board-specific rules, and dispatches jobs.
- **Gateway machine:** Opens no inbound network ports. Connects outbound to the central server over `wss://` and fetches staged bitstreams over `https://`. Serializes programming per board and invokes board-specific adapters (`openFPGALoader` or `mpremote`) without a shell (`shell=False`).
- **FPGA development boards:** Connect physically to the gateway PC over USB-JTAG (PYNQ-Z2, Lattice ECP5-5G Versa) or USB-CDC (Shrike-lite). No microSD card, PYNQ Linux image, dedicated board Ethernet, or SSH-to-board session is used.

Explore the updated visual docs directly in your browser:

- [docs/architecture-block-diagram-multiboard.html](docs/architecture-block-diagram-multiboard.html) — Interactive 8-layer multi-board block diagram (37 blocks, 52 connections, 5 tabs)
- [docs/bitstream-journey-animation.html](docs/bitstream-journey-animation.html) — Animated top-to-bottom bitstream travel walkthrough for all 3 board families
- [docs/FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md](docs/FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md) / [PDF](docs/FPGA_Nexus_MultiBoard_Simple_Guide.pdf) — Plain-English guide, viva Q&A, and glossary
- [docs/ARCHITECTURE_BLOCK_DIAGRAM.md](docs/ARCHITECTURE_BLOCK_DIAGRAM.md) / [architecture-block-diagram.html](docs/architecture-block-diagram.html) — Earlier PYNQ-only architecture snapshot (preserved)

## End-to-End Workflow

1. **Build locally:** Generate a compatible `.bit` (Xilinx 7-series or Lattice ECP5) or `.bin` (Renesas ForgeFPGA `SLG47910V`) file on your own computer.
2. **Sign in and inspect availability:** Authenticate in the web portal. A board appears as available only when its gateway is online, the physical USB interface and expected FPGA/REPL probe pass, and the board is neither reserved, busy, nor in maintenance.
3. **Reserve a board:** Acquire an exclusive time-limited reservation for an available board.
4. **Store bitstreams in a project:** Upload one or more `.bit` or `.bin` files into **My Projects**. The file picker adapts to the target board, and the server validates actual binary structure (not file extension alone) via `BITSTREAM_VALIDATORS`. Files receive unique `artifact_id`s inside `project_artifacts/` (capped at 100 files and 512 MiB per project).
5. **Submit a programming job:** In **Upload & Program**, pick the reserved board, project, and stored bitstream, and hit **Program**. The live **Programming Log Output** and **Hardware Verification** panel appears immediately in the same tab and polls every 2 s while the server stages a copy in `data/server/bitstreams/` and dispatches over WebSocket.
6. **Gateway validation and programming:** The gateway validates the download path, fetches the `.bit`/`.bin`, enqueues it in a per-board FIFO queue backed by `gateway.db`, acquires an in-process lock and cross-process `flock`, re-verifies SHA-256 and board identity, and runs the board's programming adapter with `shell=False` and timeout process-group kill (`120 s` JTAG / `60 s` Shrike).
7. **Verify hardware and release:** Inspect live logs in **Upload & Program** (or **My Jobs**), confirm physical hardware behavior (LED blink, 14-seg countdown/chase, etc.), and release the reservation.

## Supported Hardware

Board profiles live in the allowlist in [common/boards.py](common/boards.py):

| Board ID | Model | Device / Family | Interface & USB ID | Validator & File | Programmer Mode | Status |
|---|---|---|---|---|---|---|
| `pynq_z2` | Digilent / TUL PYNQ-Z2 | `xc7z020clg400-1` (Zynq-7000) | FTDI USB-JTAG (`0403:6010`, `Xilinx / TUL`, shared serial `1234-tul`) | `xilinx_7series_bit` (`.bit`) | `openFPGALoader -b pynq_z2` (volatile SRAM, `120 s`) | **Verified (x2 boards)** — JP4=JTAG; LED0 ~1 Hz blink confirmed |
| `lattice_ecp5_versa_01` | Lattice ECP5-5G Versa | `LFE5UM5G-45F` (ECP5) | FTDI USB-JTAG (`0403:6010`, `FTDI / Lattice_ECP5_5G_VERSA_Board`, unique serials `FT1V73S6`–`FT1V7448`) | `lattice_ecp5_bit` (`.bit`) | `openFPGALoader -c ft2232 --file-type bit --misc-device 0x00191043,8,ispclock --index-chain 0` (volatile SRAM, `120 s`) | **Verified (x4 boards)** — factory `J50` supported; blink & countdown/chase confirmed |
| `vicharak_shrike_lite_01` | Vicharak Shrike-lite v1.0 | `RP2040` + `SLG47910V` (ForgeFPGA) | USB-CDC (`/dev/ttyACM*`, expected `2e8a:0005`, no JTAG) | `forgefpga_slg47910_bin` (exact `46,408 B` `.bin`) | `mpremote` -> `:nexus_active.bin` -> `shrike.flash()` over SPI0 (SRAM, `60 s`) | **Code ready / M17-F pending** — `6/6` mocked tests pass; awaiting physical USB enumeration |
| `intel_de10_standard` | Terasic DE10-Standard | `5CSXFC6D6F31C6` (Cyclone V) | USB-Blaster II (`09fb:6810`) | `intel_sof_unimplemented` (`.sof`/`.rbf`) | `quartus_pgm` (planned) | **Disabled placeholder** (`enabled=False`) |

### Multi-Board Identity & Shared `0403:6010` Disambiguation

- **PYNQ-Z2 vs. Lattice ECP5-5G Versa:** Both share FTDI VID:PID `0403:6010`. `gateway/hardware/detector.py` separates them using `usb_vendor_match` / `usb_model_match` regexes (`Xilinx`/`TUL` vs. `FTDI`/`Lattice_ECP5_5G_VERSA_Board`).
- **Identical PYNQ-Z2 boards:** Share factory serial `1234-tul`. `gateway/hardware/inventory.py` maps board instance IDs to stable sysfs `usb_path` values via optional `boards.json` (see [deploy/boards.json.example](deploy/boards.json.example)). Unpinned ambiguous devices fail closed.
- **Factory-default Lattice `J50` jumpers:** Put an `ispClock 5406D` (`0x00191043`, `irlength 8`) alongside the `LFE5UM5G-45` (`0x81112043`, index 0) in the JTAG chain. The declarative `jtag_misc_devices` and `jtag_index_chain` fields handle all 4 boards without changing hardware jumpers.

## Technology Stack

- **Backend and gateway:** Python standard library (`http.server`, `ssl`, `sqlite3`, `subprocess`, `fcntl`, `hashlib`, `hmac`). Only [common/security.py](common/security.py) imports `cryptography` (optional distro package for `--dev-self-signed` certificate generation and expiry inspection).
- **Storage:** SQLite in WAL mode (`central.db`, `gateway.db`) plus `0700` artifact directories (`project_artifacts/`, `bitstreams/`).
- **Web frontend:** Vanilla HTML5, CSS3, and ES2022 JavaScript (`web/`), served same-origin with no Node.js/npm build step and no external CDNs (assets versioned `?v=20261226.4`).
- **Hardware tooling & isolated toolchains:**
  - System `/usr/bin/openFPGALoader` (`0.13.1-1`), `lsusb`, and `udevadm` on Ubuntu 24.04.5 LTS.
  - Isolated `~/opt/openxc7/` (Xilinx builds — untouched).
  - Isolated `~/opt/ecp5/` (OSS CAD Suite `2026-12-26`: Yosys `0.72+120`, `nextpnr-ecp5`, Project Trellis `ecppack` `1.4` — **keep `~/opt/ecp5/bin` off `PATH`**, because its bundled `lsusb` wrapper shadows `/usr/bin/lsusb` and breaks gateway detection).
  - Isolated `~/opt/shrike/venv/` (`mpremote 1.29.0`) and staged official MicroPython UF2 under `~/opt/shrike/firmware/`.
- **Reference HDL projects & bitstreams:** `projects/pynq_blink/`, `projects/pynq_smoke/`, `projects/ecp5_versa_blink/`, `projects/ecp5_versa_countdown/` (also copied to [docs/versa_countdown.bit](docs/versa_countdown.bit)), and `projects/shrike_lite_blink/`.
- **Tests:** Python standard `unittest` (`tests/` — 24 modules, 146 tests).

## Repository Structure

```text
.
├── common/                        # Shared security, multi-format validators, board allowlist, WS client
├── deploy/                        # Uninstalled systemd templates, gateway.env.example, boards.json.example
├── docs/                          # Reports, simple guide, PDFs, interactive HTML diagrams & animation
│   ├── README.md                  # Documentation index (active vs historical/deprecated)
│   ├── architecture-audio/        # Offline MP3 narration clips for earlier PYNQ-only diagram
│   ├── milestone-reports/         # Historical milestone PDFs (M3-M15) and legacy master report
│   ├── tools/                     # PyCairo/PangoCairo PDF generator scripts
│   ├── ui-screenshots/            # Captured browser verification screenshots
│   └── versa_countdown.bit        # Verified Lattice ECP5-5G Versa 10->0 countdown + chase bitstream
├── FPGA_NEXUS_NEW_ARCHITECTURE/   # Architecture transition PDFs, Markdown sources, and Mermaid diagrams
├── gateway/                       # Gateway CLI, multi-bus detector, FIFO queue, 3 adapters, WSS client
├── host/                          # Optional Python API and CLI client for uploading local bitstreams
├── projects/                      # Reference PYNQ-Z2, Lattice ECP5-5G Versa & Shrike-lite artifacts
├── scripts/                       # Desktop & CLI launcher (`fpga-nexus`) starting server + gateway
├── server/                        # Central server CLI, TLS reload, HTTPS REST + WSS hub, SQLite WAL store
├── tests/                         # 24 unittest modules (146 tests)
└── web/                           # Separated User & Admin portals (Arctic White, instant upload logs)
```

Runtime directories (`data/`, `build/`, `toolchain/`) and secrets (`*.key`, `*.crt`, `*.pem`, `*.token`, `*.env`) are excluded via `.gitignore`.

## Implementation Status

| Area | Status | Notes |
|---|---|---|
| Multi-board profile, validator & adapter architecture | Implemented and tested | `common/boards.py`, `BITSTREAM_VALIDATORS` (`.bit`/`.bin`), 3 programmer adapters |
| Local validation, FIFO queue & locking | Implemented and tested | `shell=False`, dual lock (`threading.Lock` + `flock`), timeout process-group kill |
| Outbound WSS/HTTPS gateway-server communication | Implemented and tested | Bearer auth, bounded queues, strict download path regex, `.bit`/`.bin` cleanup |
| User auth, RBAC, reservations & project library | Implemented and tested | `scrypt`, SHA-256 session tokens, permanent `project_artifacts/` (`.bit`/`.bin`), audit log |
| Separated User & Admin portals + instant live logs | Implemented and tested | 6 user views (live log + HW verify inside Upload & Program) and 9 admin views |
| One-click launcher (`scripts/fpga-nexus`) | Implemented and verified | `start\|stop\|restart\|status\|open\|logs\|run\|gui\|help`, Desktop icon support |
| PYNQ-Z2 (x2) + Lattice ECP5-5G Versa (x4) hardware | **Verified on hardware** | All 6 (`0403:6010`) detected simultaneously; blink & countdown/chase confirmed |
| Vicharak Shrike-lite v1.0 (M17) | Code ready / USB pending | `mpremote` venv, UF2 & `.bin` validator ready (`6/6` mocked tests); M17-F pending |
| Code-level security audit and hardening | Completed | Full suite `145/146` passing (see Testing note below) |
| LAN HTTPS testing | Dev / prototype only | Tested with a local self-signed dev certificate |
| Multi-machine production deployment (`systemd` + CA TLS) | Planned | Templates exist in `deploy/`; not installed; institutional CA/FQDN pending |
| PYNQ Linux, microSD boot, board Ethernet, direct SSH | Deprecated | Retired from active architecture (ADR-016) |

See [docs/M16_LATTICE_ECP5_VERSA_REPORT.md](docs/M16_LATTICE_ECP5_VERSA_REPORT.md) and [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) for details.

## Setup and Installation

Tested environment: **Ubuntu 24.04.5 LTS** with `/usr/bin/python3`.

1. Install system tools on the gateway machine:

   ```bash
   sudo apt update
   sudo apt install -y python3 python3-cryptography openfpgaloader usbutils
   ```

   Keep using `/usr/bin/python3` for FPGA Nexus (do not use an HDL venv Python), and do not add `~/opt/ecp5/bin` to your default `PATH` (its `lsusb` wrapper shadows `/usr/bin/lsusb`).

2. Allow non-root USB access on the gateway machine:

   ```bash
   sudo usermod -aG plugdev dialout "$USER"
   ```

   Re-login after updating groups (`plugdev` grants USB-JTAG access via `99-openfpgaloader.rules`; `dialout` grants `/dev/ttyACM*` access for USB-CDC boards like Shrike-lite).

3. Verify detection with your boards connected:

   ```bash
   /usr/bin/python3 -m gateway.agent list-usb
   /usr/bin/python3 -m gateway.agent scan
   ```

## Running Locally

### Quick Start (Launcher Script)

[scripts/fpga-nexus](scripts/fpga-nexus) starts, stops, monitors, and opens both the central server and the local gateway agent together:

```bash
./scripts/fpga-nexus start
./scripts/fpga-nexus status
./scripts/fpga-nexus open
./scripts/fpga-nexus logs
./scripts/fpga-nexus stop
```

### Manual Setup (Server + Local Gateway)

1. Create an administrator account (choose your own strong password):

   ```bash
   /usr/bin/python3 -m server.main --data-dir data/server --create-admin <username> '<password>'
   ```

2. Provision a gateway token file (written atomically with mode `0600`; never printed):

   ```bash
   /usr/bin/python3 -m server.main --data-dir data/server \
     --provision-gateway gw-local-01 \
     --token-out data/gateway.token
   ```

3. Start the central server with a co-located gateway agent:

   ```bash
   /usr/bin/python3 -m server.main \
     --host 127.0.0.1 \
     --port 8443 \
     --data-dir data/server \
     --dev-self-signed \
     --with-local-gateway \
     --gateway-id gw-local-01 \
     --gateway-token-file data/gateway.token \
     --gateway-data-dir data
   ```

4. To run the gateway agent separately on another machine (with proper TLS certificates):

   ```bash
   /usr/bin/python3 -m gateway.agent run-agent \
     --server-ws wss://<server-host>:8443/ws/gateway \
     --gateway-id gw-lab-01 \
     --token-file /path/to/gateway.token \
     --ca-cert /path/to/ca-bundle.crt \
     --strict-security
   ```

5. Optional host CLI usage ([host/client.py](host/client.py)):

   ```bash
   /usr/bin/python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> boards
   /usr/bin/python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> reserve lattice_ecp5_versa_01 --ttl 1800
   /usr/bin/python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> submit --board lattice_ecp5_versa_01 --bitstream projects/ecp5_versa_countdown/versa_countdown.bit --wait
   /usr/bin/python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> release lattice_ecp5_versa_01
   ```

## Testing and Verification

Run the full automated suite using the system Python interpreter:

```bash
/usr/bin/python3 -m unittest discover -s tests -v
```

Latest recorded run: **145 / 146 passing** across 24 test modules (`tests/test_m16_lattice_ecp5_versa.py` `10/10`, `tests/test_m17_vicharak_shrike_lite.py` `6/6`, `tests/test_new_arch_gateway_hardening.py` `9/9`). The single remaining error is a pre-existing OpenSSL 3.5+ / Python 3.14 issue in `tests/test_step_e3a_tls_validation.py` (`Missing Authority Key Identifier` on its synthetic intermediate test cert), unrelated to board integrations.

Physical hardware verification is tracked separately from mocked unit tests. Both **PYNQ-Z2 (x2)** and **Lattice ECP5-5G Versa (x4)** have been verified on real hardware; **Vicharak Shrike-lite (M17-F)** physical USB verification is still pending.

## Security Considerations

Implemented controls include:

- `scrypt` password hashing with bounded cost parameters and dummy verification on unknown usernames.
- SHA-256-hashed 256-bit bearer tokens, server-enforced RBAC, and per-user ownership checks on projects, artifacts, reservations, and jobs.
- Parameterized SQLite queries, `0600` database/token/key file permissions, `0700` artifact directories, and atomic temp-file writes.
- Strict Content Security Policy (`default-src 'self'`), `X-Content-Type-Options: nosniff`, masked `Server` header, per-user upload rate limiting (`30/min`), bounded WebSocket/limiter queues, and symlink-safe bitstream downloads.
- Non-shell `subprocess` execution (`shell=False`) with allowlisted board profiles, validated USB/serial selectors, cross-process `flock` locking, and board-specific binary bitstream validation.
- Pre-bind TLS `SSLContext` validation, `SIGHUP` certificate reload with rollback, and refusal of non-loopback plain HTTP/WS unless dev flags are explicitly passed.

Current deployment caveats:

- Verified as a **local/LAN prototype**, not a hardened public internet service.
- Do not expose Python's `ThreadingHTTPServer` directly to the public internet; place a reverse proxy and firewall in front of port `8443` and provision CA-issued TLS certificates.
- Session tokens in the browser are stored in `sessionStorage` rather than `HttpOnly` cookies (mitigated by strict CSP and zero `innerHTML`).
- Offline static scanners (`bandit`, `semgrep`, `pip-audit`) were not installed on the development machine.

See [SECURITY.md](SECURITY.md), [docs/SECURITY_AUDIT_REPORT.md](docs/SECURITY_AUDIT_REPORT.md), and [docs/SECURITY_REMEDIATION_REPORT.md](docs/SECURITY_REMEDIATION_REPORT.md) for full details.

## Known Limitations and Roadmap

- **Vicharak Shrike-lite physical verification (M17-F):** Software, `.bin` validator, `mpremote` adapter, and UI are complete; waiting on physical USB enumeration, MicroPython UF2 flashing, and real LED confirmation.
- **Volatile SRAM loading only:** Boards clear their bitstream on power-off; flash programming is disabled.
- **Live DB browser job note:** End-to-end Lattice SRAM programming was verified via CLI and an isolated temp-DB HTTPS+WSS+gateway run so existing `central.db` user data stayed clean.
- **Pre-existing TLS test note:** Add Authority Key Identifier to the synthetic intermediate cert generator in `tests/test_step_e3a_tls_validation.py` for OpenSSL 3.5+ / Python 3.14 compatibility.
- **Production deployment pending:** `deploy/systemd/*.service` templates and institutional CA TLS certificates have not yet been installed.
- **Host CLI parity & CI:** Add `host/client.py` subcommands for the project bitstream library/logs/cancellation/hardware confirmation, plus automated SQLite backups and CI workflows.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for coding conventions, hardware verification expectations, and pull request requirements.

## License

No license file has been added to this repository yet. All rights are reserved by the repository owner until an explicit license is chosen and added.
