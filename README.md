# FPGA Nexus

FPGA Nexus is a remote FPGA lab platform for managing and programming multiple FPGA boards from a browser. You build your bitstream on your own machine, upload it through the web portal, reserve a connected board, and flash it through an Ubuntu gateway agent over FTDI USB-JTAG (`.bit`) or USB-CDC with MicroPython SPI (`.bin`).

We built it so we do not have to install synthesis tools on the lab PC or keep Linux, microSD cards, and SSH running on every target board.

## Why we built this

When a lab shares a few FPGA boards on one PC, the same three headaches keep coming up:

- People overwrite each other's designs or fight over the same USB cable.
- Bare-metal boards without Linux cannot use SSH, so a per-board SSH setup falls apart as soon as you add boards like the Lattice ECP5-5G Versa or Vicharak Shrike-lite.
- Putting vendor synthesis tools on the gateway PC mixes heavy user builds with the process controlling physical hardware.

The fix is simple: synthesis stays on the user's PC (or in separate folders under `~/opt/`), logins and reservations live in a central HTTPS server, and an outbound-only gateway agent on the lab PC handles USB detection, per-board queues, validation, and flashing.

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
        WSH["Authenticated WSS Hub\n(/ws/gateway, job_ack, job_result_ack)"]
        DB["SQLite WAL Store (server/db.py)\nphysical_slots, atomic dispatch CAS,\n15 s unacked sweep, boot_id reconcile"]
        PA["Project Bitstream Library\n(data/server/project_artifacts/)"]
        BS["Ephemeral Job Staging\n(data/server/bitstreams/)"]
    end

    subgraph Shared["Shared Core (common/)"]
        CM["boards.py · mdp_configs.py\nbitstream.py (incl. iCE40 CRC-16)\njobs.py · baselines.py (7/7 disabled)"]
    end

    subgraph Gateway["Gateway Machine (Ubuntu Linux)"]
        RC["Remote Sync Client\n(remote_client.py, durable ACK)"]
        JM["Per-Board FIFO + Durable ACK\n(job_manager.py, idempotency)"]
        PR["Modular Programmer (4 Adapters)\n(Xilinx, ECP5, Shrike, iCE40 -S)"]
        CL["CleanupDispatcher Stub\n(cleanup.py, 7/7 disabled)"]
        DT["Serial-First Detector & Slots\n(detector.py, inventory.py, slots.json)"]
    end

    subgraph Boards["Physical FPGA Fleet (13 Lab Boards)"]
        PYNQ["PYNQ-Z2 x1 (XC7Z020)\n0403:6010 Xilinx/TUL, usb_path"]
        ECP5["Lattice ECP5-5G Versa x4\n0403:6010 FTDI, ispClock J50"]
        SHRIKE["Vicharak Shrike-lite v1.0 x1\nRP2040 + SLG47910V, USB-CDC -> SPI0"]
        MDP["iCE40UP5K-MDP Rev D x3 (0403:6010)\nMDP01SPI (disabled) · MDP02RGB · MDP03DSP"]
        DE10["DE10-Standard x4\nCyclone V (NOT YET INTEGRATED)"]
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
    DB -.-> CM
    RC -->|"Outbound WSS (/ws/gateway)"| WSH
    RC -->|"HTTPS GET .bit / .bin"| API
    RC --> JM
    RC --> DT
    RC --> CL
    JM --> PR
    PR --> DT
    PR -.-> CM
    PR -->|"openFPGALoader -b pynq_z2"| PYNQ
    PR -->|"openFPGALoader -c ft2232"| ECP5
    PR -.->|"mpremote -> shrike.flash()"| SHRIKE
    PR -->|"iceprog -S CRAM"| MDP
    DT -->|"lsusb / udev / JTAG / REPL"| Boards
