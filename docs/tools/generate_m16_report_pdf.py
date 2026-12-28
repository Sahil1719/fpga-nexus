"""Generate docs/FPGA_Nexus_M16_Lattice_ECP5_Versa_Report.pdf."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from docs.tools.pdf_builder import (  # noqa: E402
    BG_LIGHT,
    MUTED,
    NAVY,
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


def draw_ecp5_pipeline(ctx, x: float, y: float, w: float, h: float) -> None:
    """Vector diagram of the ECP5 synthesis-to-SRAM flow and JTAG chain."""
    row1_y = y + 10
    bh = 34
    bw = 86
    gap = 14
    sx = x + 10
    steps = [
        ("Verilog RTL", "versa_countdown.v", BLUE_LINE),
        ("Yosys 0.72", "synth_ecp5", BLUE_LINE),
        ("nextpnr-ecp5", "CABGA381 P&R", BLUE_LINE),
        ("ecppack", "Trellis 1.4 .bit", TEAL),
        ("FPGA Nexus", "Validate + Flash", GREEN_LINE),
    ]
    for i, (t, s, c) in enumerate(steps):
        bx = sx + i * (bw + gap)
        draw_box(ctx, bx, row1_y, bw, bh, t, s, fill=WHITE, stroke=c, title_size=7.0, sub_size=5.6)
        if i < len(steps) - 1:
            draw_arrow(ctx, bx + bw, row1_y + bh / 2, bx + bw + gap, row1_y + bh / 2, c)

    # Bottom: Factory-default J50 JTAG chain diagram
    row2_y = row1_y + 52
    ctx.save()
    ctx.set_source_rgb(*AMBER_SOFT)
    ctx.rectangle(x + 8, row2_y, w - 16, 48)
    ctx.fill()
    ctx.set_source_rgb(*AMBER_LINE)
    ctx.set_line_width(0.9)
    ctx.rectangle(x + 8, row2_y, w - 16, 48)
    ctx.stroke()
    ctx.set_source_rgb(*AMBER_LINE)
    ctx.select_font_face("Sans", 0, 1)
    ctx.set_font_size(6.6)
    ctx.move_to(x + 15, row2_y + 11)
    ctx.show_text("FACTORY-DEFAULT J50 JTAG CHAIN (ECP5-5G VERSA, 0403:6010 FTDI FT2232H)")
    ctx.restore()

    draw_box(ctx, x + 18, row2_y + 16, 128, 26, "FTDI FT2232H", "Unique serial FT1V7xxx", fill=WHITE, stroke=BLUE_LINE, title_size=6.8, sub_size=5.5)
    draw_box(ctx, x + 178, row2_y + 16, 146, 26, "Index 0: LFE5UM5G-45", "IDCODE 0x81112043 (irlen 8)", fill=GREEN_SOFT, stroke=GREEN_LINE, title_size=6.8, sub_size=5.5)
    draw_box(ctx, x + 356, row2_y + 16, 134, 26, "Index 1: ispClock 5406D", "0x00191043 (irlen 8)", fill=WHITE, stroke=AMBER_LINE, title_size=6.8, sub_size=5.5)
    draw_arrow(ctx, x + 146, row2_y + 29, x + 178, row2_y + 29, BLUE_LINE, label="TDI")
    draw_arrow(ctx, x + 324, row2_y + 29, x + 356, row2_y + 29, AMBER_LINE, label="chain")


def build_report() -> Path:
    out_path = REPO_ROOT / "docs" / "FPGA_Nexus_M16_Lattice_ECP5_Versa_Report.pdf"
    meta = DocMeta(
        project="FPGA Nexus",
        report_title="M16: Lattice ECP5-5G Versa Integration Report",
        subtitle="Multi-Board Architecture, Isolated ECP5 Toolchain, ispClock J50 Fix & 4-Board Hardware Verification",
        milestone_label="Milestone M16",
        document_id="FNX-M16-V1",
        version="1.0",
        date_str="2026-12-28",
        status_label="HARDWARE VERIFIED (4× Lattice + 2× PYNQ)",
        target_board="Lattice ECP5-5G Versa (LFE5UM5G-45F)",
        extra_meta=[
            ("Primary Board ID", "lattice_ecp5_versa_01 (+ _slot2, _slot3, _slot4)"),
            ("Git Checkpoint", "main @ 37e62316 (uncommitted; pre-M16 backup preserved)"),
            ("Isolated Toolchain", "~/opt/ecp5/ (OSS CAD Suite 2026-12-26; openxc7 untouched)"),
            ("USB Disambiguation", "0403:6010 matched by FTDI/Lattice strings + unique serial"),
            ("JTAG Chain Handling", "--misc-device 0x00191043,8,ispclock --index-chain 0"),
            ("Live Fleet Verified", "4× Lattice ECP5-5G Versa + 2× PYNQ-Z2 simultaneously online"),
        ],
        cover_summary=(
            "This report documents Milestone M16: integrating the Lattice ECP5-5G Versa development board "
            "(LFE5UM5G-45F) as a first-class board in FPGA Nexus alongside the Xilinx PYNQ-Z2. It covers the "
            "isolated OSS CAD Suite installation under ~/opt/ecp5/, real ecppack .bit format inspection, the "
            "multi-board profile/validator/adapter architecture, shared 0403:6010 disambiguation, factory-default "
            "J50 ispClock handling, automated tests, and real physical SRAM programming verification across all "
            "four Lattice boards."
        ),
        cover_highlights=[
            ("Lattice Boards", "4 / 4", "VERIFIED"),
            ("Simultaneous Fleet", "6 Boards", "ONLINE"),
            ("M16 Tests", "10 / 10", "PASS"),
            ("SRAM Load", "1.48 s", "PASS"),
        ],
    )

    rb = ReportBuilder(meta)

    # ── SECTION 01 ──
    rb.h1("Executive Summary & Repository Preservation", "01")
    rb.p(
        "Milestone M16 extends FPGA Nexus from a single-family Xilinx PYNQ-Z2 platform into a scalable "
        "multi-board architecture supporting Lattice Semiconductor ECP5-5G Versa boards without disturbing "
        "the existing PYNQ-Z2 workflow, databases, or ~/opt/openxc7 toolchain. All four physical Lattice "
        "boards have been detected simultaneously alongside two PYNQ-Z2 boards (all six sharing USB VID:PID "
        "0403:6010), with zero cross-matching."
    )
    rb.bullets([
        "Branch / HEAD preserved: `main` at `37e62316eecd6f14f62c0c4790e4b21f48ba6a47` (no commits made).",
        "Pre-M16 non-destructive checkpoint saved outside the repository (`git_head.txt`, `git_status.txt`, `git_diff.patch`, `gateway.db.bak`, `central.db.bak`).",
        "Preserved untouched: `~/opt/openxc7`, existing `pynq_z2` `-b pynq_z2` programming flow, existing SQLite user data, legacy SSH components, and production systemd templates.",
    ])

    rb.diagram(
        120,
        draw_ecp5_pipeline,
        "Figure 1: Isolated ECP5 synthesis pipeline (host PC) and factory-default J50 JTAG chain on ECP5-5G Versa.",
    )

    # ── SECTION 02 ──
    rb.h1("Isolated ECP5 Toolchain (~/opt/ecp5/)", "02")
    rb.p(
        "OSS CAD Suite release `2026-12-26` (`oss-cad-suite-linux-x64-20261226.tgz`, 651 MiB) was installed "
        "under `/home/sahiln/opt/ecp5/` without `sudo`, without editing `~/.bashrc`, and without touching `~/opt/openxc7`. "
        "Bitstream synthesis stays strictly on the user's host PC; the gateway only validates and programs."
    )
    rb.table(
        ["Component", "Location", "Verified Version / Detail"],
        [
            ["Yosys", "`/home/sahiln/opt/ecp5/bin/yosys`", "Yosys 0.72+120 (`synth_ecp5` enabled)"],
            ["nextpnr-ecp5", "`/home/sahiln/opt/ecp5/bin/nextpnr-ecp5`", "nextpnr-0.11.1-240-gde88e260"],
            ["ecppack / Trellis", "`/home/sahiln/opt/ecp5/bin/ecppack`", "Project Trellis 1.4-94-g8e1feb3"],
            ["Device Database", "`~/opt/ecp5/share/trellis/database/ECP5/LFE5UM5G-45F/`", "Verified present for CABGA381"],
            ["Programmer", "`/usr/bin/openFPGALoader`", "0.13.1-1 (cable `ft2232`, native ECP5 IDCODE)"],
        ],
        col_ratios=[0.22, 0.42, 0.36],
        font_size=7.2,
    )
    rb.callout(
        "WARNING",
        "Critical PATH Gotcha — Never Export ~/opt/ecp5/bin Into Gateway PATH",
        "`/home/sahiln/opt/ecp5/bin/lsusb` (388-byte wrapper) shadows `/usr/bin/lsusb` and prints "
        "`0403:6010 (bus 1, device 26) path: 8.4` instead of `Bus 001 Device 026: ID 0403:6010 ...`, breaking "
        "`detector.py` USB matching. Always invoke `~/opt/ecp5/bin/*` tools by full path.",
    )

    # ── SECTION 03 ──
    rb.h1("Verified Pinout & Real ecppack Bitstream Format", "03")
    rb.p(
        "Pin assignments were cross-checked across Lattice User Guide EB103 (`LFE5UM5G-45F-VERSA-EVN`), "
        "`YosysHQ/prjtrellis` (`examples/versa5g/versa.lpf`), and `litex-boards` (`lattice_versa_ecp5.py`)."
    )
    rb.table(
        ["Signal / Artifact", "Verified Specification", "Notes"],
        [
            ["100 MHz LVDS Clock", "`P3` (complement `P4`), `IO_TYPE=LVDS`", "Verified on-board oscillator input"],
            ["User LEDs (active-low)", "`E16`(D25), `D17`(D24), `D18`(D22), `E18`(D21), `F17`, `F18`, `E17`, `F16`", "`IO_TYPE=LVCMOS25` (2.5 V)"],
            ["Uncompressed `.bit`", "1,032,328 bytes (`versa_blink.bit`, `versa_countdown.bit`)", "Header `Part: LFE5UM5G-45F-8CABGA381`"],
            ["Compressed `.bit`", "162,289 bytes (`versa_blink_compressed.bit`)", "Includes `LSC_WRITE_COMP_DIC` (`0x02000000`)"],
            ["Structural Markers", "`0xBDB3` preamble · `VERIFY_ID 0xE2000000` + `0x81112043` · `0x5E000000`", "Rejects Xilinx `.bit` and truncated files"],
            ["Countdown Demo", "`docs/versa_countdown.bit` (timing 301.75 MHz)", "SHA-256 `731184811913517b...38bf072`"],
        ],
        col_ratios=[0.24, 0.45, 0.31],
        font_size=7.0,
    )

    # ── SECTION 04 ──
    rb.h1("Multi-Board Architecture & Code Changes", "04")
    rb.table(
        ["File", "Role in M16 Multi-Board Integration"],
        [
            ["`common/boards.py`", "Added multi-board metadata (`vendor`, `jtag_idcode`, `bitstream_validator`, `jtag_misc_devices`, `jtag_index_chain`, `require_usb_strings`, `toolchain_requirements`). Enabled `lattice_ecp5_versa_01` (`-c ft2232`, SRAM only)."],
            ["`common/bitstream.py`", "Added `parse_ecp5_bit_header()`, `validate_ecp5_bitstream_file()`, `BITSTREAM_VALIDATORS` registry, and `validate_bitstream_for_board()` with boundary-checked `Part:`, preamble, IDCODE, and `LSC_PROG_DONE` checks."],
            ["`gateway/hardware/detector.py`", "Added `normalize_jtag_idcode()`, `device_matches_profile()` (separates `Xilinx/TUL` from `FTDI/Lattice`), per-`index N:` JTAG parser, and profile-scoped `scan_hardware()` so offline boards never borrow another board's JTAG model."],
            ["`gateway/services/board_manager.py`", "Preserves unique FTDI serial bindings (`FT1V73S6`–`FT1V7448`) alongside `usb_path`, verifies `jtag_idcode`, and exposes vendor/family/interface metadata."],
            ["`gateway/services/programmer.py`", "Added `build_programming_command()` (PYNQ keeps `-b pynq_z2`; Lattice uses `-c ft2232 --file-type bit --misc-device 0x00191043,8,ispclock --index-chain 0`, SRAM only), `--busdev-num` pinning, and `jtag_idcode_mismatch` guard."],
            ["`server/app.py` & `server/db.py`", "Profile-aware validation across all 3 upload/stage handlers, safe ECP5 `-<speed><pkg>` part suffix check (keeping Xilinx exact), and safe viewer metadata sanitization."],
            ["`web/index.html`, `app.js`, `admin.js`", "Shows board family, device, gateway status, programming state, vendor/interface/IDCODE (admin), generalized copy, and cache-busting `?v=` update."],
            ["`tests/test_m16_lattice_ecp5_versa.py`", "10 automated tests covering profiles, USB disambiguation, JTAG parser, ECP5 validator, adapter commands, isolation, upload API, and website fields."],
        ],
        col_ratios=[0.30, 0.70],
        font_size=7.0,
    )

    # ── SECTION 05 ──
    rb.h1("Factory-Default J50 Jumper Fix (ispClock 5406D)", "05")
    rb.p(
        "When the three additional Lattice ECP5-5G Versa boards were plugged in with factory-default `J50` "
        "jumpers (`1-2, 3-4, 5-6`), JTAG initialization initially reported `Unknown device with IDCODE: 0x00191043` "
        "and marked them unavailable. That second TAP is the on-board `ispClock 5406D` clock generator "
        "(`irlength 8`). Declaring `jtag_misc_devices=(\"0x00191043,8,ispclock\",)` and `jtag_index_chain=0` on "
        "`lattice_ecp5_versa_01` resolved all four boards cleanly without modifying hardware jumpers."
    )

    rb.h2("Verified Simultaneous 6-Board Fleet (All Sharing 0403:6010)")
    rb.table(
        ["Board ID", "USB Path", "Serial", "Vendor / Model", "Detected Chain / Status"],
        [
            ["`lattice_ecp5_versa_01`", "`0:8.1`", "`FT1V73S6`", "FTDI / Lattice ECP5", "LFE5UM5G-45 + ispClock · VERIFIED"],
            ["`lattice_ecp5_versa_01_slot2`", "`0:8.2`", "`FT1V74X3`", "FTDI / Lattice ECP5", "LFE5UM5G-45 + ispClock · VERIFIED"],
            ["`lattice_ecp5_versa_01_slot3`", "`0:8.3`", "`FT1V75NK`", "FTDI / Lattice ECP5", "LFE5UM5G-45 + ispClock · VERIFIED"],
            ["`lattice_ecp5_versa_01_slot4`", "`0:8.4`", "`FT1V7448`", "FTDI / Lattice ECP5", "LFE5UM5G-45 + ispClock · VERIFIED"],
            ["`pynq_z2`", "`0:10.3`", "`1234-tul` (shared)", "Xilinx / TUL", "XC7Z020 + ARM DAP · VERIFIED"],
            ["`pynq_z2_slot2`", "`0:10.4`", "`1234-tul` (shared)", "Xilinx / TUL", "XC7Z020 + ARM DAP · VERIFIED"],
        ],
        col_ratios=[0.28, 0.10, 0.16, 0.19, 0.27],
        font_size=6.8,
    )

    # ── SECTION 06 ──
    rb.h1("Verification Evidence (Separated by Level)", "06")
    rb.table(
        ["Evidence Level", "What Was Run", "Result"],
        [
            ["Automated / Mocked", "`tests/test_m16_lattice_ecp5_versa.py` + 6 updated legacy single-board test suites", "10/10 PASS (M16); legacy assertions updated & passing"],
            ["Pre-existing Unrelated", "`test_step_e3a_tls_validation.py` intermediate CA cert test", "FAIL (OpenSSL 3.5+ / Python 3.14 missing AKI — untouched)"],
            ["USB & JTAG Detection", "Live scan of 4× Lattice + 2× PYNQ sharing `0403:6010`", "6/6 simultaneously operational, zero cross-matching"],
            ["CLI SRAM Flash", "`m16-hw-probe-001` (`versa_blink.bit`), `ecp5-countdown-row-001`, `slot2` factory J50 test", "PASS (`return_code=0`, `100.00% Done`, ~1.48 s)"],
            ["Isolated E2E HTTPS+WSS", "Job `42cbaad5-9469-4e8b-9484-1531421cdbf3` (temp DB → real physical board)", "PASS (discover → reserve → upload → WSS → flash → release)"],
            ["Visual Hardware Check", "User observed blink + `10→0` countdown & 8-LED chase direction", "CONFIRMED by user"],
        ],
        col_ratios=[0.22, 0.44, 0.34],
        font_size=6.9,
    )
    rb.callout(
        "NOTE",
        "Live Database Transparency Note",
        "End-to-end Lattice SRAM tests ran against isolated temporary SQLite databases so existing `data/server/central.db` "
        "user data stayed completely clean. Therefore, `central.db` does not yet hold a browser-submitted "
        "`lattice_ecp5_versa_01` job row; upload `docs/versa_countdown.bit` anytime via the web UI to record one.",
    )

    pages = rb.render(str(out_path))
    print(f"Generated {out_path} ({pages} pages, {out_path.stat().st_size // 1024} KB)")
    return out_path


if __name__ == "__main__":
    build_report()
