"""Generate FPGA_Nexus_Milestone_04_Job_Management.pdf."""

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


def draw_m4_arch(ctx, x, y, w, h) -> None:
    draw_box(ctx, x + 14, y + 26, 94, 44, "CLI / Remote", "jobs submit/list/\nstatus/logs/cancel", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.4, sub_size=6.1)
    draw_box(ctx, x + 134, y + 26, 120, 44, "GatewayJobManager", "Validation + UUIDv4\nFIFO Claim + Recovery", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.2, sub_size=6.1)
    draw_box(ctx, x + 280, y + 26, 102, 44, "Board Worker", "1 Thread / board\nSerialized Queue", fill=BG_LIGHT, stroke=TEAL, title_size=7.4, sub_size=6.1)
    draw_box(ctx, x + 408, y + 26, 90, 44, "FPGAProgrammer", "M3 Dual Lock +\nopenFPGALoader", fill=BG_LIGHT, stroke=NAVY, title_size=7.0, sub_size=6.1)

    draw_arrow(ctx, x + 108, y + 48, x + 134, y + 48, TEAL, "req")
    draw_arrow(ctx, x + 254, y + 48, x + 280, y + 48, NAVY_MID, "pop")
    draw_arrow(ctx, x + 382, y + 48, x + 408, y + 48, NAVY_MID, "run")

    draw_box(ctx, x + 134, y + 96, 248, 40, "SQLite WAL Store  (data/gateway.db)", "Tables: jobs (indexed board_id, status, created_at)  |  job_logs (FK cascade)", fill=(0.98, 0.98, 0.99), stroke=MUTED, title_size=7.2, sub_size=6.0)
    draw_arrow(ctx, x + 194, y + 70, x + 194, y + 96, MUTED, "ACID")
    draw_arrow(ctx, x + 331, y + 70, x + 331, y + 96, MUTED, "events")