```

How the pieces split up:

- **Host machine:** runs RTL synthesis, place and route, and `.bit` or `.bin` generation.
- **Website and central server:** serves the User and Admin portals (`web/`), enforces logins and RBAC, manages `physical_slots` (M19–M22), validates uploaded files with board-specific checks (including M23 iCE40 CRC-16-CCITT), dispatches jobs atomically under `_gw_lock -> store._lock` with durable `job_ack` / `15 s` unacked timeout / `gateway_boot_id` reconnect reconciliation (**M24 P2.1 implemented**; P2.2 release/expiry integration and P2.3 startup reconciliation **NOT IMPLEMENTED**).
- **Gateway machine:** opens zero inbound ports. Dials out over `wss://`, durably records `job_ack` with `idempotency_key` conflict checks in `gateway.db`, downloads staged bitstreams over `https://`, matches boards serial-first (with `usb_path` fallback for unserialized slots), and runs **programming adapters** (`openFPGALoader`, `mpremote`, `iceprog -S` with `shell=False`) separately from the disabled **cleanup dispatcher stub** (`cleanup.py`, returning `not_supported` — **automatic cleanup is NOT enabled on any board family**).
- **FPGA boards (13 physical boards across 5 families):** plug into the gateway over USB-JTAG (`PYNQ-Z2` ×1, `Lattice ECP5-5G Versa` ×4), USB-CDC (`Shrike-lite` ×1, M17-F USB pending), or FTDI USB-SPI (`iCE40UP5K-MDP` ×3 with 3 configs: `mdp_spi_flash` disabled/discovery-only, `mdp_u3_rgb_led`, `mdp_u1_display`). `DE10-Standard` ×4 is **not yet integrated**. Historical database records (`pynq_z2_slot2`, `pynq_z2_slot3`, and legacy pre-M19 MDP rows) do **not** represent additional physical boards. No microSD card, PYNQ Linux image, board Ethernet, or SSH to the board is needed.

Current diagrams and guides in `docs/` (open the HTML file in a browser):

- [docs/ARCHITECTURE_BLOCK_DIAGRAM.md](docs/ARCHITECTURE_BLOCK_DIAGRAM.md): **canonical current** system block diagram, M24 P2.1 ACK/reconciliation sequence, DB/storage layout, and component table
- [docs/architecture-block-diagram-multiboard.html](docs/architecture-block-diagram-multiboard.html): **canonical current** interactive 8-layer block diagram (41 blocks, 60 links, 5 tabs)
- [docs/bitstream-journey-animation.html](docs/bitstream-journey-animation.html): offline animation of a bitstream traveling through PYNQ-Z2, ECP5, and Shrike-lite (pre-M18)
- [docs/FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md](docs/FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md) / [PDF](docs/FPGA_Nexus_MultiBoard_Simple_Guide.pdf): plain-English walkthrough, viva Q&A, and glossary (pre-M18)

_(The superseded PYNQ-only duplicate `docs/architecture-block-diagram.html` has been removed; historical narration clips under `docs/architecture-audio/` and the Dec 22 transition archive under `FPGA_NEXUS_MAIN_ARCHITECTURE/` are preserved.)_

## How a programming job runs

1. Build a compatible `.bit` (Xilinx 7-series or Lattice ECP5) or `.bin` (Renesas ForgeFPGA `SLG47910V`) file on your own computer.
2. Sign in to the web portal. A board shows up as available only when its gateway is online, the USB device and expected FPGA/REPL probe pass, and nobody has it reserved, busy, or in maintenance.
3. Reserve the board.
4. Upload one or more `.bit` or `.bin` files in **My Projects**. The picker filters extensions based on the target board, and the server inspects the actual binary contents via `BITSTREAM_VALIDATORS` instead of trusting the filename. Each file gets a unique `artifact_id` under `project_artifacts/` (capped at 100 files and 512 MiB per project).
5. In **Upload & Program**, pick your reserved board, project, and saved bitstream, then click **Program**. The live **Programming Log Output** and **Hardware Verification** panel opens right there and polls every 2 s while the server copies the file to `data/server/bitstreams/` and dispatches the job over WebSocket.
6. The gateway checks the download URL, pulls the file, adds it to a per-board FIFO queue in `gateway.db`, grabs both an in-process lock and a cross-process `flock`, re-checks SHA-256 and board identity, and runs the adapter for that board with `shell=False` and a timeout kill (`120 s` for JTAG, `60 s` for Shrike).
7. Read the logs in **Upload & Program** (or **My Jobs**), check the LEDs or display on the real board, mark Pass/Fail, and release the reservation.

## Supported Hardware

Enabled board profiles live in [common/boards.py](common/boards.py):

