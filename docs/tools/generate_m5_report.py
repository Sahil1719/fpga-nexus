"""Generate FPGA_Nexus_Milestone_05_Board_Management.pdf."""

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


def draw_m5_states(ctx, x, y, w, h) -> None:
    draw_box(ctx, x + 14, y + 18, 92, 42, "HW Probe", "usb_detected &\njtag_detected", fill=BG_LIGHT, stroke=MUTED, title_size=7.4, sub_size=6.1)
    draw_box(ctx, x + 132, y + 18, 102, 42, "Operational", "offline | operational\n| fault", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.4, sub_size=6.1)
    draw_box(ctx, x + 260, y + 18, 108, 42, "Reservation", "unreserved | reserved\n(owner + TTL)", fill=BG_LIGHT, stroke=TEAL, title_size=7.4, sub_size=6.1)
    draw_box(ctx, x + 394, y + 18, 100, 42, "Programming", "idle | programming\n(active_job_id)", fill=BG_LIGHT, stroke=NAVY, title_size=7.4, sub_size=6.1)

    draw_arrow(ctx, x + 106, y + 39, x + 132, y + 39, MUTED)
    draw_arrow(ctx, x + 234, y + 39, x + 260, y + 39, NAVY_MID)
    draw_arrow(ctx, x + 368, y + 39, x + 394, y + 39, TEAL)

    draw_box(ctx, x + 124, y + 84, 260, 36, "Derived availability", "busy  >  unavailable (offline/fault)  >  reserved  >  available", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.6, sub_size=6.2)
    draw_arrow(ctx, x + 183, y + 60, x + 183, y + 84, NAVY_MID, dashed=True)
    draw_arrow(ctx, x + 314, y + 60, x + 314, y + 84, TEAL, dashed=True)
    draw_arrow(ctx, x + 444, y + 60, x + 360, y + 84, NAVY, dashed=True)


