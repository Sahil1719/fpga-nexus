"""Generate FPGA_Nexus_Milestone_03_Automated_Programming.pdf."""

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
    TEAL_LIGHT,
    DocMeta,
    ReportBuilder,
    draw_arrow,
    draw_box,
)


def draw_m3_architecture(ctx, x, y, w, h) -> None:
    # Pipeline: CLI -> FPGAProgrammer -> [Allowlist, Bitstream Validator, Board Lock, Detector] -> openFPGALoader -> PYNQ-Z2
    bh = 44
    row1_y = y + 18
    row2_y = y + 92

    draw_box(ctx, x + 14, row1_y, 92, bh, "agent.py", "CLI Subcommands\n(program / validate)", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.6, sub_size=6.2)
    draw_box(ctx, x + 132, row1_y, 114, bh, "FPGAProgrammer", "programmer.py\nState Machine + Audit", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.6, sub_size=6.2)
    draw_box(ctx, x + 272, row1_y, 106, bh, "Board Lock", "threading.Lock +\nfcntl.flock (nonblock)", fill=BG_LIGHT, stroke=TEAL, title_size=7.6, sub_size=6.2)
    draw_box(ctx, x + 402, row1_y, 96, bh, "openFPGALoader", "shell=False\n-b pynq_z2 <file>", fill=BG_LIGHT, stroke=NAVY, title_size=6.8, sub_size=6.1)

    draw_arrow(ctx, x + 106, row1_y + bh / 2, x + 132, row1_y + bh / 2, TEAL, "req")
    draw_arrow(ctx, x + 246, row1_y + bh / 2, x + 272, row1_y + bh / 2, NAVY_MID, "lock")
    draw_arrow(ctx, x + 378, row1_y + bh / 2, x + 402, row1_y + bh / 2, NAVY_MID, "exec")

    draw_box(ctx, x + 14, row2_y, 104, bh, "boards.py", "Allowlist Check\npynq_z2 -> xc7z020", fill=BG_LIGHT, stroke=MUTED, title_size=7.6, sub_size=6.2)
    draw_box(ctx, x + 138, row2_y, 120, bh, "bitstream.py", "Path + Size + SHA-256\n.bit Header + Sync Word", fill=BG_LIGHT, stroke=MUTED, title_size=7.6, sub_size=6.2)
    draw_box(ctx, x + 274, row2_y, 104, bh, "detector.py", "USB 0403:6010 +\nJTAG xc7z020 Check", fill=BG_LIGHT, stroke=MUTED, title_size=7.6, sub_size=6.2)
    draw_box(ctx, x + 402, row2_y, 96, bh, "PYNQ-Z2", "XC7Z020 SRAM\nVolatile Load", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.6, sub_size=6.2)

    draw_arrow(ctx, x + 162, row1_y + bh, x + 66, row2_y, MUTED, dashed=True)
    draw_arrow(ctx, x + 198, row1_y + bh, x + 198, row2_y, MUTED, dashed=True)
    draw_arrow(ctx, x + 325, row1_y + bh, x + 326, row2_y, MUTED, dashed=True)
    draw_arrow(ctx, x + 450, row1_y + bh, x + 450, row2_y, TEAL, "JTAG")

    # Audit log pill along bottom routed cleanly through the gap at x+128
    draw_box(ctx, x + 132, y + 152, 240, 24, "JSONL Audit Log  (data/logs/programming.log)", fill=(0.98, 0.98, 0.99), stroke=MUTED, title_size=6.8)
    ctx.save()
    ctx.set_source_rgb(*MUTED)
    ctx.set_line_width(1.0)
    ctx.set_dash([3.5, 2.5])
    ctx.move_to(x + 128, row1_y + bh / 2)
    ctx.line_to(x + 128, y + 164)
    ctx.stroke()
    ctx.restore()
    draw_arrow(ctx, x + 128, y + 164, x + 132, y + 164, MUTED, dashed=True)


