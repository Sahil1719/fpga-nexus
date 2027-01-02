# Quartus Programmer & `openFPGALoader` Investigation (DE10-Standard)

> [!NOTE]
> **Read-only investigation — nothing was downloaded or installed.**
> Gateway host verified via `/etc/os-release`: **Ubuntu 26.04.1 LTS** (`VERSION_ID="26.04"` — newer than the 24.04.5 LTS assumption in the prompt), **`836G` free** on `/`, existing isolated toolchains under `~/opt/` (`ecp5`, `openxc7`, `shrike`), and `/usr/bin/openFPGALoader v0.13.1`.

## 1. Installation Options Compared

| Option | Source / Format | Binaries & Firmware | License | Disk & Time | Recommendation |
|---|---|---|---|---|---|
| **Quartus Prime Stand-Alone Programmer & Tools** (`QuartusProgrammerSetup-*.run`) | Official Altera/Intel download (no APT/DEB repo) | `quartus_pgm`, `jtagconfig`, `jtagd`, **`blaster_6810.hex`** | **Free** (no license file needed) | ~1.5–2.5 GB download, ~2–4 GB installed; ~5–10 min | **Recommended** |
| **Full Quartus Prime Lite** (`QuartusLiteSetup-*.run` + Cyclone V `.qdz`/`.qrz`) | Official Altera/Intel download (no APT/DEB repo) | Full IDE/synthesis + `quartus_pgm`, `jtagconfig`, `blaster_6810.hex` | **Free** (Cyclone V supported; no license file) | ~7.7 GB download, **30–36 GB** installed (40 GB free recommended); ~20–40 min | Only if compiling `.sof`/`.rbf` on the gateway host (unnecessary for FPGA Nexus, which compiles on host PCs) |
| **Quartus Prime Standard / Pro** | Official Altera/Intel download | Full suite | **Paid license** required (not needed for Cyclone V SRAM programming) | 30–60+ GB | **Not needed** |
| **Community `.deb` / third-party packages** | Unofficial | Varies; unverified provenance | Same Intel EULA | Varies | **Avoid** (supply-chain risk for gateway lab host) |
| **`openFPGALoader v0.13.1` (`-c usb-blasterII`)** | Already installed at `/usr/bin/openFPGALoader` | Supports `--index-chain`, `--misc-device`, `--probe-firmware` | Open source (Apache-2.0) | 0 extra disk | **Partial alternative only** (see Section 3) |

## 2. Isolated Install Path (`~/opt/quartus/`) & Requirements

- Intel/Altera does **not** ship official Ubuntu `.deb` / APT packages.
- The standalone `.run` installer supports non-root unattended installation into `~/opt/quartus/` (matching `~/opt/{ecp5,openxc7,shrike}`):
  ```bash
  chmod +x QuartusProgrammerSetup-<version>-linux.run
  ./QuartusProgrammerSetup-<version>-linux.run --mode unattended --installdir "$HOME/opt/quartus"
  ```
- Expected binary path: `~/opt/quartus/quartus/bin/quartus_pgm` and `~/opt/quartus/quartus/bin/jtagconfig` (plus `blaster_6810.hex` under `~/opt/quartus/quartus/linux64/`).
- **Host library status (Ubuntu 26.04.1 LTS):** `libusb-1.0.so.0`, `libudev.so.1`, `libtinfo.so.6`, `libncurses.so.6`, `libncursesw.so.6`, and `libpng16.so.16` are already installed. After installing, verify `ldd` on `quartus_pgm`/`jtagconfig` in case a given Quartus release still checks for `libtinfo.so.5`/`libncurses.so.5` or `libudev1:i386`.
- **Udev status:** `/lib/udev/rules.d/99-openfpgaloader.rules` already grants `MODE="664", GROUP="plugdev", TAG+="uaccess"` for `09fb:6810` and `09fb:6010`; `sahiln` is already in `plugdev`.

## 3. Can `openFPGALoader -c usb-blasterII` Substitute for Quartus?

**Not as a zero-Quartus replacement for the current `.sof`-based adapter, and with one major firmware caveat:**

1. **Formats:** `openFPGALoader` supports **uncompressed `.rbf` only** for Cyclone V JTAG (it cannot program proprietary Intel `.sof` files, and our `IntelQuartusPgmAdapter` in `gateway/services/programmer.py` targets `.sof @2`).
2. **FX2 firmware dependency (`09fb:6810` → `09fb:6010`):** `openFPGALoader v0.13.1` requires `--probe-firmware <path/to/blaster_6810.hex>` to initialize a cold USB-Blaster II (`09fb:6810`). That firmware image is proprietary and normally comes from Quartus / the Stand-Alone Programmer installer.
3. **Practical role:** Once the Stand-Alone Programmer is installed (providing `quartus_pgm`, `jtagconfig`, and `blaster_6810.hex`), `quartus_pgm` is the cleanest, officially supported `.sof @2` backend matching FPGA Nexus's existing adapter. `openFPGALoader -c usb-blasterII` can remain an optional future `.rbf` test path if needed.

## 4. Recommended Path (Approval Required)

1. Approve downloading and installing **Altera/Intel Stand-Alone Quartus Prime Programmer and Tools** (free, no license file) into **`~/opt/quartus/`**.
2. Do **not** install full Quartus Prime Lite/Standard on the gateway host (FPGA Nexus builds happen on host PCs).
## 5. Installed State (2027-01-02)

- **Installer:** `~/Downloads/QuartusProgrammerSetup-24.1std.0.1077-linux.run` (`419M`, SHA-1 `e44db75a76b5924e7f16043513ea8837695a97ef` verified)
- **Install directory:** `~/opt/quartus/qprogrammer/` (`1.6G`) — note the `qprogrammer/` subdirectory rather than `quartus/`
- **Binaries verified:**
  - `~/opt/quartus/qprogrammer/bin/quartus_pgm` (`Version 24.1std.0 Build 1077 03/04/2025 SC Standard Edition`, exit `0`)
  - `~/opt/quartus/qprogrammer/bin/jtagconfig` (`Version 24.1std.0 Build 1077 03/04/2025 SC Standard Edition`, exit `0`)
  - `~/opt/quartus/qprogrammer/bin/jtagd`
- **Firmware verified:** `~/opt/quartus/qprogrammer/linux64/blaster_6810.hex` (`20,760 B`, SHA-256 `9b32a2162ce47bd18ef19cd0f98eea07aaa52ce8ca2f70939b29c37e5badbeaf`)
- **Shared libraries (`LD_LIBRARY_PATH=~/opt/quartus/qprogrammer/linux64`):** **0 missing** for `quartus_pgm`, `jtagconfig`, and `jtagd` on Ubuntu 26.04.1 LTS
- **Safety locks:** `intel_de10_standard.enabled=False` and `de10_standard_jtag_sram.programming_enabled=False` remain unchanged (`common/boards.py` records `programmer_executable` and `jtag_executable` absolute paths; `FPGAProgrammer` still uses `shutil.which` unless updated separately).
