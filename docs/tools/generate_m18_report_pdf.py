"""Generate docs/FPGA_Nexus_M18_Lattice_iCE40UP5K_MDP_Report.pdf."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from docs.tools.pdf_builder import (  # noqa: E402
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


def draw_mdp_architecture(ctx, x: float, y: float, w: float, h: float) -> None:
    """Vector diagram of the iCE40UP5K MDP volatile CRAM path and U1/U3 split."""
    row1_y = y + 8
    bh = 34
    bw = 86
    gap = 14
    sx = x + 10
    steps = [
        ("Verilog RTL", "U3 / U1 design", BLUE_LINE),
        ("Yosys 0.72", "synth_ice40", BLUE_LINE),
        ("nextpnr-ice40", "up5k / uwg30", BLUE_LINE),
        ("icepack", "104,090 B .bin", TEAL),
        ("iceprog -S", "Volatile CRAM", GREEN_LINE),
    ]
    for i, (t, s, c) in enumerate(steps):
        bx = sx + i * (bw + gap)
        draw_box(ctx, bx, row1_y, bw, bh, t, s, fill=WHITE, stroke=c, title_size=7.0, sub_size=5.6)
        if i < len(steps) - 1:
            draw_arrow(ctx, bx + bw, row1_y + bh / 2, bx + bw + gap, row1_y + bh / 2, c)

    row2_y = row1_y + 52
    ctx.save()
    ctx.set_source_rgb(*AMBER_SOFT)
    ctx.rectangle(x + 8, row2_y, w - 16, 64)
    ctx.fill()
    ctx.set_source_rgb(*AMBER_LINE)
    ctx.set_line_width(0.9)
    ctx.rectangle(x + 8, row2_y, w - 16, 64)
    ctx.stroke()
    ctx.set_source_rgb(*AMBER_LINE)
    ctx.select_font_face("Sans", 0, 1)
    ctx.set_font_size(6.5)
    ctx.move_to(x + 15, row2_y + 11)
    ctx.show_text("PACTRON iCE40UP5K-MDP-EVN REV D  (J19 HORIZONTAL, J28 OPEN -> U37 FLASH ISOLATED)")
    ctx.restore()

    draw_box(ctx, x + 16, row2_y + 23, 134, 28, "FTDI FT2232H Ch. A", "0403:6010 (no iSerial)", fill=WHITE, stroke=BLUE_LINE, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 178, row2_y + 23, 98, 28, "SW5 SPI Mux", "DG409 U41/U42", fill=WHITE, stroke=AMBER_LINE, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 324, row2_y + 19, 174, 18, "U3: D7/D2 & D13 (J26 3-4)", "Sensor / RGB", fill=GREEN_SOFT, stroke=GREEN_LINE, title_size=6.0, sub_size=4.9)
    draw_box(ctx, x + 324, row2_y + 41, 174, 18, "U1: LH154Q01 MIPI DSI LCD", "Display", fill=BLUE_SOFT, stroke=BLUE_LINE, title_size=6.0, sub_size=4.9)
    draw_arrow(ctx, x + 150, row2_y + 37, x + 178, row2_y + 37, BLUE_LINE, label="SPI")
    draw_arrow(ctx, x + 276, row2_y + 30, x + 324, row2_y + 28, GREEN_LINE, label="ON,OFF")
    draw_arrow(ctx, x + 276, row2_y + 45, x + 324, row2_y + 50, BLUE_LINE, label="OFF,OFF")


def build_report() -> Path:
    out_path = REPO_ROOT / "docs" / "FPGA_Nexus_M18_Lattice_iCE40UP5K_MDP_Report.pdf"
    meta = DocMeta(
        project="FPGA Nexus",
        report_title="M18: Lattice iCE40UP5K MDP Integration Report",
        subtitle="Volatile iceprog CRAM Flow, USB-SPI Architecture, D13 RGB SOS & U1 MIPI DSI HELLO WORLD",
        milestone_label="Milestone M18",
        document_id="FNX-M18-V1",
        version="1.0",
        date_str="2026-12-29",
        status_label="HARDWARE VERIFIED (U3 + D13 + U1)",
        target_board="Pactron / Lattice iCE40UP5K-MDP-EVN Rev D",
        extra_meta=[
            ("Board ID", "lattice_ice40up5k_mdp (+ dynamic slots)"),
            ("Feature Commit", "6207e52 on feature/m18-lattice-ice40up5k-mdp (unpushed)"),
            ("Local Base Refs", "main @ 37e62316 | github-main @ 953e0138"),
            ("USB Disambiguation", "0403:6010 FTDI / Dual_RS232-HS (no iSerial, usb_path pin)"),
            ("Isolated Toolchain", "~/opt/ecp5/ (Yosys 0.72, nextpnr-ice40, icepack, iceprog)"),
            ("Flash Protection", "Zero writes to U37 (Micron M25P80, 8 Mb); J28 open + iceprog -S"),
        ],
        cover_summary=(
            "This report documents Milestone M18: integrating the Pactron 305-PD-17-0802 / Lattice "
            "iCE40UP5K-MDP-EVN Rev D board into FPGA Nexus using volatile CRAM programming (iceprog -S). "
            "It covers schematic verification, shared 0403:6010 disambiguation, the lattice_ice40up5k_bin "
            "validator, adapter-specific verification_scope metadata, 121 passing automated tests, physical "
            "U3 LED blink and 3-board D13 RGB SOS demos (including the J26 3-4 anode jumper discovery), and "
            "the U1 MIPI DSI LPDT HELLO WORLD display test."
        ),
        cover_highlights=[
            ("MDP Boards", "3 Units", "CRAM OK"),
            ("Automated Tests", "121 / 121", "PASS"),
            ("D13 RGB SOS", "J26 3-4", "VERIFIED"),
            ("U1 LCD Test", "HELLO", "VERIFIED"),
        ],
    )

    rb = ReportBuilder(meta)

    # ── SECTION 01 ──
    rb.h1("Executive Summary & Safety Posture", "01")
    rb.p(
        "Milestone M18 adds the Pactron 305-PD-17-0802 / Lattice iCE40UP5K-MDP-EVN Rev D board as a "
        "first-class target in FPGA Nexus alongside PYNQ-Z2, Lattice ECP5-5G Versa, and Vicharak Shrike-lite. "
        "No new packages were installed, no SPI flash writes were executed against M25P80 (U37), and existing "
        "databases, pre-M18 backups, local main, and github-main remain untouched."
    )
    rb.bullets([
        "Feature branch commit: `6207e52` on `feature/m18-lattice-ice40up5k-mdp` (15 files, +883/-30; not pushed, not merged).",
        "Preserved: local `main` (`37e6231`), `github-main` (`953e013`), `data/gateway.db`, `data/server/central.db`, and `pre_m18_checkpoint/`.",
        "Three physical demos completed using volatile CRAM only (`iceprog -S`): U3 D7/D2 blink, 3-board U3 D13 RGB SOS, and U1 LH154Q01 MIPI DSI HELLO WORLD.",
    ])

    rb.diagram(
        134,
        draw_mdp_architecture,
        "Figure 1: Isolated iCE40UP5K CRAM programming pipeline and SW5 selection between U3 (RGB/LEDs) and U1 (MIPI DSI LCD).",
    )

    # ── SECTION 02 ──
    rb.h1("Verified Hardware & Jumper Configuration", "02")
    rb.p(
        "All hardware details were verified directly from the official Lattice User Guide (FPGA-EB-02007 v1.2), "
        "Rev C/D schematics (Sheets 2, 4, 7, 9, 13), and physical PCB photographs. Notably, the MDP carries "
        "four iCE40UP5K-UWG30 FPGAs (not SG48) clocked at 27.000 MHz (U14 via J23 pins 2-3 to ball B3) and "
        "one U37 Micron M25P80 (8 Mb) SPI Flash. Note: UG Table 7.2 (p. 16) swaps Camera/Display labels; "
        "schematics confirm U1=Display and U4=Camera. SW5 is rotated 90 deg: LEFT=OFF, RIGHT=ON."
    )
    rb.table(
        ["Control / Net", "U3 Mode (LEDs & D13 RGB)", "U1 Mode (LH154Q01 LCD)", "Schematic Function"],
        [
            ["`SW2`", "ON (UP)", "ON (UP)", "Enables main LDO power rails"],
            ["`SW5 (2, 1)`", "`ON [RIGHT], OFF [LEFT]`", "`OFF [LEFT], OFF [LEFT]`", "DG409 SPI mux (rotated 90 deg)"],
            ["`SW9 (1-6)`", "All OFF (DOWN)", "All OFF (DOWN)", "Isolates BLE module U30 from SPI bus"],
            ["`J19` / `J28`", "Horizontal / Open", "Horizontal / Open", "Direct CRAM; isolates M25P80 U37"],
            ["`J23`", "`2-3`", "`2-3`", "Routes 27 MHz U14 clock to ball B3"],
            ["`J17` (U1)", "`9-10` (reset)", "`1-2` (active)", "CRSTb_A reset / programming control"],
            ["`J25` / `J27`", "`11-12` / `9-10`", "`11-12` / `9-10`", "Holds U2 and U4 safely in reset"],
            ["`J26` (U3)", "`1-2` + `3-4` (D13 RGB)", "`9-10` (reset)", "`1-2`: CRSTb_C; `3-4`: D13 RGB_Anode"],
        ],
        col_ratios=[0.18, 0.25, 0.25, 0.32],
        font_size=6.6,
    )
    rb.callout(
        "WARNING",
        "Hardware Traps & Manufacturer Documentation Discrepancies",
        "1) J19 PCB silkscreen reads `|| PROG FLASH`, `== PROG iCE` (UG p. 19 swaps text; Sheet 6/Fig A.6 icons rotated 90 deg). "
        "2) UG Table 7.2 (p. 16) swaps U1 (Display) and U4 (Camera) labels; UG Fig 7.1 (p. 15) writes `UI` and labels J28 Flash on a CRAM figure. "
        "3) `J26` pins 7-8 (`CDONE_C`) are open, so FTDI prints `cdone: high` during reset; trust D12/D1 LEDs. "
        "4) `D13` pin 1 (`RGB_ANODE`) needs `J26` pins 3-4 (`VCC3V3HP`); during M18 D13 SOS runs, SW5 was not re-photographed.",
    )

    # ── SECTION 03 ──
    rb.h1("Software Architecture & Shared 0403:6010 Disambiguation", "03")
    rb.p(
        "Three FPGA Nexus board models now share FTDI VID:PID `0403:6010`. Disambiguation uses USB descriptor "
        "strings plus serial/topology pinning, and fails closed on ambiguity without ever running `iceprog`."
    )
    rb.table(
        ["Board ID", "USB Vendor / Model", "Serial", "Transport & Validator"],
        [
            ["`pynq_z2`", "`Xilinx` / `TUL`", "`1234-tul` (shared)", "`usb_jtag` · `xilinx_7series_bit`"],
            ["`lattice_ecp5_versa_01`", "`FTDI` / `Lattice_ECP5_5G_VERSA_Board`", "Unique `FT1V7xxx`", "`usb_jtag` · `lattice_ecp5_bit`"],
            ["`lattice_ice40up5k_mdp`", "`FTDI` / `Dual_RS232-HS`", "None (no `iSerial`)", "`usb_spi` · `lattice_ice40up5k_bin`"],
        ],
        col_ratios=[0.24, 0.27, 0.16, 0.33],
        font_size=6.5,
    )

    rb.h2("Files Committed on feature/m18-lattice-ice40up5k-mdp (6207e52)")
    rb.table(
        ["Repository Path", "Key M18 Change"],
        [
            ["`common/boards.py`", "Registered `lattice_ice40up5k_mdp` (`iCE40UP5K-UWG30`, `usb_spi`, `ice40_iceprog`, `.bin`)."],
            ["`common/bitstream.py`", "Added `parse_ice40_bin_header()` & `validate_ice40_bitstream_file()` (100-120 KB, `0x7EAA997E`, `0x5100`, `0x010600`, cross-family rejection, `allowed_extensions` fix)."],
            ["`gateway/hardware/detector.py`", "Added `find_iceprog_executable()`, `build_iceprog_device_arg()`, and `usb_spi` scan branch skipping `openFPGALoader` and failing closed on ambiguity."],
            ["`gateway/services/programmer.py`", "Added `build_iceprog_command()` (`-S` only), `Ice40IceprogAdapter`, and adapter-accurate `_verification_scope_for_profile()`."],
            ["`gateway/services/board_manager.py`", "Added `usb_spi` status strings (available, missing programmer, unplugged)."],
            ["`server/db.py`", "Added `usb_spi` offline status reason text."],
            ["`web/static/js/admin.js` & `index.html`", "Added `SPI` probe badge for `usb_spi`; bumped cache-bust assets to `20261229.1`."],
            ["`projects/ice40up5k_mdp_blink/*`", "Verified `u3_led_blink.v`, `u3_mdp.pcf`, and `u3_led_blink.bin` (104,090 B)."],
            ["`tests/test_m18_lattice_ice40up5k_mdp.py`", "8 tests: profile, disambiguation, validator, command guards, `usb_spi` scan, adapter success/exit/timeout, `verification_scope`, ambiguous fail-closed."],
            ["M3 / M6 / Step E tests", "Updated hardcoded allowlist assertions to include `lattice_ice40up5k_mdp`."],
        ],
        col_ratios=[0.35, 0.65],
        font_size=6.8,
    )

    # ── SECTION 04 ──
    rb.h1("Hardware Verification & Physical Demos", "04")
    rb.table(
        ["Demo / Test", "Pins & Key Parameters", "Bitstream SHA-256 (short)", "Result / Evidence"],
        [
            ["Phase D Probe", "`001:079`, `iceprog -d d:001/079 -t`", "Read-only RDID", "`rc=0`, `0xFF 0xFF 0xFF 0xFF` (flash isolated)"],
            ["Phase E U3 Blink", "`clk=B3`, `D7=B1`, `D2=F2` (1 Hz OD)", "`bc93f851...83b963e` (74.79 MHz)", "CONFIRMED: `D12` ON, `D7`/`D2` alternating"],
            ["U3 D13 SOS v1", "`clk=B3`, `R=B5` (`6 mA` half-current)", "`96de9b64...786730f1` (72.84 MHz)", "`rc=0` on 3 boards (`J26 3-4` was open)"],
            ["U3 D13 SOS v2", "`clk=B3`, `B5/A5/C5` (White, `8 mA`)", "`5459d1d4...27bdfa` (71.06 MHz)", "CONFIRMED blinking after `J26 3-4` shorted"],
            ["U1 DSI HELLO", "`clk=B3`, LP `E4/D5/F5/E5`, HS Hi-Z", "`e3643035...12a0c7d` (36.43 MHz)", "CONFIRMED: `HELLO WORLD`, colors & orientation OK"],
        ],
        col_ratios=[0.16, 0.29, 0.28, 0.27],
        font_size=6.4,
    )

    rb.page_break()
    rb.h2("MIPI DSI LPDT Design Details (U1 -> LH154Q01)")
    rb.p(
        "The `u1_dsi_hello.v` bitstream drives the onboard 1.54-inch 240x240 LH154Q01 LCD purely in "
        "MIPI D-PHY Low-Power Data Transmission mode (`LPDT`, escape `0x87`, `T_lpx = 4` cycles = 148.1 ns, "
        "3.375 Mbps) while keeping the 1 kOhm HS pins tri-stated. Bit-serial CRC-16-CCITT (`0x8408`, verified "
        "with `123456789` -> `0x6F91`) and 24-bit Hamming ECC (24/24 unique single-bit syndromes) are computed "
        "in hardware. A 2-stage pipelined 5x7 font (6x scale) paints white HELLO, sky-cyan WORLD, a cyan border, "
        "and an orange accent bar using 667/5280 LUTs (12%) at 37.91 MHz Fmax."
    )

    # ── SECTION 05 ──
    rb.h1("Automated Test Results & Open Items", "05")
    rb.table(
        ["Suite", "Modules Covered", "Result"],
        [
            ["M18 Unit Suite", "`tests.test_m18_lattice_ice40up5k_mdp`", "8 / 8 PASS (0.011 s)"],
            ["Core Regression (12)", "`m17`, `m16`, `m3`-`m9`, availability, hardening, Step E USB", "82 / 82 PASS (17.956 s)"],
            ["Web / API Regression (5)", "`m11_m12`, Step C, RBAC/admin, artifacts, UI/local gw", "31 / 31 PASS (22.552 s)"],
            ["Isolated TLS (untouched)", "`tests.test_step_e3a_tls_validation`", "FAIL (1 pre-existing OpenSSL 3.5+ AKI error)"],
        ],
        col_ratios=[0.24, 0.48, 0.28],
        font_size=6.9,
    )
    rb.callout(
        "NOTE",
        "M19.4 / M19.6 Cross-Reference (2026-12-30)",
        "See `docs/M19_4_MDP_JUMPER_CONFIGURATION_AUDIT.md` for follow-up status across the three MDP boards: "
        "`MDP-01` (U37 Micron M25P80, 8 Mb; intended boot target U3; `J26` 3-4 needed only for D13 RGB; Flash "
        "programming disabled), `MDP-02` (operator-reported corrections, NOT independently hardware-verified), "
        "and `MDP-03` (historical U1 Display evidence preserved; pending SW5 LEFT check & USB-port correlation). "
        "Electronic jumper sensing is unavailable (`electronic_jumper_sense=False`). Pre-M18 inspection line 15 "
        "swapped SW5-2/SW5-1 top/bottom labels (ON/OFF values were right). New `mdp_configs.py` fields are not "
        "yet rendered in Admin UI (`W4`); `common/boards.py:235` retains `SW5=ON/OFF (U3)` (`W7`).",
    )
    rb.callout(
        "NOTE",
        "Remaining Items & Git Status",
        "Browser-dispatched programming for `lattice_ice40up5k_mdp` has not yet been executed (live runs used "
        "`FPGAProgrammer` + `data/locks/`). Branch `feature/m18-lattice-ice40up5k-mdp` (`6207e52`) remains local "
        "and unpushed; confirm if you want the author amended, the branch pushed, or the `m18_d13_sos` / "
        "`m18_u1_hello` designs saved under `projects/`.",
    )

    pages = rb.render(str(out_path))
    print(f"Generated {out_path} ({pages} pages, {out_path.stat().st_size // 1024} KB)")
    return out_path


if __name__ == "__main__":
    build_report()