def draw_m3_states(ctx, x, y, w, h) -> None:
    sy = y + 26
    bw, bh = 86, 36
    draw_box(ctx, x + 18, sy, bw, bh, "queued", "Request created", fill=BG_LIGHT, stroke=MUTED)
    draw_box(ctx, x + 136, sy, bw, bh, "validating", "Profile, path, .bit", fill=BG_LIGHT, stroke=NAVY_MID)
    draw_box(ctx, x + 254, sy, bw, bh, "programming", "openFPGALoader", fill=TEAL_LIGHT, stroke=TEAL)
    draw_box(ctx, x + 378, sy, 108, bh, "programmed", "Exit code 0 (SRAM)", fill=(0.89, 0.97, 0.92), stroke=(0.09, 0.50, 0.26))
    draw_box(ctx, x + 216, sy + 56, 128, 32, "failed", "Error code + audit entry", fill=(0.99, 0.91, 0.91), stroke=(0.72, 0.11, 0.11))

    draw_arrow(ctx, x + 104, sy + 18, x + 136, sy + 18, NAVY_MID)
    draw_arrow(ctx, x + 222, sy + 18, x + 254, sy + 18, TEAL)
    draw_arrow(ctx, x + 340, sy + 18, x + 378, sy + 18, (0.09, 0.50, 0.26), "rc=0")
    draw_arrow(ctx, x + 179, sy + 36, x + 245, sy + 56, (0.72, 0.11, 0.11), "invalid/busy")
    draw_arrow(ctx, x + 297, sy + 36, x + 297, sy + 56, (0.72, 0.11, 0.11), "rc!=0/timeout")

    # Separate hardware test note
    draw_box(ctx, x + 378, sy + 56, 108, 32, "HW Test: Separate", "requires_user_confirmation", fill=(1.0, 0.95, 0.86), stroke=(0.69, 0.42, 0.02), title_size=6.8, sub_size=6.0)
    draw_arrow(ctx, x + 432, sy + 36, x + 432, sy + 56, (0.69, 0.42, 0.02), dashed=True)