| Board ID | Model | Device / Family | Interface and USB ID | Validator and File | Programmer Mode | Status |
|---|---|---|---|---|---|---|
| `pynq_z2` | Digilent / TUL PYNQ-Z2 | `xc7z020clg400-1` (Zynq-7000) | FTDI USB-JTAG (`0403:6010`, `Xilinx / TUL`, shared serial `1234-tul`) | `xilinx_7series_bit` (`.bit`) | `openFPGALoader -b pynq_z2` (SRAM, `120 s`) | Verified (2 boards, JP4=JTAG, LED0 ~1 Hz blink) |
| `lattice_ecp5_versa_01` | Lattice ECP5-5G Versa | `LFE5UM5G-45F` (ECP5) | FTDI USB-JTAG (`0403:6010`, `FTDI / Lattice_ECP5_5G_VERSA_Board`, serials `FT1V73S6` to `FT1V7448`) | `lattice_ecp5_bit` (`.bit`) | `openFPGALoader -c ft2232 --file-type bit --misc-device 0x00191043,8,ispclock --index-chain 0` (SRAM, `120 s`) | Verified (4 boards, factory `J50`, blink and countdown/chase) |
| `vicharak_shrike_lite_01` | Vicharak Shrike-lite v1.0 | `RP2040` + `SLG47910V` (ForgeFPGA) | USB-CDC (`/dev/ttyACM*`, expected `2e8a:0005`, no JTAG) | `forgefpga_slg47910_bin` (exact `46,408 B` `.bin`) | `mpremote` to `:nexus_active.bin` then `shrike.flash()` over SPI0 (SRAM, `60 s`) | Code ready, M17-F pending (6/6 mocked tests pass; waiting on physical USB) |
| `lattice_ice40up5k_mdp` | Lattice iCE40UP5K-MDP-EVN Rev D (x3) | `iCE40UP5K-UWG30` (4x on-board) | FTDI USB-SPI (`0403:6010`, `FTDI / Dual RS232-HS`, serials `MDP01SPI`, `MDP02RGB`, `MDP03DSP`) | `lattice_ice40up5k_bin` (`.bin` + M23 CRC-16-CCITT) | `iceprog -I A -S` (CRAM, `60 s`); 3 configs: `mdp_spi_flash` (disabled/discovery-only), `mdp_u3_rgb_led`, `mdp_u1_display` | `MDP-02`/`03` verified (M20–M22); `MDP-01` `U37` SPI Flash manual test verified (M23), app SPI adapter & cleanup baseline both disabled |
| `intel_de10_standard` | Terasic DE10-Standard (x4) | `5CSXFC6D6F31C6` (Cyclone V) | USB-Blaster II (`09fb:6810`) | `intel_sof_unimplemented` (`.sof`/`.rbf`) | `quartus_pgm` (planned) | **Not yet integrated** (`enabled=False`) |

### Keeping boards from getting mixed up (`0403:6010`)

- **PYNQ-Z2 vs Lattice ECP5-5G Versa:** both use FTDI VID:PID `0403:6010`. `gateway/hardware/detector.py` checks `usb_vendor_match` and `usb_model_match` (`Xilinx`/`TUL` vs `FTDI`/`Lattice_ECP5_5G_VERSA_Board`) so they never cross-match.
- **Shared PYNQ-Z2 factory serial (`1234-tul`):** confirmed lab inventory is **1** physical PYNQ-Z2 (historical `pynq_z2_slot2` and `pynq_z2_slot3` DB rows are not extra boards). `gateway/hardware/inventory.py` supports pinning slots via `slots.json` / `boards.json` `usb_path` values (see [deploy/boards.json.example](deploy/boards.json.example)) so identical `1234-tul` units never collide if more are added; ambiguous matches fail closed.
- **Factory `J50` jumpers on Lattice:** by default, `J50` puts an `ispClock 5406D` (`0x00191043`, `irlength 8`) in the JTAG chain next to the `LFE5UM5G-45` (`0x81112043`, index 0). `jtag_misc_devices` and `jtag_index_chain` in `common/boards.py` handle all 4 boards as-is without moving jumpers.

## Tech Stack

