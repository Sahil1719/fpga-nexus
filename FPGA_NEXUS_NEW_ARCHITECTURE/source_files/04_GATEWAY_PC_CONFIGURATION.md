---
title: Gateway PC Configuration
subtitle: Ubuntu 24.04.5 Setup, udev USB Permissions, Python Environment Split, and Daemon Operation
label: Document 04 · Gateway Setup
doc_id: FNX-NA-04
version: 1.0
date: 2026-12-22
status: PARTIALLY COMPLETED
extra: OS=Ubuntu 24.04.5 LTS; Kernel=7.0.0-44-generic; Python=/usr/bin/python3 (3.12.3); udev=/lib/udev/rules.d/99-openfpgaloader.rules
summary: Practical setup guide for the HP 280 Pro G4 SFF gateway PC. Covers verified udev USB rules, the critical difference between system Python and the openXC7 venv, openFPGALoader installation checks, optional brltty conflict awareness, and why the gateway stays lightweight and always-on.
highlights: udev Rule Installed|99-openfpgaloader|PASS; openFPGALoader|0.12.0-1 apt|PASS; System Python|3.12.3 + crypto|PASS; systemd Service|Not Configured|NOT STARTED
---

# Why the Gateway PC Is Like a Lab Technician

Imagine the gateway PC as a quiet, reliable lab technician who sits next to the FPGA bench 24/7. The technician does not compile students' homework — students compile on their own laptops. Instead, the technician keeps the USB cable plugged in, keeps the lab software ready, unlocks the bench for one student at a time, runs `openFPGALoader`, writes down everything in the logbook, and texts the website back with the result.

Because the technician stays lightweight, the PC never stalls under heavy synthesis jobs!

# Verified Software & OS Environment

| Item | Verified State (2026-12-22) |
|---|---|
| Operating System | `Ubuntu 24.04.5 LTS` (kernel `7.0.0-44-generic`) |
| CPU / Memory | Intel Core i7-8700 @ 3.20 GHz (12 threads), 15 GiB RAM |
| Primary Network (`enp1s0`) | `10.240.158.21/23`, default route `via 10.240.158.2` |
| `openFPGALoader` | `0.12.0-1` (Ubuntu apt package at `/usr/bin/openFPGALoader`) |
| `python3` (system) | `Python 3.12.3` (`3.12.3-0ubuntu2.1`) — ships `cryptography`, `pycairo`, `PangoCairo`, `pygments` |
| `~/opt/openxc7/venv` | Separate venv used **only** by OpenXC7 build tools — **lacks `cryptography`**! |
| `lsusb` (`usbutils`) | Installed at `/usr/bin/lsusb` |
| `udev` rule | `/lib/udev/rules.d/99-openfpgaloader.rules` **already installed** |

> **IMPORTANT:** Always Use `/usr/bin/python3` for Server, Gateway, Tests & PDFs | During the M10 audit, running `python3` inside an active `openxc7` shell caused 9 TLS tests to fail with `ModuleNotFoundError: No module named 'cryptography'`. Use `/usr/bin/python3` explicitly for `server.main`, `gateway.agent`, `unittest`, and PDF builds. Keep `source "$HOME/opt/openxc7/export.sh"` strictly for **Host-side** bitstream builds.

# USB Permissions & `udev` Rules (Verified)

By default on Linux, only `root` can open raw USB devices like the FTDI FT2232H (`0403:6010`). That is why many tutorials tell you to run `sudo openFPGALoader ...`. On this gateway PC, however, the Ubuntu `openfpgaloader` package already ships **`/lib/udev/rules.d/99-openfpgaloader.rules`**, line 14:

```text:/lib/udev/rules.d/99-openfpgaloader.rules (line 14)
ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6010", MODE="664", GROUP="plugdev", TAG+="uaccess"
```

That rule lets members of the `plugdev` group (and logged-in desktop users via `uaccess`) access the PYNQ-Z2 JTAG interface **without running the gateway agent as `root`** — a huge security win!

- **Check your group membership:** Run `id` and verify `plugdev` appears in the output (if not, `sudo usermod -aG plugdev $USER` and re-login).
- **Watch out for `brltty`:** `/lib/udev/rules.d/85-brltty.rules` also references `0403:6010` on Ubuntu 24.04. While `openFPGALoader` usually claims Channel A cleanly, if a Braille daemon ever grabs `/dev/ttyUSB*`, check `systemctl status brltty` or disable `brltty-udev`.
- **ModemManager protection:** `/etc/udev/rules.d/70-snap.snapd.rules` already marks `0403` with `ID_MM_DEVICE_MANUAL_SCAN_ONLY="1"`, preventing ModemManager from probing serial ports.

# Verification Commands (Run on Gateway PC)

```terminal:Gateway readiness verification commands
# 1. Confirm openFPGALoader package version (note: --version flag does NOT exist in 0.12.0-1)
dpkg -l openfpgaloader

# 2. Confirm PYNQ-Z2 board support
openFPGALoader --list-boards | grep pynq

# 3. Check USB attachment (expect 0403:6010 when PYNQ-Z2 is plugged in)
lsusb

# 4. Run live JTAG detection (requires board plugged into PROG/UART port)
openFPGALoader --detect

# 5. Run Gateway Agent hardware scan (JSON output)
/usr/bin/python3 -m gateway.agent scan

# 6. Check Gateway Agent board state refresh
/usr/bin/python3 -m gateway.agent board-status --refresh
```

# Making the Gateway Operational 24/7 (Pending Work)

Right now, `gateway.agent run-agent` and `server.main` are launched manually in a terminal. For production lab operation (Milestone 8 / deployment phase), create a non-root **`systemd` service** (`fpga-nexus-gateway.service`) running as a dedicated user in `plugdev` with `Restart=always`, `NoNewPrivileges=true`, `ProtectSystem=strict`, and `ReadWritePaths=/home/sahiln/fpga-nexus/data`. **Do not** run the agent as `root`.
