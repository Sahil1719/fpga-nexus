"""Generate docs/FPGA_Nexus_MultiBoard_Simple_Guide.pdf."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from docs.tools.pdf_builder import (  # noqa: E402
    BG_LIGHT,
    MUTED,
    NAVY,
    NAVY_MID,
    TEAL,
    WHITE,
    DocMeta,
    ReportBuilder,
    draw_arrow,
    draw_box,
)

BLUE_SOFT = (0.910, 0.949, 0.988)
BLUE_LINE = (0.090, 0.412, 0.667)
GREEN_SOFT = (0.902, 0.965, 0.941)
GREEN_LINE = (0.082, 0.588, 0.420)
AMBER_SOFT = (0.996, 0.961, 0.902)
AMBER_LINE = (0.706, 0.447, 0.035)
PURPLE_SOFT = (0.945, 0.933, 0.980)
PURPLE_LINE = (0.357, 0.294, 0.620)
TEAL_SOFT = (0.902, 0.969, 0.961)


def _lane(ctx, x: float, y: float, w: float, h: float, title: str, fill, stroke) -> None:
    ctx.save()
    ctx.set_source_rgb(*fill)
    ctx.rectangle(x, y, w, h)
    ctx.fill()
    ctx.set_source_rgb(*stroke)
    ctx.set_line_width(0.8)
    ctx.rectangle(x, y, w, h)
    ctx.stroke()
    ctx.set_source_rgb(*stroke)
    ctx.select_font_face("Sans", 0, 1)
    ctx.set_font_size(6.1)
    ctx.move_to(x + 6, y + 9.5)
    ctx.show_text(title)
    ctx.restore()


def draw_multiboard_architecture(ctx, x: float, y: float, w: float, h: float) -> None:
    """8-layer multi-board vector architecture block diagram (~503 pt wide)."""
    pad = 4.0
    lw = w - 2 * pad

    y1 = y + 3
    _lane(ctx, x + pad, y1, lw, 40, "LAYER 1 — USERS, LAUNCHER & CLI (Host PCs build .bit / .bin locally)", BG_LIGHT, MUTED)
    draw_box(ctx, x + 10, y1 + 13, 114, 22, "User Browser", "role: user (HTTPS)", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=4.9)
    draw_box(ctx, x + 132, y1 + 13, 114, 22, "Admin Browser", "role: admin (RBAC)", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=4.9)
    draw_box(ctx, x + 254, y1 + 13, 112, 22, "Host CLI", "host/client.py", fill=WHITE, stroke=GREEN_LINE, title_size=6.2, sub_size=4.9)
    draw_box(ctx, x + 374, y1 + 13, 119, 22, "fpga-nexus Launcher", "Desktop icon + CLI", fill=TEAL_SOFT, stroke=TEAL, title_size=6.1, sub_size=4.9)

    y2 = y1 + 48
    _lane(ctx, x + pad, y2, lw, 40, "LAYER 2 — ARCTIC WHITE WEBSITE (web/ · ?v=20261230.3 · Zero innerHTML)", BG_LIGHT, MUTED)
    draw_box(ctx, x + 10, y2 + 13, 114, 22, "index.html + CSS", "User & Admin shells", fill=WHITE, stroke=NAVY_MID, title_size=6.2, sub_size=4.9)
    draw_box(ctx, x + 132, y2 + 13, 114, 22, "api.js", "Bearer + SHA-256", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=4.9)
    draw_box(ctx, x + 254, y2 + 13, 114, 22, "app.js (User Portal)", "Instant live logs + HW", fill=WHITE, stroke=GREEN_LINE, title_size=6.1, sub_size=4.9)
    draw_box(ctx, x + 376, y2 + 13, 117, 22, "admin.js (Admin)", "9 views · JTAG / REPL", fill=WHITE, stroke=BLUE_LINE, title_size=6.1, sub_size=4.9)
    draw_arrow(ctx, x + 67, y1 + 43, x + 67, y2, BLUE_LINE)
    draw_arrow(ctx, x + 189, y1 + 43, x + 189, y2, BLUE_LINE)

    y3 = y2 + 48
    _lane(ctx, x + pad, y3, lw, 42, "LAYER 3 — CENTRAL SERVER (HTTPS TLS 1.2+ · 10.240.158.21:8443)", BLUE_SOFT, BLUE_LINE)
    draw_box(ctx, x + 10, y3 + 13, 114, 23, "server/main.py", "Pre-bind TLS + SIGHUP", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=4.9)
    draw_box(ctx, x + 132, y3 + 13, 114, 23, "server/app.py", ".bit/.bin + rate limits", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=4.9)
    draw_box(ctx, x + 254, y3 + 13, 114, 23, "/ws/gateway Hub", "RFC 6455 WSS (256 cap)", fill=WHITE, stroke=AMBER_LINE, title_size=6.1, sub_size=4.9)
    draw_box(ctx, x + 376, y3 + 13, 117, 23, "server/db.py", "scrypt, RBAC, quotas", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=4.9)
    draw_arrow(ctx, x + 189, y2 + 40, x + 189, y3, BLUE_LINE)

    y4 = y3 + 50
    _lane(ctx, x + pad, y4, lw * 0.56, 42, "LAYER 4 — STORAGE (data/server/)", BG_LIGHT, MUTED)
    draw_box(ctx, x + 10, y4 + 13, 74, 23, "central.db", "0600 · 14 tbls", fill=WHITE, stroke=NAVY_MID, title_size=5.6, sub_size=4.6)
    draw_box(ctx, x + 89, y4 + 13, 94, 23, "project_artifacts", "Perm .bit / .bin", fill=GREEN_SOFT, stroke=GREEN_LINE, title_size=5.5, sub_size=4.6)
    draw_box(ctx, x + 188, y4 + 13, 88, 23, "bitstreams + tls", "168h TTL / cert", fill=AMBER_SOFT, stroke=AMBER_LINE, title_size=5.5, sub_size=4.6)

    sx5 = x + pad + lw * 0.58
    _lane(ctx, sx5, y4, lw * 0.42, 42, "LAYER 5 — SHARED CORE (common/)", PURPLE_SOFT, PURPLE_LINE)
    draw_box(ctx, sx5 + 6, y4 + 13, 62, 23, "boards.py", "4 + 1 unint.", fill=WHITE, stroke=PURPLE_LINE, title_size=5.5, sub_size=4.5)
    draw_box(ctx, sx5 + 73, y4 + 13, 68, 23, "bitstream.py", "4 validators", fill=WHITE, stroke=PURPLE_LINE, title_size=5.4, sub_size=4.5)
    draw_box(ctx, sx5 + 146, y4 + 13, 58, 23, "sec + ws", "scrypt / WSS", fill=WHITE, stroke=PURPLE_LINE, title_size=5.5, sub_size=4.5)

    y5 = y4 + 50
    _lane(ctx, x + pad, y5, lw, 44, "LAYER 6 — OUTBOUND GATEWAY AGENT (Zero Inbound Ports · /usr/bin/python3)", GREEN_SOFT, GREEN_LINE)
    draw_box(ctx, x + 10, y5 + 14, 90, 24, "remote_client.py", "WSS + GET .bit/.bin", fill=WHITE, stroke=GREEN_LINE, title_size=5.8, sub_size=4.6)
    draw_box(ctx, x + 107, y5 + 14, 86, 24, "job_manager.py", "Per-board FIFO", fill=WHITE, stroke=GREEN_LINE, title_size=5.8, sub_size=4.6)
    draw_box(ctx, x + 200, y5 + 14, 96, 24, "programmer.py", "4 prog + flock", fill=WHITE, stroke=AMBER_LINE, title_size=5.8, sub_size=4.6)
    draw_box(ctx, x + 303, y5 + 14, 96, 24, "detector.py", "JTAG + /dev/ttyACM", fill=WHITE, stroke=AMBER_LINE, title_size=5.8, sub_size=4.6)
    draw_box(ctx, x + 406, y5 + 14, 87, 24, "inventory.py", "usb_path fail-closed", fill=WHITE, stroke=GREEN_LINE, title_size=5.8, sub_size=4.6)
    # Route WSS link around the left gap so it never crosses Layer 4 box labels
    ctx.save()
    ctx.set_source_rgb(*AMBER_LINE)
    ctx.set_line_width(1.1)
    ctx.set_dash([3.5, 2.5])
    ctx.move_to(x + pad, y3 + 24)
    ctx.line_to(x + 1, y3 + 24)
    ctx.line_to(x + 1, y5 + 24)
    ctx.stroke()
    ctx.restore()
    draw_arrow(ctx, x + 1, y5 + 24, x + 10, y5 + 24, AMBER_LINE, dashed=True)

    y6 = y5 + 52
    _lane(ctx, x + pad, y6, lw, 38, "LAYER 7 — ISOLATED TOOLCHAINS (Outside Repo: ~/opt/* — Never Mixed)", TEAL_SOFT, TEAL)
    draw_box(ctx, x + 10, y6 + 12, 152, 21, "~/opt/openxc7 (Xilinx)", "Untouched · system openFPGALoader", fill=WHITE, stroke=TEAL, title_size=5.7, sub_size=4.5)
    draw_box(ctx, x + 172, y6 + 12, 156, 21, "~/opt/ecp5 (OSS CAD)", "2026-12-26 · keep OFF PATH", fill=WHITE, stroke=TEAL, title_size=5.7, sub_size=4.5)
    draw_box(ctx, x + 338, y6 + 12, 155, 21, "~/opt/shrike (mpremote)", "venv 1.29 + MicroPython UF2", fill=WHITE, stroke=TEAL, title_size=5.7, sub_size=4.5)

    y7 = y6 + 46
    _lane(ctx, x + pad, y7, lw, 42, "LAYER 8 — PHYSICAL HARDWARE FLEET (13 Physical Boards · 5 Families)", AMBER_SOFT, AMBER_LINE)
    draw_box(ctx, x + 10, y7 + 13, 88, 23, "PYNQ-Z2 (×1)", "XC7Z020 · VERIFIED", fill=GREEN_SOFT, stroke=GREEN_LINE, title_size=5.6, sub_size=4.4)
    draw_box(ctx, x + 104, y7 + 13, 102, 23, "ECP5-5G Versa (×4)", "ispClock · VERIFIED", fill=GREEN_SOFT, stroke=GREEN_LINE, title_size=5.5, sub_size=4.4)
    draw_box(ctx, x + 212, y7 + 13, 88, 23, "Shrike-lite (×1)", "RP2040 · AWAIT USB", fill=AMBER_SOFT, stroke=AMBER_LINE, title_size=5.5, sub_size=4.4)
    draw_box(ctx, x + 306, y7 + 13, 98, 23, "iCE40-MDP (×3)", "MDP01 dis · 02/03 OK", fill=GREEN_SOFT, stroke=GREEN_LINE, title_size=5.5, sub_size=4.4)
    draw_box(ctx, x + 410, y7 + 13, 83, 23, "DE10-Std (×4)", "Not integrated", fill=WHITE, stroke=MUTED, title_size=5.5, sub_size=4.4)


def draw_bitstream_travel(ctx, x: float, y: float, w: float, h: float) -> None:
    """Clean top-to-bottom bitstream travel ladder with right-side return lane."""
    steps = [
        ("1. Host PC", "Build .bit or .bin locally", BLUE_LINE),
        ("2. Browser", "SHA-256 fingerprint + HTTPS upload", BLUE_LINE),
        ("3. Validator", "Check real bytes (not just extension)", PURPLE_LINE),
        ("4. Project Shelf", "Saved permanently (0700, no TTL)", GREEN_LINE),
        ("5. Staging Tray", "Copy on Program + instant live logs", AMBER_LINE),
        ("6. WSS + HTTPS", "Dispatch ticket, safe GET bitstream", BLUE_LINE),
        ("7. Queue + Locks", "FIFO line + thread lock + flock", TEAL),
        ("8. Adapter", "shell=False · JTAG or mpremote", AMBER_LINE),
        ("9. FPGA Chip", "SRAM load -> LEDs / 14-seg output", GREEN_LINE),
    ]
    bw = 300
    bh = 19
    gap = 6
    bx = x + 46
    for i, (t, s, c) in enumerate(steps):
        by = y + 6 + i * (bh + gap)
        draw_box(ctx, bx, by, bw, bh, f"{t}  —  {s}", "", fill=WHITE, stroke=c, title_size=6.3)
        if i < len(steps) - 1:
            draw_arrow(ctx, bx + bw / 2, by + bh, bx + bw / 2, by + bh + gap, c)

    # Left downward label arrow
    draw_arrow(ctx, x + 24, y + 14, x + 24, y + 6 + 8 * (bh + gap) + bh - 4, BLUE_LINE)
    ctx.save()
    ctx.set_source_rgb(*BLUE_LINE)
    ctx.select_font_face("Sans", 0, 1)
    ctx.set_font_size(6.0)
    ctx.translate(x + 15, y + 135)
    ctx.rotate(-1.5708)
    ctx.show_text("BITSTREAM DOWN")
    ctx.restore()

    # Right upward log return lane
    rx = bx + bw + 32
    y_bot = y + 6 + 8 * (bh + gap) + 10
    y_top = y + 6 + 1 * (bh + gap) + 10
    draw_arrow(ctx, rx, y_bot, rx, y_top, GREEN_LINE, dashed=True)
    ctx.save()
    ctx.set_source_rgb(*GREEN_LINE)
    ctx.select_font_face("Sans", 0, 1)
    ctx.set_font_size(6.0)
    ctx.translate(rx + 14, y + 150)
    ctx.rotate(-1.5708)
    ctx.show_text("LIVE LOGS + DONE UP")
    ctx.restore()

    # Side note box
    draw_box(ctx, rx + 26, y + 62, 102, 86, "Return Path", "Exit code, logs &\nPass/Fail confirm\nstream straight to\nUpload & Program\nvia WSS + 2s poll", fill=GREEN_SOFT, stroke=GREEN_LINE, title_size=6.5, sub_size=5.4)


def build_report() -> Path:
    out_path = REPO_ROOT / "docs" / "FPGA_Nexus_MultiBoard_Simple_Guide.pdf"
    meta = DocMeta(
        project="FPGA Nexus",
        report_title="Multi-Board Simple Plain-English Guide",
        subtitle="Easy Walkthrough of PYNQ-Z2, Lattice ECP5-5G Versa, Vicharak Shrike-lite & Bitstream Travel",
        milestone_label="Simple Guide v2",
        document_id="FNX-SIMPLE-V2",
        version="2.0",
        date_str="2026-12-28",
        status_label="UPDATED (M16 Done · M17-F Pending)",
        target_board="PYNQ-Z2 · ECP5-5G Versa · Shrike-lite",
        extra_meta=[
            ("Physical Fleet", "13 boards: 1 PYNQ, 4 ECP5, 1 Shrike, 3 MDP, 4 DE10"),
            ("M17 / DE10 Status", "Shrike awaiting USB; DE10 not yet integrated"),
            ("Companion HTML", "architecture-block-diagram-multiboard.html"),
            ("Animated Video", "bitstream-journey-animation.html"),
            ("Live Local URL", "https://10.240.158.21:8443 (via fpga-nexus launcher)"),
        ],
        cover_summary=(
            "This easy-to-read companion guide explains the multi-board FPGA Nexus platform in everyday "
            "language — no confusing jargon without a simple explanation. It covers the confirmed physical "
            "inventory of 13 boards across 5 families (1× PYNQ-Z2, 4× ECP5-5G Versa, 1× Shrike-lite, "
            "3× iCE40UP5K-MDP, and 4× DE10-Standard not yet integrated; historical pynq_z2_slot2/slot3 DB "
            "rows excluded), the 8 system layers, the top-to-bottom bitstream journey, safety protections, "
            "likely viva questions, a plain-English glossary, and what is verified versus pending."
        ),
        cover_highlights=[
            ("Board Families", "5 Families", "13 TOTAL"),
            ("PYNQ / ECP5 / MDP", "1 + 4 + 3", "VERIFIED"),
            ("Shrike-lite", "1 (M17-F)", "PENDING"),
            ("DE10-Standard", "4 Boards", "UNINT."),
        ],
    )

    rb = ReportBuilder(meta)

    # ── SECTION 01 ──
    rb.h1("FPGA Nexus in One Minute", "01")
    rb.p(
        "Think of FPGA Nexus like a **trusted lab assistant** for real physical FPGA boards. Instead of "
        "carrying cables around or SSH-ing into Linux SD cards, students open a website, reserve a real "
        "plugged-in board, upload their compiled design file once, click **Program**, and watch the live "
        "result come back to their screen."
    )
    rb.bullets([
        "Your own laptop compiles the `.bit` or `.bin` file — the Gateway PC **never** runs synthesis.",
        "The website **never fakes** availability: a board shows Ready only when its gateway is alive and Linux detects the real hardware.",
        "Every board is programmed safely in **volatile SRAM mode**, so designs clear cleanly on power-off.",
    ])

    rb.h2("What Changed Since the Earlier PYNQ-Only Architecture?")
    rb.table(
        ["Area", "Earlier (PYNQ-only)", "Now (Multi-Board v2)"],
        [
            ["Supported Boards", "1 family (`PYNQ-Z2`)", "13 physical boards / 5 families (1× PYNQ, 4× ECP5, 1× Shrike*, 3× MDP, 4× DE10 unintegrated)"],
            ["File Formats", "`.bit` (Xilinx only)", "`.bit` (Xilinx & Lattice) AND `.bin` (Shrike-lite), each with its own validator"],
            ["Flash Method", "1 hardcoded `openFPGALoader -b pynq_z2`", "4 programming adapters (Xilinx, ECP5 + `ispClock`, Shrike `mpremote`, iCE40 `iceprog -S`)"],
            ["Starting Services", "Manual terminal commands", "One-click Desktop icon or `fpga-nexus start` (server + gateway together)"],
            ["Live Logs", "Switch to My Jobs tab", "Instant **Programming Log & Hardware Verification** inside Upload & Program"],
            ["Toolchains", "`~/opt/openxc7` only", "3 isolated folders: `~/opt/openxc7`, `~/opt/ecp5`, `~/opt/shrike`"],
        ],
        col_ratios=[0.20, 0.30, 0.50],
        font_size=7.0,
    )

    # ── SECTION 02 ──
    rb.page_break()
    rb.h1("The 8-Layer Multi-Board Block Diagram", "02")
    rb.diagram(
        368,
        draw_multiboard_architecture,
        "Figure 1: Complete 8-layer multi-board FPGA Nexus architecture (interactive version: docs/architecture-block-diagram-multiboard.html).",
    )
    rb.p(
        "Each floor has one clear job: Floor 1 is people and the one-click launcher; Floor 2 is the Arctic White "
        "website; Floor 3 is the Central Server brain; Floor 4 holds locked storage files; Floor 5 holds shared "
        "safety rulebooks; Floor 6 is the outbound-only Gateway Agent touching USB cables; Floor 7 keeps the three "
        "toolchains completely separate; and Floor 8 holds the real hardware fleet plus future templates."
    )

    # ── SECTION 03 ──
    rb.h1("The 3 Board Families Explained Simply", "03")
    rb.table(
        ["Board Family", "Chip & File", "How We Flash It", "Tricky Problem Solved / Status"],
        [
            [
                "Xilinx PYNQ-Z2 (`pynq_z2`)",
                "`XC7Z020`\n`.bit` (~3.9 MiB)",
                "FTDI USB-JTAG (`JP4=JTAG`)\n`openFPGALoader -b pynq_z2`",
                "Factory serial `1234-tul` can collide across multiple units; `usb_path` pinning supported. Historical `pynq_z2_slot2`/`slot3` DB rows are not extra boards.\n**Status: VERIFIED (×1).**",
            ],
            [
                "Lattice ECP5-5G Versa\n(`lattice_ecp5_versa_01`)",
                "`LFE5UM5G-45F`\n`.bit` (1.0 MiB)",
                "FTDI USB-JTAG\n`openFPGALoader -c ft2232`\n+ `--misc-device ispclock`",
                "Shares `0403:6010` with PYNQ — separated by FTDI/Lattice strings + unique serials (`FT1V73S6`–`FT1V7448`). Handles factory `J50` `ispClock`.\n**Status: VERIFIED (×4).**",
            ],
            [
                "Vicharak Shrike-lite v1.0\n(`vicharak_shrike_lite_01`)",
                "`RP2040` + `SLG47910V`\n`.bin` (exact 46,408 B)",
                "No JTAG! USB-CDC (`/dev/ttyACM*`) -> `mpremote` -> `shrike.flash()` over internal SPI0",
                "Skipped `shrike-ctl.uf2` because it drops 8 trailing bytes (`46408 % 64 = 8`) with no ACK. Uses MicroPython + `SHRIKE_FLASH_OK`.\n**Status: Code ready; awaiting USB.**",
            ],
            [
                "Intel DE10-Standard\n(`intel_de10_standard`)",
                "`5CSXFC6D6F31C6`\n`.sof` / `.rbf`",
                "Planned (`quartus_pgm`)",
                "4 lab boards — **NOT YET INTEGRATED** (`enabled=False`). See `ARCHITECTURE_BLOCK_DIAGRAM.md` for `iCE40UP5K-MDP` (×3) details.",
            ],
        ],
        col_ratios=[0.22, 0.18, 0.25, 0.35],
        font_size=6.8,
    )
    rb.callout(
        "WARNING",
        "Important Toolchain Rule — Why ~/opt/ecp5/bin Stays Off PATH",
        "The OSS CAD Suite inside `~/opt/ecp5/bin/` ships its own short `lsusb` script that changes the text format "
        "of USB listings. Keeping it off your system `PATH` guarantees `gateway.agent` always calls `/usr/bin/lsusb`. "
        "Likewise, always run FPGA Nexus with `/usr/bin/python3` (not the openXC7 venv).",
    )

    # ── SECTION 04 ──
    rb.h1("How a Bitstream Travels Top to Bottom", "04")
    rb.diagram(
        242,
        draw_bitstream_travel,
        "Figure 2: Bitstream travel from user laptop down to physical FPGA silicon, with live logs returning up the right lane (animated HTML: docs/bitstream-journey-animation.html).",
    )
    rb.bullets([
        "**Upload once:** Your file is checked for real internal structure (not just `.bit` or `.bin` extension) and stored forever in `project_artifacts/`.",
        "**Instant feedback:** Clicking **Program** immediately wakes up the live log box inside Upload & Program and polls every 2 seconds.",
        "**Fair & locked:** A per-board FIFO waiting line + Python thread lock + Linux `flock` ensure two jobs can never touch the same board at once.",
    ])

    # ── SECTION 05 ──
    rb.h1("Safety Protections in Plain Words", "05")
    rb.table(
        ["Protection", "Simple Explanation"],
        [
            ["Password scrambling", "`scrypt` slows down guessing; unknown usernames take the same time so attackers cannot probe accounts."],
            ["Content checking", "Server checks actual bytes: Xilinx sync word, Lattice `0xBDB3` + `0x81112043` + `0x5E000000`, or Shrike exact `46,408 B` + footer."],
            ["No wrong-board flash", "Shared `0403:6010` USB IDs are separated by vendor/model names, unique serials, or exact physical USB socket (`usb_path`). Ambiguous mappings stop safely."],
            ["No command injection", "Every tool (`openFPGALoader`, `mpremote`) runs as a fixed list of arguments with `shell=False` and strict regex validation."],
            ["No hanging forever", "A frozen flash is killed cleanly after `120 s` (JTAG) or `60 s` (Shrike), releasing all locks."],
            ["Zero gateway ports", "The Gateway PC only dials **out** over encrypted HTTPS/WSS — no incoming firewall ports opened."],
            ["Owner-only files", "Databases (`central.db`, `gateway.db`) and `gateway.token` are locked to Linux mode `0600`."],
        ],
        col_ratios=[0.24, 0.76],
        font_size=7.0,
    )

    # ── SECTION 06 ──
    rb.h1("Viva / Demo Q&A Cheat Sheet", "06")
    rb.table(
        ["Likely Question", "Short, Clear Answer"],
        [
            ["Why don't users SSH into boards?", "Direct USB-JTAG (or USB-CDC on Shrike) needs no SD card, no Linux on the board, and no SSH keys — simpler, safer, and works on bare FPGAs like Lattice."],
            ["Where does synthesis happen?", "Always on the user's laptop (Vivado/openXC7, OSS CAD Suite, or Renesas ForgeFPGA Workshop). The gateway only validates and flashes."],
            ["How do PYNQ, Lattice ECP5, and MDP stay separate?", "All share `0403:6010`. First we match vendor/model (`Xilinx/TUL`, `FTDI/Lattice`, `FTDI/Dual RS232-HS`), then unique serial (ECP5 `FT1V73S6`–`FT1V7448`, MDP `MDP01SPI`/`02RGB`/`03DSP`) or `usb_path` (shared `1234-tul`)."],
            ["Why did the 3 new Lattice boards fail at first?", "Factory `J50` jumpers put `ispClock 5406D` (`0x00191043`) on the JTAG chain. Adding `--misc-device 0x00191043,8,ispclock --index-chain 0` fixed all 4 cleanly."],
            ["Why is Shrike-lite different?", "No JTAG chip! Its `RP2040` flashes the `SLG47910V` over internal SPI0 using a `46,408`-byte `.bin` sent via MicroPython + `mpremote`."],
            ["What if a board is unplugged?", "It turns **Offline** and blocks reservations — FPGA Nexus never pretends a missing board is ready."],
        ],
        col_ratios=[0.32, 0.68],
        font_size=6.9,
    )

    # ── SECTION 07 ──
    rb.h1("Plain-English Glossary & Honest Status", "07")
    rb.table(
        ["Term", "Simple Meaning"],
        [
            ["FPGA", "A chip whose internal logic wiring can be rebuilt electronically by loading a design file."],
            ["Bitstream (`.bit` / `.bin`)", "The compiled blueprint telling the FPGA how to wire itself up."],
            ["SRAM mode", "Fast, temporary programming (1–5 s) that resets when power turns off."],
            ["JTAG / USB-CDC", "JTAG is the FPGA programming port (PYNQ/Lattice). USB-CDC is a USB serial port (`/dev/ttyACM*`, Shrike-lite)."],
            ["IDCODE / `ispClock`", "IDCODE is a chip's JTAG ID (e.g. `0x81112043`). `ispClock` is the clock chip on Lattice's factory `J50` chain."],
            ["`RP2040` / `mpremote`", "Microcontroller on Shrike-lite and the tool that sends files to its MicroPython firmware."],
            ["`SHA-256`", "A unique 64-character fingerprint of a file — changing even 1 bit changes the whole string."],
            ["FIFO / `flock`", "FIFO = fair waiting line. `flock` = Linux lock stopping two programs from flashing one board at once."],
            ["`0600` / `0700`", "Linux permissions meaning only the owner can access the file or folder."],
        ],
        col_ratios=[0.26, 0.74],
        font_size=6.9,
    )

    rb.h2("Honest Status: Verified vs Still Pending")
    rb.table(
        ["Item", "Status", "Detail"],
        [
            ["One-click `fpga-nexus` launcher + Desktop icon", "VERIFIED", "Starts/stops/checks server + gateway together cleanly"],
            ["Live logs inside Upload & Program", "VERIFIED", "Instant panel + 2 s polling + Hardware Verification buttons"],
            ["PYNQ-Z2 (×1) + Lattice ECP5-5G Versa (×4)", "VERIFIED", "All 5 physical boards verified; blink & countdown/chase confirmed (slot2/slot3 DB rows excluded)"],
            ["iCE40UP5K-MDP Rev D (×3)", "VERIFIED", "MDP02RGB/MDP03DSP app-verified; MDP01SPI disabled (M23 manual U37 Flash test passed)"],
            ["DE10-Standard (×4)", "PENDING", "Not yet integrated (`enabled=False`) — total physical fleet is 13 boards across 5 families"],
            ["Shrike-lite software & mocked tests", "READY", "`mpremote 1.29.0`, UF2 staged, blink `.bin` validated, 6/6 tests pass"],
            ["Shrike-lite physical USB test (M17-F)", "PENDING", "Board not enumerating on Linux USB yet (check data USB-C cable / port)"],
            ["Full post-M17 regression suite (M17-G)", "PENDING", "Re-run full `unittest` suite + write M17 report after M17-F"],
            ["`test_step_e3a_tls_validation.py`", "PRE-EXISTING", "Needs AKI on synthetic cert for Python 3.14 / OpenSSL 3.5+"],
            ["Production rollout", "PENDING", "Institutional CA cert (dev cert exp 2027-01-21) + install systemd units"],
        ],
        col_ratios=[0.35, 0.14, 0.51],
        status_col=1,
        font_size=6.8,
    )

    pages = rb.render(str(out_path))
    print(f"Generated {out_path} ({pages} pages, {out_path.stat().st_size // 1024} KB)")
    return out_path


if __name__ == "__main__":
    build_report()