- **Backend and gateway:** Python standard library (`http.server`, `ssl`, `sqlite3`, `subprocess`, `fcntl`, `hashlib`, `hmac`). Only [common/security.py](common/security.py) uses `cryptography` (distro package for `--dev-self-signed` and cert expiry checks).
- **Storage:** SQLite in WAL mode (`central.db`, `gateway.db`) and `0700` folders (`project_artifacts/`, `bitstreams/`).
- **Frontend:** plain HTML, CSS, and JS (`web/`), served same-origin with no Node/npm build step and no external CDNs (assets versioned with `?v=20261230.3`).
- **System tools and isolated toolchains (Ubuntu 24.04.5 LTS):**
  - System `/usr/bin/openFPGALoader` (`0.13.1-1`), `lsusb`, and `udevadm`.
  - `~/opt/openxc7/` for Xilinx builds (kept untouched).
  - `~/opt/ecp5/` for OSS CAD Suite `2026-12-26` (Yosys `0.72+120`, `nextpnr-ecp5`, Project Trellis `ecppack` `1.4`). Do not add `~/opt/ecp5/bin` to `PATH`, because it ships an `lsusb` wrapper whose output breaks gateway USB parsing.
  - `~/opt/shrike/venv/` with `mpremote 1.29.0` and the official MicroPython UF2 under `~/opt/shrike/firmware/`.
- **Sample HDL and bitstreams:** `projects/pynq_blink/`, `projects/pynq_smoke/`, `projects/ecp5_versa_blink/`, `projects/ecp5_versa_countdown/` (also saved at [docs/versa_countdown.bit](docs/versa_countdown.bit)), and `projects/shrike_lite_blink/`.
- **Tests:** Python `unittest` (`tests/`, 30 modules, 212 tests).

## Repository Layout

```text
.
├── common/                        # Security, bitstream/CRC-16 validators, boards, mdp_configs, jobs, baselines, WS
├── deploy/                        # Uninstalled systemd units, gateway.env.example, boards.json.example
├── docs/                          # Current block diagrams, M16–M24 reports, PDFs, animation
│   ├── README.md                  # Index of current vs historical docs
│   ├── ARCHITECTURE_BLOCK_DIAGRAM.md  # Canonical detailed system diagram & M24 P2.1 sequence
│   ├── architecture-block-diagram-multiboard.html # Canonical interactive 8-layer block diagram
│   ├── architecture-audio/        # Historical narration MP3s (preserved)
│   ├── tools/                     # PyCairo/PangoCairo PDF generators
│   ├── ui-screenshots/            # Browser screenshots
│   └── versa_countdown.bit        # Verified Lattice ECP5-5G Versa 10-to-0 countdown + LED chase .bit
├── FPGA_NEXUS_MAIN_ARCHITECTURE/   # Superseded Dec 22 PYNQ-only transition archive (history only)
├── gateway/                       # Gateway CLI, detector, serial-first inventory, FIFO+ACK queue, 4 adapters, cleanup stub
├── host/                          # Optional Python API and CLI client
├── projects/                      # PYNQ-Z2, ECP5 Versa, Shrike-lite, and iCE40UP5K-MDP projects/bitstreams
├── scripts/                       # Desktop and CLI launcher (fpga-nexus)
├── server/                        # Server CLI, TLS reload, HTTPS REST + WSS hub, SQLite WAL store, physical_slots
├── tests/                         # 30 unittest modules (212 tests)
└── web/                           # User and Admin portals (Arctic White theme, ?v=20261230.3, live upload logs)
```

Runtime data (`data/`, `build/`, `toolchain/`) and secrets (`*.key`, `*.crt`, `*.pem`, `*.token`, `*.env`) are ignored in `.gitignore`.

## Current Status