def build_report() -> Path:
    out_path = REPO_ROOT / "docs" / "milestone-reports" / "FPGA_Nexus_Milestone_04_Job_Management.pdf"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    meta = DocMeta(
        project="FPGA Nexus",
        report_title="Gateway Job Management",
        subtitle="Milestone 4: SQLite WAL Job Store, FIFO Per-Board Queues, Logs & Crash Recovery",
        milestone_label="Milestone 04 Report",
        document_id="FNX-M04-REV1",
        version="1.0",
        date_str="2026-12-19",
        status_label="TESTED (HW VISUAL PENDING)",
        target_board="PYNQ-Z2 (xc7z020clg400-1)",
        extra_meta=[
            ("Storage Engine", "SQLite 3 (stdlib sqlite3, WAL mode, FK ON)"),
            ("Database Path", "data/gateway.db"),
            ("Unit Tests (M3+M4)", "31 / 31 passed (6.306 s)"),
            ("Live Hardware Job", "m4-live-001 PASS (rc=0, 5.85 s, 100.00%)"),
            ("LED0 Visual Check", "Requires user confirmation"),
        ],
        cover_summary=(
            "Milestone 4 adds persistent, crash-resilient job orchestration on top of the Milestone 3 "
            "`FPGAProgrammer`. A lightweight WAL-mode SQLite database (`data/gateway.db`) stores UUID-keyed "
            "programming jobs, full JSON results, and structured per-job lifecycle log events. Each supported "
            "board gets a single serialized FIFO worker thread so concurrent submissions never race on the "
            "same JTAG adapter. All 31 combined M3+M4 tests pass, and `m4-live-001` programmed the real "
            "PYNQ-Z2 cleanly through the new `gateway.agent jobs` CLI."
        ),
        cover_highlights=[
            ("Unit Tests", "31 / 31 PASS", "PASS"),
            ("Queue Order", "Strict FIFO", "TESTED"),
            ("Live Job Run", "m4-live-001 OK", "TESTED"),
            ("Crash Recovery", "Implemented", "TESTED"),
        ],
    )

    rb = ReportBuilder(meta)
    rb.h1("Milestone Objectives", "01")
    rb.bullets([
        "Persist jobs with unique validated UUID v4 / safe custom job IDs in a lightweight local store.",
        "Validate board allowlist and bitstream integrity at submission time, recording rejected submissions for auditability.",
        "Serialize execution per board using FIFO ordering (`ORDER BY rowid ASC`) and one worker thread per board.",
        "Track job lifecycle statuses (`queued`, `validating`, `programming`, `programmed`, `failed`, `cancelled`) and separate `hardware_test_status`.",
        "Retain structured per-job log events (`job_logs` table with foreign-key cascade).",
        "Support safe cancellation only for `queued` jobs (refusing to abort mid-programming JTAG writes).",
        "Recover stale `validating`/`programming` jobs left behind by an unclean restart (`gateway_restarted`).",
    ])

    rb.h1("Storage Selection & Architecture", "02")
    rb.p(
        "**Why SQLite (WAL mode) instead of flat JSON files?** SQLite ships in Python's stdlib (`sqlite3`), requires zero "
        "background daemon, guarantees ACID transactions across crashes, indexes `board_id`/`status`/`created_at`, and "
        "handles concurrent reader queries cleanly while a worker updates job state."
    )
    rb.diagram(152, draw_m4_arch, "Figure 4.1 — Milestone 4 job manager architecture and SQLite WAL persistence.")

    rb.h1("Created & Modified Files", "03")
    rb.table(
        ["Path", "Action", "Summary"],
        [
            ["`gateway/services/job_manager.py`", "Created", "`GatewayJobManager`, SQLite WAL schema, FIFO worker loop, cancellation, recovery, logs."],
            ["`gateway/agent.py`", "Modified", "Added `jobs` subcommand group (`submit`, `list`, `status`, `logs`, `cancel`, `run-next`)."],
            ["`tests/test_m4_job_manager.py`", "Created", "7 unit tests covering FIFO, serialization, persistence, validation failure, cancel, recovery."],
            ["`data/gateway.db`", "Runtime", "SQLite store created during live CLI tests (`m4-cancel-001`, `m4-live-001`)."],
        ],
        col_ratios=[0.35, 0.14, 0.51],
    )

    rb.h1("Key Implementation Code", "04")
    jm_src = (REPO_ROOT / "gateway" / "services" / "job_manager.py").read_text(encoding="utf-8")
    rb.code(
        "\n".join(jm_src.splitlines()[72:127]),
        lang="python",
        caption="gateway/services/job_manager.py (lines 73-127) — SQLite WAL schema for jobs and job_logs",
        start_line=73,
        font_size=6.2,
    )
    rb.code(
        "\n".join(jm_src.splitlines()[368:414]),
        lang="python",
        caption="gateway/services/job_manager.py (lines 369-414) — Atomic FIFO claim transaction",
        start_line=369,
        font_size=6.2,
    )

    rb.h1("Debugging & Fixes", "05")
    rb.table(
        ["Issue", "Symptom", "Fix"],
        [
            ["Unused kwarg in test", "`_make_manager(on_job_event=None)` mismatch", "Removed unused argument and assigned callback directly on manager instance."],
            ["Null column leak in `_row_to_dict`", "`result_json: null` remained in dict alongside `result: null` when DB column was NULL", "Replaced conditional `pop` with unconditional `d.pop('result_json', None)` and `d.pop('metadata_json', None)`."],
        ],
        col_ratios=[0.24, 0.36, 0.40],
    )

    rb.h1("Testing & Physical Verification", "06")
    rb.table(
        ["Test / Check", "Scope", "Result"],
        [
            ["`test_fifo_queue_and_logs_and_persistence`", "FIFO order, log chain, reopen DB", "PASS"],
            ["`test_background_worker_serializes_concurrent_submissions`", "4 concurrent jobs, `max_concurrent == 1`", "PASS"],
            ["`test_validation_rejection_recorded_and_raises`", "Rejects `mimas_a7`, persists failure", "PASS"],
            ["`test_duplicate_and_invalid_job_id`", "Rejects duplicate and `../evil`", "PASS"],
            ["`test_cancel_queued_and_reject_cancel_completed`", "Safe cancel rules + `JobNotFoundError`", "PASS"],
            ["`test_failure_status_and_logs`", "Nonzero exit captured with ERROR log", "PASS"],
            ["`test_recover_interrupted_jobs`", "Stale `programming` -> `gateway_restarted`", "PASS"],
            ["CLI `jobs submit` + `jobs cancel m4-cancel-001`", "Live local SQLite queue cancel", "PASS"],
            ["CLI `jobs submit --run` (`m4-live-001`)", "Real PYNQ-Z2 SRAM load (`rc=0`, 5.85 s)", "TESTED"],
            ["Visual LED0 blink check (`m4-live-001`)", "No camera on gateway", "PENDING HW"],
        ],
        col_ratios=[0.48, 0.36, 0.16],
        status_col=2,
        font_size=7.0,
    )
    rb.terminal(
        """$ python3 -m gateway.agent jobs submit --board pynq_z2 \\
    --bitstream projects/pynq_blink/nexus_blink.bit \\
    --job-id m4-live-001 \\
    --expected-sha256 7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747 --run
  status:               "programmed"
  hardware_test_status: "requires_user_confirmation"
  return_code:          0
  duration_ms:          5846.37
  stdout: Load SRAM: 100.00% / Done

$ python3 -m gateway.agent jobs logs m4-live-001
  1. [INFO]  queued             Queued for board 'pynq_z2' (nexus_blink.bit)
  2. [INFO]  started            Claimed job from queue for board 'pynq_z2'
  3. [INFO]  status:validating  Validating board profile and bitstream
  4. [INFO]  status:programming Executing openFPGALoader (sram)
  5. [INFO]  status:programmed  Transitioned to programmed
  6. [INFO]  finished           Completed with status 'programmed' (return_code=0)""",
        caption="Captured live M4 CLI job execution and persistent lifecycle event log",
        font_size=6.3,
    )

    rb.h1("Security, Limitations & Next Milestone", "07")
    rb.bullets([
        "**Security:** Job IDs restricted to `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`. All SQL uses parameterized placeholders (`?`) — zero string interpolation of user input.",
        "**Limitations:** Single local gateway DB; no user authentication or remote board reservation ownership yet (added in Milestones 5 and 8).",
        "**Next Milestone:** Milestone 5 — Board Management (`gateway/services/board_manager.py`), explicitly separating `hardware_detected`, `operational_status`, `availability`, `reservation_state`, `programming_state`, and `error_state`.",
    ])

    pages = rb.render(str(out_path))
    print(f"Generated {out_path} ({pages} pages)")
    return out_path


if __name__ == "__main__":
    build_report()
