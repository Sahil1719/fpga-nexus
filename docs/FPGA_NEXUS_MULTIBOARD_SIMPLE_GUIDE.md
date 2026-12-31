# FPGA Nexus — Simple Plain-English Guide (Multi-Board Edition)

> **Companion interactive diagram:** Open [architecture-block-diagram-multiboard.html](architecture-block-diagram-multiboard.html) in any browser.
> Historical narration audio clips remain preserved in `docs/architecture-audio/`; the superseded PYNQ-only duplicate HTML diagram has been removed.

---

## 1. What Is FPGA Nexus in One Minute?

Think of FPGA Nexus like a **trusted lab assistant** for real FPGA boards:

1. **You** open a website in your browser (from your laptop or lab PC).
2. You pick a **real, plugged-in** FPGA board and **reserve** it so nobody else interferes.
3. You upload your compiled design file (`.bit` or `.bin`) **once** into your project.
4. You hit **Program**.
5. The **Central Server** checks that the file really belongs to that board and sends a ticket to the **Gateway Agent** (the Ubuntu PC physically wired to the boards).
6. The **Gateway Agent** waits its turn in line, flashes the real board over USB, and sends the live output straight back to your screen.
7. You check the real LEDs/display on the board, mark Pass/Fail, and **release** the board for the next student.

> **Important rule:** Your own laptop builds/compiles the `.bit` or `.bin` file. The Gateway PC **never** compiles your design — its only job is to check the file and flash the board safely.

---

## 2. What Changed Since the Earlier Architecture?

| Area | Earlier (PYNQ-only) | Now (Multi-Board v2) |
|---|---|---|
| **Supported Boards** | 1 board family (`PYNQ-Z2`) | **4 enabled families** (`PYNQ-Z2` ×1, `Lattice ECP5-5G Versa` ×4, `Vicharak Shrike-lite` ×1*, `iCE40UP5K-MDP` ×3 — see `ARCHITECTURE_BLOCK_DIAGRAM.md` for M18–M24 updates) + `DE10-Standard` ×4 (not yet integrated) = **13 physical boards** |
| **File Types** | `.bit` (Xilinx only) | `.bit` (**Xilinx** & **Lattice**) **and** `.bin` (**Shrike-lite**) — each validated by its own strict rules |
| **Programming Methods** | 1 hardcoded `openFPGALoader -b pynq_z2` | **3 separate adapters**: Xilinx JTAG, Lattice JTAG (+ `ispClock`), and Shrike USB-serial → MicroPython → SPI0 |
| **Starting the System** | Manual commands | **One-click Desktop icon** or typing `fpga-nexus start` (starts server + gateway together) |
| **Seeing Logs** | Had to switch to *My Jobs* tab | **Live Programming Log & Hardware Verification** appear **instantly** inside the *Upload & Program* tab |
| **Toolchains** | `~/opt/openxc7` only | **3 isolated folders** outside the repo: `~/opt/openxc7`, `~/opt/ecp5`, `~/opt/shrike` |

\* *Shrike-lite software and mocked tests are complete, but physical USB verification is still waiting on the board enumerating on Linux.*

---

## 3. The 3 Board Families Explained Simply

### A. Xilinx PYNQ-Z2 (`pynq_z2`) — **Verified Working (×1 physical board)**
- **What's inside:** A Xilinx `XC7Z020` chip.
- **How we flash it:** Directly over **FTDI USB-JTAG** (`JP4` jumper set to JTAG) using `openFPGALoader -b pynq_z2`. No SD card, no Linux on the board, and no SSH needed!
- **File type:** Xilinx `.bit` file.
- **Shared factory serial note:** PYNQ-Z2 boards ship with factory serial `1234-tul`. Confirmed lab inventory is **1** physical PYNQ-Z2 (historical `pynq_z2_slot2`/`slot3` DB rows are not extra boards), and `usb_path` pinning prevents collisions if multiple units are ever attached.