| Area | Status | Notes |
|---|---|---|
| Multi-board profiles, validators, and adapters | Working | `common/boards.py`, `BITSTREAM_VALIDATORS` (`.bit`/`.bin`), 4 programming adapters (no live SPI Flash adapter) |
| Validation, FIFO queue, and locking | Working | `shell=False`, `threading.Lock` + `flock`, timeout process-group kill |
| Outbound WSS/HTTPS gateway link | Working | Bearer auth, bounded queues, strict download URL regex, `.bit`/`.bin` cleanup |
| Auth, RBAC, reservations, and project library | Working | `scrypt`, SHA-256 session tokens, permanent `project_artifacts/`, audit log |
| User and Admin portals with live upload logs | Working | 6 user views (live log + HW verify inside Upload & Program), 9 admin views |
| One-click launcher (`scripts/fpga-nexus`) | Working | `start`, `stop`, `restart`, `status`, `open`, `logs`, `run`, `gui`, `help` |
| PYNQ-Z2 (x1) and Lattice ECP5-5G Versa (x4) | Verified on hardware | All 5 physical boards (`0403:6010`) verified; blink and countdown/chase confirmed (historical `pynq_z2_slot2`/`slot3` DB rows are not extra boards) |
| Vicharak Shrike-lite v1.0 (M17) | Code ready, USB pending | `mpremote` venv, UF2, and `.bin` validator done (6/6 mocked tests); M17-F pending |
| iCE40UP5K-MDP (x3), serials & CRC-16 (M18–M23) | Done (MDP-01 disabled) | `MDP01SPI`/`MDP02RGB`/`MDP03DSP` verified across 3×3 USB swap; M23 CRC-16 fix & manual `U37` Flash test passed |
| Universal cleanup foundation & P2.1 orchestration (M24) | P2.1 committed (`468f8af`) | Durable `job_ack`, idempotency conflicts, `15 s` timeout, `gateway_boot_id` reconcile; `enforce_dirty_state=False` & 7/7 cleanup baselines disabled/pending; **P2.2 release/expiry & P2.3 startup reconciliation NOT IMPLEMENTED** |
| Security audit fixes | Done | Full suite 211/212 passing (details under Testing) |
| LAN HTTPS | Dev only | Tested with a local self-signed dev cert |
| Production deploy (`systemd` + CA TLS) | Pending | Templates sit in `deploy/`, not installed yet; IT CA cert pending |
| PYNQ Linux, microSD boot, board Ethernet, SSH | Retired | Dropped from the active architecture (ADR-016) |

See [docs/M16_LATTICE_ECP5_VERSA_REPORT.md](docs/M16_LATTICE_ECP5_VERSA_REPORT.md) and [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) for the milestone history.

## Setup

Tested on **Ubuntu 24.04.5 LTS** using `/usr/bin/python3`.

1. Install required system packages on the gateway PC:

   ```bash
   sudo apt update
   sudo apt install -y python3 python3-cryptography openfpgaloader usbutils
   ```

   Always run FPGA Nexus with `/usr/bin/python3`, not an HDL toolchain venv, and keep `~/opt/ecp5/bin` off your default `PATH` so it does not shadow `/usr/bin/lsusb`.

2. Add your user to `plugdev` and `dialout`, then log out and back in:

   ```bash
   sudo usermod -aG plugdev dialout "$USER"
   ```

   `plugdev` covers USB-JTAG boards (`99-openfpgaloader.rules`); `dialout` covers `/dev/ttyACM*` USB-CDC boards like the Shrike-lite.

3. Check that your boards show up:

   ```bash
   /usr/bin/python3 -m gateway.agent list-usb
   /usr/bin/python3 -m gateway.agent scan
   ```

## Running Locally

### Using the launcher script

[scripts/fpga-nexus](scripts/fpga-nexus) starts and manages both the central server and the local gateway agent together:

```bash
./scripts/fpga-nexus start
./scripts/fpga-nexus status
./scripts/fpga-nexus open
./scripts/fpga-nexus logs
./scripts/fpga-nexus stop
```

### Manual commands

1. Create an admin account:

   ```bash
   /usr/bin/python3 -m server.main --data-dir data/server --create-admin <username> '<password>'
   ```

2. Provision a gateway token file (created with mode `0600`, never printed):

   ```bash
   /usr/bin/python3 -m server.main --data-dir data/server \
     --provision-gateway gw-local-01 \
     --token-out data/gateway.token
   ```

3. Start the server with a local gateway subprocess:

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

4. Running a gateway on a separate lab machine (with real TLS certs):

   ```bash
   /usr/bin/python3 -m gateway.agent run-agent \
     --server-ws wss://<server-host>:8443/ws/gateway \
     --gateway-id gw-lab-01 \
     --token-file /path/to/gateway.token \
     --ca-cert /path/to/ca-bundle.crt \
     --strict-security
   ```

5. Optional host CLI ([host/client.py](host/client.py)):

   ```bash
   /usr/bin/python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> boards
   /usr/bin/python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> reserve lattice_ecp5_versa_01 --ttl 1800
   /usr/bin/python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> submit --board lattice_ecp5_versa_01 --bitstream projects/ecp5_versa_countdown/versa_countdown.bit --wait
   /usr/bin/python3 -m host.client --server https://127.0.0.1:8443 --ca-cert data/server/tls/server.crt --token <session-token> release lattice_ecp5_versa_01
   ```