def build_report() -> Path:
    out_path = REPO_ROOT / "docs" / "milestone-reports" / "FPGA_Nexus_Milestone_03_Automated_Programming.pdf"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    meta = DocMeta(
        project="FPGA Nexus",
        report_title="Automated FPGA Programming",
        subtitle="Milestone 3: Safe, Locked, Validated Gateway Programmer Service & CLI Integration",
        milestone_label="Milestone 03 Report",
        document_id="FNX-M03-REV1",
        version="1.0",
        date_str="2026-12-19",
        status_label="TESTED (HW VISUAL PENDING)",
        target_board="PYNQ-Z2 (xc7z020clg400-1, FTDI 0403:6010)",
        extra_meta=[
            ("Repository Root", "/home/sahiln/fpga-nexus"),
            ("Gateway Host OS", "Ubuntu 24.04.5 LTS, Kernel 7.0.0-44-generic"),
            ("Python / Programmer", "Python 3.12.3 / openFPGALoader v0.12.0"),
            ("Unit Test Result", "24 / 24 passed (0.046 s)"),
            ("Physical SRAM Load", "PASS (exit code 0, 5.61 s, 100.00%)"),
            ("LED0 Visual Check", "Requires user confirmation"),
        ],
        cover_summary=(
            "This report documents the design, implementation, security hardening, verification, and physical "
            "hardware testing of **Milestone 3 (Automated FPGA Programming)** for FPGA Nexus. Building directly "
            "on the existing openXC7 toolchain and Milestone 1-2 gateway detector, the gateway now exposes a "
            "modular, allowlisted, mutex-protected Python programming layer (`gateway/services/programmer.py`) "
            "backed by strict Xilinx `.bit` header inspection, SHA-256 integrity checking, path-traversal defense, "
            "and JSONL audit logging. All 24 automated unit tests pass, and the physical PYNQ-Z2 was programmed "
            "end-to-end through the Python CLI using `projects/pynq_blink/nexus_blink.bit`."
        ),
        cover_highlights=[
            ("Unit Tests", "24 / 24 PASS", "PASS"),
            ("Real Bitstream", "xc7z020 OK", "TESTED"),
            ("Live SRAM Load", "100.00% Done", "TESTED"),
            ("LED0 Visual", "User Confirm", "PENDING HW"),
        ],
    )

    rb = ReportBuilder(meta)

    # Section 1: Objectives
    rb.h1("Milestone Objectives", "01")
    rb.p(
        "Milestone 3 transforms the FPGA Nexus gateway from a read-only hardware scanner into a safe, "
        "deterministic, auditable FPGA programming engine. The core architectural principle remains unchanged: "
        "**all synthesis, place-and-route, and bitstream generation stay on the user's host machine**. The gateway "
        "remains lightweight and executes only validated SRAM programming requests."
    )
    rb.bullets([
        "Implement `gateway/services/programmer.py` accepting structured programming requests and returning structured JSON results.",
        "Establish an allowlisted board profile registry (`common/boards.py`), enabling only the hardware-verified `pynq_z2` profile.",
        "Validate bitstream paths against directory traversal, symlink escapes, non-regular files, unapproved extensions, empty files, and byte-size limits.",
        "Parse Xilinx 7-series `.bit` headers in pure Python to confirm target FPGA part compatibility, payload length consistency, and sync word (`0xAA995566`).",
        "Verify live USB (`0403:6010`) and JTAG (`xc7z020`) presence prior to invoking `openFPGALoader`.",
        "Prevent concurrent programming operations on the same board using both in-process and cross-process exclusive locks.",
        "Execute only the fixed approved executable and argument vector with `shell=False`, strict timeouts, and full `stdout`/`stderr` capture.",
        "Preserve strict semantic separation between `programmed` (exit code 0) and `hardware_test_status` (separate functional verification).",
        "Integrate with `gateway/agent.py` while keeping zero-argument `python3 -m gateway.agent` 100% backward compatible.",
    ])

    # Section 2: Handover Verification & Technical Reasoning
    rb.h1("Handover Audit & Technical Reasoning", "02")
    rb.p(
        "Before writing code, the live repository, existing Verilog designs, constraint files, synthesis/routing "
        "logs, bitstreams, and installed software environment were independently audited. Several handover details "
        "were confirmed exactly, and several minor repository discrepancies were recorded."
    )
    rb.table(
        ["Handover Item", "Repository Evidence Found", "Status"],
        [
            ["`nexus_blink.v`", "Read directly: 26-bit counter, `HALF_PERIOD = 26'd62_500_000`, toggles `led_reg` every 0.5 s at 125 MHz.", "TESTED"],
            ["`nexus_blink.xdc` & `.sdc`", "XDC maps `clk_125mhz` -> `H16`, `led` -> `R14` (`LVCMOS33`). SDC defines `sys_clk` period `8.000` ns.", "TESTED"],
            ["`yosys.log`", "Yosys 0.71, `check` reported 0 problems, 48 cells (27 FDRE, 7 CARRY4, 1 BUFG, 1 IBUF, 1 OBUF, 2 INV, 9 LUTs).", "TESTED"],
            ["`nextpnr.log` & report JSON", "Device `xc7z020clg400-1`, 0 overused wires on iter 4, estimated Fmax **282.65 MHz** (PASS at 125.00 MHz).", "TESTED"],
            ["`nexus_blink.bit`", "4,045,667 bytes; SHA-256 `7047fd14...356747`; Xilinx BIT header part `xc7z020clg400-1`; data length `0x3dbafc`.", "TESTED"],
            ["`nexus_smoke` artifacts", "`nexus_smoke.bit` (4,045,667 bytes, SHA-256 `990e0d9c...45ef26`) and `bitread_verify.log` (9,996 frames, DONE).", "TESTED"],
            ["`openFPGALoader` version", "Installed at `/usr/bin/openFPGALoader`, verified version `v0.12.0` (`-V`). Supports `pynq_z2` (`ft2232`).", "TESTED"],
            ["Discrepancy: `toolchain/`", "Contains `toolchain/toolchain-installer/` (`fpga-assembler`, `nextpnr`, `prjxray`, `prjxray-db`, `yosys`), omitted from handover tree.", "WARN"],
            ["Discrepancy: Git repo", "`.git` directory is not present in `/home/sahiln/fpga-nexus` (`git status` reports not a git repository).", "WARN"],
            ["Discrepancy: `reportlab`/`pytest`", "Not installed in system Python 3.12; used stdlib `unittest` + existing `pycairo`/`PangoCairo`/`pygments` instead.", "IMPLEMENTED"],
        ],
        col_ratios=[0.24, 0.58, 0.18],
        status_col=2,
    )
    rb.callout(
        "IMPORTANT",
        "Offline Bitstream Parsing vs. Live Readback",
        "`bitread` frame parsing (`nexus_blink_frames.txt`, 189,924 lines; `nexus_smoke/bitread_verify.log`, 9,996 frames) "
        "is an offline static check. `openFPGALoader` SRAM programming loads volatile FPGA configuration and does not "
        "perform live SRAM readback verification. Every programmer response records this limitation in `verification_scope`."
    )

    # Section 3: Architecture & Data Flow
    rb.h1("Architecture & Data Flow", "03")
    rb.p(
        "The Milestone 3 layer introduces three clean boundaries: shared allowlist/validation primitives under `common/`, "
        "gateway runtime paths and limits in `gateway/config.py`, and the locked `FPGAProgrammer` execution engine "
        "under `gateway/services/programmer.py`. Dependency injection hooks (`hardware_scanner`, `command_runner`, "
        "`executable_finder`) isolate unit tests so they never accidentally touch physical JTAG hardware."
    )
    rb.diagram(188, draw_m3_architecture, "Figure 3.1 — Milestone 3 automated programming architecture and validation pipeline.")
    rb.diagram(132, draw_m3_states, "Figure 3.2 — Job lifecycle states and strict separation from functional hardware testing.")

    rb.h2("Why Per-Board Dual Locking?")
    rb.p(
        "A single `threading.Lock` protects against concurrent requests inside one Python process, while a non-blocking "
        "POSIX `fcntl.flock(LOCK_EX | LOCK_NB)` on `data/locks/<board_id>.lock` protects against two separate CLI invocations "
        "or daemon processes racing for the same FT2232H JTAG interface. Combining both guarantees immediate `board_busy` "
        "rejection under both multi-threaded and multi-process contention."
    )

    # Section 4: Folder Structure Before and After
    rb.h1("Folder Structure Before & After", "04")
    rb.code(
        """BEFORE (Handover State)              AFTER (Milestone 3 Complete)
fpga-nexus/                          fpga-nexus/
├── build/chipdb/                    ├── build/chipdb/               (unchanged)
├── projects/                        ├── projects/                   (unchanged)
│   ├── pynq_blink/                  │   ├── pynq_blink/
│   └── pynq_smoke/                  │   └── pynq_smoke/
├── toolchain/                       ├── toolchain/                  (unchanged)
└── gateway/                         ├── common/                     [NEW]
    ├── __init__.py                  │   ├── __init__.py
    ├── agent.py                     │   ├── boards.py
    ├── hardware/                    │   └── bitstream.py
    │   ├── __init__.py              ├── gateway/
    │   └── detector.py              │   ├── __init__.py
    └── services/                    │   ├── agent.py                [MODIFIED]
        └── __init__.py              │   ├── config.py               [NEW]
                                     │   ├── hardware/
                                     │   │   ├── __init__.py
                                     │   │   └── detector.py         (unchanged)
                                     │   └── services/
                                     │       ├── __init__.py
                                     │       └── programmer.py       [NEW]
                                     ├── tests/                      [NEW]
                                     │   ├── __init__.py
                                     │   └── test_m3_programmer.py
                                     ├── data/                       [RUNTIME]
                                     │   ├── locks/pynq_z2.lock
                                     │   └── logs/programming.log
                                     └── docs/                       [NEW]
                                         ├── tools/pdf_builder.py
                                         ├── tools/generate_m3_report.py
                                         ├── milestone-reports/
                                         ├── PROJECT_STATUS.md
                                         └── ARCHITECTURE_DECISIONS.md""",
        lang="text",
        caption="Repository layout diff — existing toolchain, projects, and detector.py preserved untouched",
        line_numbers=False,
        font_size=6.3,
    )

    # Section 5: File Inventory
    rb.h1("Created & Modified Files", "05")
    rb.table(
        ["Path", "Action", "Responsibility"],
        [
            ["`common/__init__.py`", "Created", "Package marker for shared FPGA Nexus modules."],
            ["`common/boards.py`", "Created", "Immutable `BoardProfile` dataclass and `SUPPORTED_BOARDS` allowlist (`pynq_z2` only)."],
            ["`common/bitstream.py`", "Created", "Safe path containment, size/extension checks, SHA-256, Xilinx `.bit` header & sync-word parser."],
            ["`gateway/config.py`", "Created", "Central `GatewayConfig` defaults (allowed dirs, 64 MiB limit, locks/logs/db paths, 120 s timeout)."],
            ["`gateway/services/programmer.py`", "Created", "`FPGAProgrammer` service, dual locking, `shell=False` execution, NUL sanitization, JSONL audit log."],
            ["`gateway/agent.py`", "Modified", "Added `scan`, `boards`, `validate`, `program` subcommands; preserved no-args default scan behavior."],
            ["`tests/__init__.py`", "Created", "Test package marker."],
            ["`tests/test_m3_programmer.py`", "Created", "24 unit & integration tests (positive, negative, real bitstream, thread & flock concurrency)."],
            ["`docs/tools/pdf_builder.py`", "Created", "Zero-install Cairo/PangoCairo/Pygments two-pass PDF technical report generator."],
            ["`docs/tools/generate_m3_report.py`", "Created", "Generator script for this Milestone 3 report."],
        ],
        col_ratios=[0.34, 0.14, 0.52],
    )

    # Section 6: Key Source Code
    rb.h1("Key Implementation Source Code", "06")
    rb.p(
        "Core excerpts from the newly added modules are reproduced verbatim below to make security checks, "
        "header parsing, and command construction directly auditable."
    )
    boards_src = (REPO_ROOT / "common" / "boards.py").read_text(encoding="utf-8")
    rb.code(boards_src, lang="python", caption="common/boards.py — Allowlisted board profile registry", font_size=6.3)

    bit_src = (REPO_ROOT / "common" / "bitstream.py").read_text(encoding="utf-8")
    rb.code(
        "\n".join(bit_src.splitlines()[60:145]),
        lang="python",
        caption="common/bitstream.py (lines 61-145) — Anti-traversal path containment validator",
        start_line=61,
        font_size=6.2,
    )
    rb.code(
        "\n".join(bit_src.splitlines()[252:330]),
        lang="python",
        caption="common/bitstream.py (lines 253-330) — Memory-efficient Xilinx .bit header & sync-word parser",
        start_line=253,
        font_size=6.2,
    )

    prog_src = (REPO_ROOT / "gateway" / "services" / "programmer.py").read_text(encoding="utf-8")
    rb.code(
        "\n".join(prog_src.splitlines()[97:182]),
        lang="python",
        caption="gateway/services/programmer.py (lines 98-182) — Dual board lock & shell=False command runner",
        start_line=98,
        font_size=6.2,
    )
    rb.code(
        "\n".join(prog_src.splitlines()[336:428]),
        lang="python",
        caption="gateway/services/programmer.py (lines 337-428) — Programming execution pipeline & audit finalizer",
        start_line=337,
        font_size=6.1,
    )

    # Section 7: Commands Executed
    rb.h1("Commands Executed & Explanations", "07")
    rb.table(
        ["Command", "Purpose"],
        [
            ["`lsusb`", "Verify whether FTDI FT2232H (`0403:6010`) is enumerated on USB."],
            ["`openFPGALoader -V`", "Confirm installed programmer version (`v0.12.0`)."],
            ["`sha256sum projects/pynq_blink/nexus_blink.bit`", "Independently re-verify the recorded handover digest (`7047fd14...356747`)."],
            ["`python3 -m unittest tests/test_m3_programmer.py -v`", "Execute all 24 mocked positive/negative unit tests without touching real hardware."],
            ["`python3 -m gateway.agent`", "Confirm backward-compatible zero-argument hardware detection output."],
            ["`python3 -m gateway.agent boards`", "Verify CLI lists only operationally supported `pynq_z2`."],
            ["`python3 -m gateway.agent validate --board pynq_z2 --bitstream projects/pynq_blink/nexus_blink.bit --expected-sha256 7047fd...`", "Validate real blink bitstream path, SHA-256, header, target part, and sync word."],
            ["`python3 -m gateway.agent program --board pynq_z2 --bitstream projects/pynq_blink/nexus_blink.bit --job-id m3-live-probe-002 --expected-sha256 7047fd...`", "Perform physical SRAM programming of PYNQ-Z2 through the new Python service."],
        ],
        col_ratios=[0.54, 0.46],
        font_size=6.9,
    )

    # Section 8: Hardware & Software Environment
    rb.h1("Hardware & Software Configuration", "08")
    rb.table(
        ["Component", "Measured Value"],
        [
            ["Gateway PC", "HP 280 Pro G4 SFF Business PC"],
            ["OS / Kernel", "Ubuntu 24.04.5 LTS (`7.0.0-44-generic` x86_64)"],
            ["Python Runtime", "Python 3.12.3 (stdlib + system `pycairo 1.18.0`, `PangoCairo`, `pygments`, `cryptography`, `requests`)"],
            ["FPGA Programmer", "`/usr/bin/openFPGALoader` `v0.12.0`"],
            ["Target Board / Part", "PYNQ-Z2 / Xilinx Zynq-7000 `xc7z020clg400-1`"],
            ["USB/JTAG Adapter", "FTDI FT2232H (`0403:6010`), Bus 001 Device 020 during live programming test"],
            ["JTAG Chain", "index 0: ARM Cortex-A9 (`0x4ba00477`, irlen 4); index 1: Xilinx Zynq `xc7z020` (`0x3727093`, irlen 6)"],
            ["PDF Verification Tools", "`poppler-utils` (`pdfinfo`, `pdftoppm`)"],
        ],
        col_ratios=[0.30, 0.70],
    )

    # Section 9: Problems Encountered & Debugging
    rb.h1("Problems Encountered, Root Causes & Fixes", "09")
    rb.table(
        ["Issue Observed", "Actual Error / Symptom", "Root Cause & Fix Applied", "State"],
        [
            [
                "Board initially disconnected (16:26 IST)",
                "`unable to open ftdi device: -3 (device not found)`",
                "`lsusb` showed no `0403:6010` device at session start. Board was subsequently connected on Bus 001 Device 020 (~16:28 IST) and detected cleanly without modifying udev or drivers.",
                "TESTED",
            ],
            [
                "Embedded NUL bytes in `openFPGALoader` stdout",
                "`requested 6.00MHz\\u0000   -> real 6.00MHz\\u0000  `",
                "`openFPGALoader` v0.12.0 emits C NUL bytes inside its JTAG frequency line. Sanitized `\\x00` in `_default_command_runner()` before storing `stdout`/`stderr`, verified cleanly in `m3-live-probe-002`.",
                "TESTED",
            ],
            [
                "Unclosed pipe warning in flock test",
                "`ResourceWarning: unclosed file <_io.TextIOWrapper>`",
                "Cross-process lock test spawned `subprocess.Popen(stdout=PIPE)` without closing `holder.stdout` in `finally`. Added explicit close; re-run completed with zero warnings.",
                "TESTED",
            ],
            [
                "Missing `pytest` & `reportlab` packages",
                "`pytest: NOT installed`, `reportlab: NOT installed`",
                "Avoided downloading packages or altering system Python. Used stdlib `unittest` for all test suites and built `docs/tools/pdf_builder.py` on pre-installed `pycairo` + `PangoCairo` + `pygments`.",
                "TESTED",
            ],
        ],
        col_ratios=[0.20, 0.23, 0.44, 0.13],
        status_col=3,
        font_size=7.0,
    )

    # Section 10: Unit Testing Results
    rb.h1("Automated Unit Testing Results", "10")
    rb.p(
        "All 24 automated unit tests ran in **0.046 seconds** using `python3 -m unittest tests/test_m3_programmer.py -v` "
        "with mocked scanner/runner/executable hooks for non-destructive verification and direct validation against the real "
        "`projects/pynq_blink/nexus_blink.bit` artifact."
    )
    rb.table(
        ["Test Case", "Category", "Result"],
        [
            ["`test_board_profile_allowlist`", "Positive", "PASS"],
            ["`test_validate_real_blink_bitstream_and_sha256`", "Positive (real `.bit`)", "PASS"],
            ["`test_program_success_real_bitstream_mocked_hardware`", "Positive (mocked HW)", "PASS"],
            ["`test_default_command_runner_uses_shell_false`", "Security / Positive", "PASS"],
            ["`test_missing_bitstream`", "Negative", "PASS"],
            ["`test_empty_bitstream`", "Negative", "PASS"],
            ["`test_directory_instead_of_file`", "Negative", "PASS"],
            ["`test_invalid_extension_rejected`", "Negative / Security", "PASS"],
            ["`test_directory_traversal_rejected`", "Negative / Security", "PASS"],
            ["`test_symlink_escape_rejected`", "Negative / Security", "PASS"],
            ["`test_unsupported_board_rejected` (`mimas_a7`, shell metachars)", "Negative / Security", "PASS"],
            ["`test_incorrect_fpga_target_rejected` (`xc7a50tcsg324-1`)", "Negative / Safety", "PASS"],
            ["`test_corrupt_header_length_mismatch_and_missing_sync`", "Negative", "PASS"],
            ["`test_expected_sha256_mismatch_rejected`", "Negative / Integrity", "PASS"],
            ["`test_oversized_bitstream_rejected`", "Negative / Security", "PASS"],
            ["`test_missing_openfpgaloader_executable`", "Negative", "PASS"],
            ["`test_usb_not_detected`", "Negative", "PASS"],
            ["`test_jtag_detection_failure`", "Negative", "PASS"],
            ["`test_jtag_model_mismatch`", "Negative / Safety", "PASS"],
            ["`test_programmer_nonzero_exit_code`", "Negative", "PASS"],
            ["`test_programmer_timeout`", "Negative", "PASS"],
            ["`test_invalid_timeout_rejected`", "Negative", "PASS"],
            ["`test_concurrent_programming_request_blocked_in_process`", "Concurrency", "PASS"],
            ["`test_concurrent_programming_blocked_cross_process_flock`", "Concurrency", "PASS"],
        ],
        col_ratios=[0.57, 0.27, 0.16],
        status_col=2,
        font_size=7.0,
    )

    # Section 11: Integration & Physical Hardware Testing + Captured Terminal Output
    rb.h1("Physical Hardware Integration Results", "11")
    rb.p(
        "Once the PYNQ-Z2 was connected (`Bus 001 Device 020`), two live programming runs (`m3-live-probe-001` and "
        "`m3-live-probe-002`) executed cleanly through `gateway/agent.py program`. No `sudo` was required. "
        "Notice that `m3-live-probe-002` also verified the expected SHA-256 digest and clean NUL-stripped stdout."
    )
    rb.terminal(
        """$ python3 -m gateway.agent validate --board pynq_z2 \\
    --bitstream projects/pynq_blink/nexus_blink.bit \\
    --expected-sha256 7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747
{
    "application": "FPGA Nexus Gateway Agent",
    "timestamp": "2026-12-19T10:58:53.232050+00:00",
    "valid": true,
    "board_id": "pynq_z2",
    "fpga_part": "xc7z020clg400-1",
    "bitstream": {
        "filename": "nexus_blink.bit",
        "size_bytes": 4045667,
        "sha256": "7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747",
        "design_info": "fpga-source;Generator=fpga-assembler",
        "target_part": "xc7z020clg400-1",
        "build_date": "2026/12/18",
        "build_time": "10:09:35",
        "data_length_bytes": 4045564,
        "sync_word_offset": 151
    }
}

$ python3 -m gateway.agent program --board pynq_z2 \\
    --bitstream projects/pynq_blink/nexus_blink.bit \\
    --job-id m3-live-probe-002 \\
    --expected-sha256 7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747
  status:               "programmed"
  hardware_test_status: "requires_user_confirmation"
  fpga_part:            "xc7z020clg400-1"
  programming_mode:     "sram"
  return_code:          0
  duration_ms:          5612.59
  stdout:
    empty
    Jtag frequency : requested 6.00MHz   -> real 6.00MHz
    Open file DONE
    Parse file DONE
    load program
    Load SRAM: [===================================================] 100.00%
    Done

$ cat data/logs/programming.log
{"bitstream_filename": "nexus_blink.bit", "bitstream_sha256": "7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747", "board_id": "pynq_z2", "duration_ms": 5612.23, "error_code": null, "fpga_part": "xc7z020clg400-1", "job_id": "m3-live-probe-001", "requested_by": "local-cli", "return_code": 0, "status": "programmed", "timestamp": "2026-12-19T10:58:58.908181+00:00"}
{"bitstream_filename": "nexus_blink.bit", "bitstream_sha256": "7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747", "board_id": "pynq_z2", "duration_ms": 5612.59, "error_code": null, "fpga_part": "xc7z020clg400-1", "job_id": "m3-live-probe-002", "requested_by": "local-cli", "return_code": 0, "status": "programmed", "timestamp": "2026-12-19T10:59:15.782130+00:00"}""",
        caption="Captured live CLI validation, physical PYNQ-Z2 programming output, and JSONL audit log",
        font_size=6.3,
    )
    rb.callout(
        "WARNING",
        "Physical LED0 Observation Requires User Confirmation",
        "The software and JTAG loader confirmed `Load SRAM: 100.00%` and `Done` (exit code `0`) on the real PYNQ-Z2 "
        "in 5.61 s. Because an autonomous agent has no camera pointed at the board, visual confirmation that LED0 "
        "is blinking at ~1 Hz after `m3-live-probe-002` is explicitly marked **requires_user_confirmation** "
        "(prior manual blink observation from Dec 18 handover is recorded separately as historical evidence)."
    )

    # Section 12: Achievements, Limitations, Security & Next Milestone
    rb.h1("Achievements, Limitations & Security", "12")
    rb.h2("Summary of Status")
    rb.table(
        ["Capability", "Evidence", "Status"],
        [
            ["Board profile allowlist (`pynq_z2`)", "Unit tests + CLI `boards`", "TESTED"],
            ["Xilinx `.bit` header & sync validation", "Real `nexus_blink.bit` + negative tests", "TESTED"],
            ["SHA-256 verification", "Exact match `7047fd14...356747` + mismatch test", "TESTED"],
            ["Path traversal & symlink defense", "Traversal & symlink unit tests", "TESTED"],
            ["In-process + cross-process locking", "Thread & child-process `flock` tests", "TESTED"],
            ["Physical PYNQ-Z2 SRAM load via Python", "`m3-live-probe-001` & `002`, `rc=0`, 100%", "TESTED"],
            ["Visual LED0 blinking check (post-M3)", "No camera sensor attached to gateway", "PENDING HW"],
            ["Numato Mimas A7 support", "Hardware not present or tested", "PLANNED"],
            ["Persistent job queue & history", "Deferred to Milestone 4", "PLANNED"],
        ],
        col_ratios=[0.38, 0.42, 0.20],
        status_col=2,
    )

    rb.h2("Security Considerations")
    rb.bullets([
        "**Zero shell execution:** `subprocess.run` is always called with an approved list vector and `shell=False`.",
        "**Allowlisted boards and tool binary:** `board_id` must match an enabled profile; `openFPGALoader` is resolved via `shutil.which` without user-supplied binary paths or flags.",
        "**Path confinement:** All paths are canonicalized with `Path.resolve()` and verified inside `allowed_bitstream_dirs`, blocking `..` traversal and escaping symlinks.",
        "**Digest & format integrity:** Constant-time `hmac.compare_digest` checks optional SHA-256; header parsing rejects wrong-device bitstreams, truncated headers, non-`.bit` payloads, and oversized files (> 64 MiB).",
        "**Remaining hardening note:** `gateway/hardware/detector.py` still passes raw `openFPGALoader --detect` output containing NUL bytes; sanitizing `detector.py` output is tracked for Milestone 5. Local CLI has no user auth yet (added in Milestone 8).",
    ])

    rb.h2("Next Milestone")
    rb.p(
        "**Milestone 4 — Gateway Job Management:** Introduce a lightweight SQLite-backed local job store "
        "(`gateway/services/job_manager.py`) providing persistent UUID job records, FIFO per-board execution queues, "
        "per-job log retention, job history queries, startup recovery of interrupted `programming` jobs, and CLI integration."
    )

    pages = rb.render(str(out_path))
    print(f"Generated {out_path} ({pages} pages)")
    return out_path


if __name__ == "__main__":
    build_report()