### B. Lattice ECP5-5G Versa (`lattice_ecp5_versa_01`) — **Verified Working (×4 boards)**
- **What's inside:** A Lattice `LFE5UM5G-45F` chip (`IDCODE 0x81112043`).
- **How we flash it:** Directly over **FTDI USB-JTAG** using `openFPGALoader -c ft2232`.
- **File type:** Lattice ECP5 `.bit` file (completely different structure from Xilinx `.bit` — so it has its **own validator**).
- **Two tricky problems we solved:**
  1. **Shared USB ID (`0403:6010`):** PYNQ-Z2 and Lattice share the exact same USB chip ID (`0403:6010`). Our detector reads the **vendor and model name** (`Xilinx / TUL` vs `FTDI / Lattice_ECP5_5G_VERSA_Board`) so they can **never** get mixed up! Each Lattice board also has its own unique serial (`FT1V73S6`, `FT1V74X3`, `FT1V75NK`, `FT1V7448`).
  2. **Factory `J50` jumper (`ispClock`):** By default, Lattice boards put a tiny clock chip (`ispClock 5406D`, ID `0x00191043`) in the same JTAG chain as the FPGA. Telling `openFPGALoader` about `--misc-device 0x00191043,8,ispclock --index-chain 0` makes all 4 boards work right out of the box!