## Testing

Run the full test suite with system Python:

```bash
/usr/bin/python3 -m unittest discover -s tests -v
```

Latest run: **211 / 212 passing** across 30 modules (commit `468f8af`, including `test_m24_p21_job_orchestration.py` 13/13, `test_m24_p21_safety_hardening.py` 9/9, `test_m24_phase1_cleanup_foundation.py` 10/10, `test_m23_ice40_crc16.py` 10/10, `test_m19_mdp_slot_registry.py` 16/16, `test_m18_lattice_ice40up5k_mdp.py` 8/8, `test_m17_vicharak_shrike_lite.py` 6/6, `test_m16_lattice_ecp5_versa.py` 10/10, `test_new_arch_gateway_hardening.py` 9/9). The one remaining error is an older OpenSSL 3.5+ / Python 3.14 issue in `tests/test_step_e3a_tls_validation.py` (`Missing Authority Key Identifier` on its synthetic intermediate test cert), unrelated to the board or M24 work.

Hardware checks are tracked separately from unit tests. **PYNQ-Z2 (x1)**, **Lattice ECP5-5G Versa (x4)**, and **iCE40UP5K-MDP (x3)** (`MDP-02`/`03` via app; `MDP-01` `U37` manual test in M23) passed on physical boards; **Vicharak Shrike-lite (M17-F)** still needs its physical USB check, and **DE10-Standard (x4)** is not yet integrated.

## Security Notes

What is already in place:

- `scrypt` password hashing with bounded cost values and a dummy verify path for unknown usernames.
- SHA-256-hashed 256-bit bearer tokens, server-side RBAC, and ownership checks on projects, artifacts, reservations, and jobs.
- Parameterized SQLite queries, `0600` permissions on DB/token/key files, `0700` artifact folders, and atomic temp-file writes.
- Strict CSP (`default-src 'self'`), `X-Content-Type-Options: nosniff`, masked `Server` header, `30/min` upload rate limit, bounded WebSocket/limiter queues, and symlink-safe bitstream downloads.
- `shell=False` subprocess execution, allowlisted board profiles, regex-checked USB and serial selectors, cross-process `flock` locking, and binary header/content checks on uploads.
- Pre-bind TLS `SSLContext` validation, `SIGHUP` cert reload with rollback, and rejection of non-loopback plain HTTP/WS unless dev flags are passed.

Current limits:

- This is a local/LAN prototype right now, not a public internet deployment.
- Do not expose Python's `ThreadingHTTPServer` straight to the internet; put a reverse proxy and firewall in front of port `8443` and use CA-issued TLS certs.
- Browser tokens live in `sessionStorage` instead of `HttpOnly` cookies (backed by strict CSP and zero `innerHTML`).
- Offline static scanners (`bandit`, `semgrep`, `pip-audit`) were not installed here.

More detail is in [SECURITY.md](SECURITY.md), [docs/SECURITY_AUDIT_REPORT.md](docs/SECURITY_AUDIT_REPORT.md), and [docs/SECURITY_REMEDIATION_REPORT.md](docs/SECURITY_REMEDIATION_REPORT.md).

## Open Items

- **Vicharak Shrike-lite hardware check (M17-F):** software, `.bin` validator, `mpremote` adapter, and UI are ready. Next step is getting the board to enumerate over USB, flashing MicroPython UF2, and checking the LED.
- **SRAM only:** boards lose their configuration when powered off; flash programming stays disabled.
- **Lattice browser job row:** Lattice SRAM flashing was verified via CLI and an isolated temp-DB HTTPS+WSS+gateway run so `central.db` stayed clean.
- **TLS test cert fix:** add Authority Key Identifier to the synthetic intermediate cert in `tests/test_step_e3a_tls_validation.py` for OpenSSL 3.5+ / Python 3.14.
- **Production setup:** `deploy/systemd/*.service` templates and institutional CA certs are not installed yet.
- **Host CLI and CI:** add `host/client.py` subcommands for the project library, logs, cancel, and hardware confirmation, plus automated SQLite backups and CI.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for code conventions, hardware verification rules, and PR expectations.

## License

No license file has been added yet. All rights are reserved by the repository owner until a license is chosen.