def build_report() -> Path:
    out_path = REPO_ROOT / "docs" / "milestone-reports" / "FPGA_Nexus_Milestone_05_Board_Management.pdf"
    meta = DocMeta(
        project="FPGA Nexus",
        report_title="Board Management & Availability Model",
        subtitle="Milestone 5: Separating Detection, Operational Health, Reservations, Busy & Fault States",
        milestone_label="Milestone 05 Report",
        document_id="FNX-M05-REV1",
        version="1.0",
        date_str="2026-12-19",
        status_label="TESTED (LIVE SCAN VERIFIED)",
        target_board="PYNQ-Z2 (xc7z020clg400-1)",
        extra_meta=[
            ("Store", "SQLite board_states table (data/gateway.db)"),
            ("Regression Tests", "35 / 35 passed (M3 + M4 + M5)"),
            ("Live Hardware Probe", "usb=true, jtag=true, op=operational, avail=available"),
            ("Detector Fix", "Sanitized embedded NUL bytes in detector.py"),
        ],
        cover_summary=(
            "Milestone 5 resolves the handover semantic limitation where `hardware_status: ready` conflated "
            "USB/JTAG presence with board availability. `BoardManager` (`gateway/services/board_manager.py`) "
            "now tracks detection, operational status, reservation ownership/TTL, programming activity, and "
            "explicit error states independently in SQLite, deriving `availability` deterministically. "
            "In addition, embedded NUL bytes emitted by `openFPGALoader --detect` are now sanitized inside "
            "`gateway/hardware/detector.py`. All 35 regression tests pass and live PYNQ-Z2 probing succeeded."
        ),
        cover_highlights=[
            ("Unit Tests", "35 / 35 PASS", "PASS"),
            ("State Axes", "6 Separate", "TESTED"),
            ("Live Probe", "operational", "TESTED"),
            ("NUL Sanitize", "Fixed", "TESTED"),
        ],
    )
    rb = ReportBuilder(meta)
    rb.h1("Milestone Objectives", "01")
    rb.bullets([
        "Separate `hardware_detected`, `operational_status`, `availability`, `reservation_state`, `programming_state`, and `error_state`.",
        "Default newly initialized boards to `offline` / `unavailable` until an actual USB+JTAG probe succeeds.",
        "Ensure USB-only detection without JTAG target match never marks a board `available`.",
        "Enforce reservation ownership, TTL auto-expiry, and protection against releasing a board mid-programming.",
        "Persist fault state across re-scans until explicitly cleared (`clear_error`).",
        "Sanitize embedded NUL bytes in `gateway/hardware/detector.py` raw output.",
    ])

    rb.h1("State Separation Model", "02")
    rb.diagram(136, draw_m5_states, "Figure 5.1 — Precedence rules mapping independent hardware, health, reservation, and job states to availability.")
    rb.table(
        ["Axis", "Allowed Values", "Meaning"],
        [
            ["`hardware_detected`", "`true` / `false`", "USB VID:PID AND JTAG FPGA model matched the board profile."],
            ["`operational_status`", "`offline` / `operational` / `fault`", "Health status; persistent fault overrides detection until cleared."],
            ["`reservation_state`", "`unreserved` / `reserved`", "Tracks `reservation_id`, `reserved_by`, `reserved_at`, `expires_at`."],
            ["`programming_state`", "`idle` / `programming`", "Tracks `active_job_id` during JTAG SRAM loading."],
            ["`error_state`", "`null` / `{code, message, timestamp}`", "Last explicit failure requiring operator/system clearance."],
            ["`availability`", "`available` / `reserved` / `busy` / `unavailable`", "Derived precedence: busy > unavailable > reserved > available."],
        ],
        col_ratios=[0.24, 0.34, 0.42],
        font_size=7.2,
    )

    rb.h1("Created & Modified Files", "03")
    rb.table(
        ["Path", "Action", "Summary"],
        [
            ["`gateway/services/board_manager.py`", "Created", "`BoardManager` SQLite state machine, TTL expiry, reserve/release, fault tracking."],
            ["`gateway/hardware/detector.py`", "Modified", "Sanitized `\\x00` bytes from combined `openFPGALoader --detect` output (1-line fix)."],
            ["`gateway/agent.py`", "Modified", "Added `board-status [--board] [--refresh]` CLI command."],
            ["`tests/test_m5_board_manager.py`", "Created", "4 unit tests verifying state separation, USB-only rejection, TTL/ownership, fault persistence."],
        ],
        col_ratios=[0.35, 0.14, 0.51],
    )

    rb.h1("Key Implementation Code", "04")
    bm_src = (REPO_ROOT / "gateway" / "services" / "board_manager.py").read_text(encoding="utf-8")
    rb.code(
        "\n".join(bm_src.splitlines()[120:168]),
        lang="python",
        caption="gateway/services/board_manager.py (lines 121-168) — Availability precedence and status serialization",
        start_line=121,
        font_size=6.2,
    )

    rb.h1("Test & Live Hardware Verification", "05")
    rb.table(
        ["Check", "Detail", "Result"],
        [
            ["`test_distinct_states_and_offline_default`", "Pre-scan board is `offline`/`unavailable`; post-scan `operational`/`available`", "PASS"],
            ["`test_usb_only_without_jtag_is_not_available`", "USB present + JTAG missing stays `unavailable`; reserve blocked", "PASS"],
            ["`test_reserve_protect_release_and_expiry`", "Blocks Bob reserving/releasing Alice's board; TTL expiry releases", "PASS"],
            ["`test_programming_state_and_fault_override_hardware_detection`", "Fault overrides clean re-scan until `clear_error()`", "PASS"],
            ["CLI `board-status --board pynq_z2 --refresh`", "Real PYNQ-Z2 detected and reported across all 6 axes", "TESTED"],
            ["NUL-byte check on `detector.scan_hardware()`", "`NUL present: False, detected: True, model: xc7z020`", "PASS"],
        ],
        col_ratios=[0.44, 0.40, 0.16],
        status_col=2,
        font_size=7.0,
    )
    rb.terminal(
        """$ python3 -m gateway.agent board-status --board pynq_z2 --refresh
{
    "board_id": "pynq_z2",
    "fpga_part": "xc7z020clg400-1",
    "usb_detected": true,
    "jtag_detected": true,
    "hardware_detected": true,
    "detected_fpga_model": "xc7z020",
    "operational_status": "operational",
    "reservation_state": "unreserved",
    "programming_state": "idle",
    "active_job_id": null,
    "error_state": null,
    "availability": "available"
}""",
        caption="Live PYNQ-Z2 board-status output (Milestone 5)",
        font_size=6.3,
    )

    rb.h1("Limitations & Next Milestone", "06")
    rb.bullets([
        "**Limitations:** Board reservations at the gateway layer are local primitives; centralized multi-user auth, session expiry, and cross-gateway reservation coordination are implemented in Milestones 6–8.",
        "**Next Milestone:** Milestone 6 — Gateway-Server Communication (`common/ws.py`, `gateway/services/remote_client.py`, and central server gateway endpoints over TLS `wss://` + `https://`).",
    ])

    pages = rb.render(str(out_path))
    print(f"Generated {out_path} ({pages} pages)")
    return out_path


if __name__ == "__main__":
    build_report()