- **Verified demo:** Countdown `10 → 0` on the segment display, then fast chasing LEDs across `D25–D29` (saved at [versa_countdown.bit](file:///home/sahiln/fpga-nexus/docs/versa_countdown.bit)).

### C. Vicharak Shrike-lite v1.0 (`vicharak_shrike_lite_01`) — **Code Ready, Waiting on Physical USB**
- **What's inside:** Two chips side by side — a Raspberry Pi **`RP2040` microcontroller** + a Renesas **`SLG47910V` ForgeFPGA** (1,120 LUTs).
- **Why it's totally different:** There is **no USB-JTAG chip** on Shrike-lite! Instead, your PC talks to the `RP2040` over a normal **USB serial port** (`/dev/ttyACM*`), and the `RP2040` flashes the FPGA over internal wires (**SPI0**).
- **File type:** Exact **46,408-byte** `.bin` file (checked for 1,280 leading zero bytes, sync word `0xAA22FF11`, and footer bytes).
- **Why we chose MicroPython + `mpremote` instead of `shrike-ctl.uf2`:** The simpler `shrike-ctl` firmware only sends 64-byte chunks — and `46,408 ÷ 64` leaves **8 leftover bytes** that get dropped, with no error or success reply! MicroPython + `mpremote` sends the whole file cleanly and prints `SHRIKE_FLASH_OK` only when flashing truly finishes.
- **Current status:** Everything in software is built and tested with mocks (`6/6` pass), and the official blink file is ready at [led_blink.bin](file:///home/sahiln/fpga-nexus/projects/shrike_lite_blink/led_blink.bin). **Next step:** get Linux to detect the Shrike-lite over USB (check data-capable USB-C cable / direct PC port / `BOOTSEL`), flash MicroPython UF2, and run the real hardware test.

### D. Intel DE10-Standard (`intel_de10_standard`) — **Planned Placeholder (Disabled)**
- Stored in [common/boards.py](file:///home/sahiln/fpga-nexus/common/boards.py) with `enabled=False`. It cannot be selected or flashed yet; it just proves the design can easily grow to a fourth chip vendor later.

---

## 4. The 8 Layers in Plain Words

Think of the whole project like a neat **8-floor building**:

1. **Floor 1 — People, Launcher & Tools:** Students in browsers, Admins in browsers, command-line script users, and the new **`fpga-nexus` one-click launcher** (`scripts/fpga-nexus`) that turns the whole system on or off in one step.
2. **Floor 2 — Website (`web/`):** The clean Arctic White UI. Two separate worlds live inside it: the **User Portal** (6 screens, including instant live logs inside *Upload & Program*) and the **Admin Portal** (9 screens, showing real diagnostics).
3. **Floor 3 — Central Server (`server/`):** The brain. It checks logins, enforces rules, accepts `.bit` and `.bin` uploads, and holds open the secure **WebSocket** pipe where gateways check in.
4. **Floor 4 — Storage & Keys (`data/server/`):**
   - `central.db` — the main notebook (locked owner-only `0600`).
   - `project_artifacts/` — your **permanent** shelf of `.bit`/`.bin` files (never auto-deleted!).
   - `bitstreams/` — a **temporary** pickup tray for active jobs (auto-cleans after 7 days / 2 GiB).
   - `tls/` — HTTPS encryption certificate and private key (currently local dev cert, expires **Jan 21, 2027**).
5. **Floor 5 — Shared Rulebooks (`common/`):** Code reused by both Server and Gateway — password security, board guest list (`boards.py`), the **3-format file inspector** (`bitstream.py`), and the WebSocket helper (`ws.py`).
6. **Floor 6 — Gateway Agent (`gateway/`):** Runs on the Ubuntu PC touching the cables. **Opens zero incoming network ports** — it dials *out* to the server, keeps one waiting line (FIFO) per board, locks each board with double locks so jobs never collide, picks the right programming adapter, and streams live logs back.
7. **Floor 7 — Isolated Toolchains (`~/opt/`):** Kept **outside the repo** and **separate from each other**:
   - `~/opt/openxc7/` (Xilinx — untouched)
   - `~/opt/ecp5/` (Lattice — Yosys, `nextpnr-ecp5`, `ecppack`)
   - `~/opt/shrike/` (Shrike-lite — `mpremote 1.29.0` + MicroPython `.uf2`)
   > **Watch out!** Never add `~/opt/ecp5/bin` to your system `PATH` — it contains its own `lsusb` program whose output format breaks hardware detection! Always call those tools by full path.
8. **Floor 8 — Real Hardware & Future Templates:** Your physical PYNQ-Z2, Lattice ECP5-5G Versa, and Shrike-lite boards, plus uninstalled `systemd` service templates in `deploy/` for future 24/7 lab deployment.

---

## 5. How Your File Travels From Laptop to Blinking LED

1. Start the platform with the **Desktop icon** (or `fpga-nexus start`).
2. The Gateway scans USB ports and reports only **real, working** boards to the server.
3. You log in at `https://10.240.158.21:8443`, open **Explore Boards**, and **Reserve** a board.
4. You upload your `.bit` (PYNQ/Lattice) or `.bin` (Shrike-lite) **once** in **My Projects**.
5. The server checks the file's *actual contents* (not just its name!), saves it permanently, and gives it a fingerprint (`SHA-256`).
6. In **Upload & Program**, pick the board + file and click **Program**. The live **Programming Log** box wakes up immediately.
7. The server copies the file to the temporary staging tray and pings the Gateway over WebSocket.
8. The Gateway safely downloads the file, double-checks its `SHA-256` fingerprint, and waits for its turn in that board's queue.
9. The right adapter flashes the board (without running any shell command strings!).
10. Live output streams straight back to your **Upload & Program** screen. You check the real LEDs, click Pass/Fail, and **Release** the board.

---

## 6. How We Keep Things Safe (Plain English)

- **No password leaks:** Passwords are scrambled with slow `scrypt`. Even guessing a fake username takes the same time so attackers can't tell which accounts exist.
- **No wrong-board flashing:**
  - Server checks file *contents*, not just `.bit` or `.bin` extension.
  - Shared `0403:6010` boards are separated by vendor/model strings.
  - Identical PYNQ boards sharing `1234-tul` are pinned by exact USB socket (`usb_path`). If unclear, the gateway **stops safely** instead of guessing.
- **No two people flashing at once:** 3 locks work together — (1) one active reservation per board in SQLite, (2) one FIFO waiting line per board, (3) Python thread lock + Linux OS `flock`.
- **No command-injection attacks:** Every hardware tool runs as a fixed argument list (`shell=False`) with strict regex checks on USB numbers, serials, and `/dev/ttyACM*` ports.
- **No hanging forever:** If a programmer freezes, it is killed cleanly after `120 s` (JTAG) or `60 s` (Shrike).
- **No open firewall holes on the gateway PC:** The gateway only dials *out* over encrypted HTTPS/WSS.
- **Owner-only secret files:** Databases and `gateway.token` use Linux mode `0600` (only your user can read them).

---

## 7. Quick Cheat Sheet for Questions (Viva / Demo)

| Question | Short Simple Answer |
|---|---|
| **Why don't we SSH into the boards?** | Direct USB-JTAG (or USB-CDC for Shrike) needs no SD card, no Linux on the board, and no board passwords/SSH keys — simpler, safer, and works for bare FPGA boards like Lattice. |
| **Where does synthesis happen?** | On the user's own PC (Vivado/openXC7, OSS CAD Suite, or Renesas ForgeFPGA Workshop). The gateway only validates and programs already-built files. |
| **How do you tell PYNQ-Z2, Lattice ECP5, and iCE40UP5K-MDP apart when all say `0403:6010`?** | First by USB vendor/model string (`Xilinx/TUL` vs `FTDI/Lattice` vs `FTDI/Dual RS232-HS`), then by unique serial (ECP5 `FT1V73S6`–`FT1V7448`, MDP `MDP01SPI`/`MDP02RGB`/`MDP03DSP`) or physical USB socket (`usb_path` for shared factory serials like PYNQ's `1234-tul`). |
| **Why did the 3 new Lattice boards fail at first?** | Factory-default `J50` jumpers put an `ispClock 5406D` chip (`0x00191043`) on the JTAG chain. Adding `--misc-device 0x00191043,8,ispclock --index-chain 0` fixed all 4 cleanly. |
| **Why is Shrike-lite different?** | No JTAG! It uses an `RP2040` microcontroller that flashes the `SLG47910V` FPGA over internal SPI0, using a fixed `46,408`-byte `.bin` via MicroPython + `mpremote`. |
| **What happens if a board is unplugged?** | It shows **Offline** and blocks reservations — FPGA Nexus never pretends a missing board is ready. |
| **Why keep toolchains under `~/opt/`?** | Keeps Xilinx (`openxc7`), Lattice (`ecp5`), and Shrike (`shrike`) completely separate so installing one can never break another. |

---

## 8. Plain-English Glossary

- **FPGA:** A chip whose internal wiring can be rebuilt electronically by loading a file.
- **Bitstream (`.bit` / `.bin`):** The compiled blueprint file that tells the FPGA how to wire itself up.
- **SRAM mode:** Fast, temporary programming (~1–5 seconds) — clears when power turns off. (Used on all 3 boards so we never accidentally overwrite flash.)
- **JTAG / USB-JTAG:** A standard hardware cable/port used to load designs into FPGAs (`PYNQ-Z2`, `Lattice`).
- **USB-CDC:** A standard USB serial port (`/dev/ttyACM0`) — how the PC talks to Shrike-lite's `RP2040`.
- **IDCODE:** A built-in chip ID number returned over JTAG (e.g. `0x81112043` = `LFE5UM5G-45`).
- **`ispClock`:** A helper clock chip on the Lattice board's JTAG chain when `J50` is at factory default.
- **`RP2040` / `mpremote`:** The microcontroller chip on Shrike-lite, and the tool that talks to its MicroPython software over USB.
- **Gateway Agent:** The program running on the PC plugged into the physical boards.
- **WebSocket (`wss://`):** An always-open encrypted line letting the server push jobs instantly to the gateway.
- **`SHA-256`:** A unique 64-character fingerprint of a file. Change 1 tiny bit and the fingerprint changes completely.
- **FIFO:** First-In, First-Out — a fair waiting line.
- **`flock`:** A Linux lock ensuring two programs cannot touch the same board at the same time.
- **`0600` / `0700`:** Linux permissions meaning "only the file owner can touch this."
- **`PATH`:** The list of folders Linux searches when you type a command (why `~/opt/ecp5/bin` must stay off it!).

---

## 9. Honest Status: Verified vs Still Pending

### Verified Working
- **One-click launcher** (`fpga-nexus` CLI + Desktop icon) starts/stops/checks server + gateway together.
- **Live Upload & Program logs + Hardware Verification** panel works inside the *Upload & Program* tab.
- **PYNQ-Z2 (`×1`)** and all **4** Lattice ECP5-5G Versa boards verified on physical hardware; physical LED0 blink confirmed (historical `pynq_z2_slot2`/`slot3` DB rows are not extra physical boards).
- **Lattice ECP5-5G Versa (`×4`)** all detected simultaneously with factory `J50` jumpers; blink + `10 → 0` countdown & 8-LED chase physically verified.
- **Multi-board isolation:** Validator registry, modular 3-adapter programmer, `.bit`/`.bin` uploads, and shared `0403:6010` disambiguation implemented.
- **Shrike-lite software layer:** `mpremote 1.29.0` installed in `~/opt/shrike/venv/`, MicroPython UF2 staged, official blink `.bin` validated, `6/6` mocked tests passing.

### Still Pending
- **Shrike-lite physical test (M17-F):** Board has not yet enumerated on Linux USB (check data-capable USB-C cable / direct PC port / `BOOTSEL`).
- **Full regression suite (M17-G):** Run the complete `unittest` suite after M17 edits (plus update M17 report).
- **Pre-existing TLS test issue:** `test_step_e3a_tls_validation.py` needs an Authority Key Identifier added for Python 3.14/OpenSSL 3.5+ (unrelated to board integrations).
- **Production rollout items:** Institutional CA TLS certificate (current LAN dev cert expires `2027-01-21`) and installing `deploy/systemd/*.service` for 24/7 autostart.
