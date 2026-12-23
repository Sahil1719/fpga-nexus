"""Generate Milestone 6, 7, 8, 9 PDF reports and the project-wide Master Technical Report."""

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

OUT_DIR = REPO_ROOT / "docs" / "milestone-reports"


def _draw_m6_diag(ctx, x, y, w, h) -> None:
    draw_box(ctx, x + 16, y + 20, 128, 46, "GatewayRemoteClient", "Outbound-only WSS +\nHTTPS (no open ports)", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.2, sub_size=6.0)
    draw_box(ctx, x + 196, y + 20, 118, 46, "NexusServer", "TLS 1.2+ :8443\n/ws/gateway + /api/v1", fill=BG_LIGHT, stroke=NAVY, title_size=7.4, sub_size=6.0)
    draw_box(ctx, x + 366, y + 20, 124, 46, "Single-Thread Outbox", "queue.Queue per socket\nNo SSL r/w race", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.1, sub_size=6.0)
    draw_arrow(ctx, x + 144, y + 36, x + 196, y + 36, TEAL, "wss://")
    draw_arrow(ctx, x + 196, y + 52, x + 144, y + 52, NAVY_MID, "job_assign")
    draw_arrow(ctx, x + 314, y + 43, x + 366, y + 43, MUTED, "drain")

    draw_box(ctx, x + 16, y + 92, 128, 36, "Board/Job Services", "Refresh + Download\nSHA-256 + Program", fill=BG_LIGHT, stroke=MUTED, title_size=7.2, sub_size=6.0)
    draw_box(ctx, x + 196, y + 92, 150, 36, "Exponential Reconnect", "0.2s -> 15s backoff\nRe-register + dispatch queue", fill=(0.98, 0.98, 0.99), stroke=TEAL, title_size=7.1, sub_size=6.0)
    draw_arrow(ctx, x + 80, y + 66, x + 80, y + 92, MUTED)
    draw_arrow(ctx, x + 255, y + 66, x + 255, y + 92, TEAL, dashed=True)


def _draw_m9_e2e_diag(ctx, x, y, w, h) -> None:
    bh = 42
    r1 = y + 18
    r2 = y + 90
    draw_box(ctx, x + 14, r1, 100, bh, "Host PC", "Build .bit locally\n(Yosys/nextpnr)", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.4, sub_size=6.0)
    draw_box(ctx, x + 142, r1, 108, bh, "NexusHostClient", "Local .bit check +\nSHA-256 + HTTPS", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.1, sub_size=6.0)
    draw_box(ctx, x + 278, r1, 110, bh, "Central Server", "Auth + Reserve +\nValidate + Dispatch", fill=BG_LIGHT, stroke=NAVY, title_size=7.2, sub_size=6.0)
    draw_box(ctx, x + 414, r1, 82, bh, "Audit / DB", "SQLite WAL\nHashed tokens", fill=(0.98, 0.98, 0.99), stroke=MUTED, title_size=7.0, sub_size=6.0)
    draw_arrow(ctx, x + 114, r1 + 21, x + 142, r1 + 21, TEAL)
    draw_arrow(ctx, x + 250, r1 + 21, x + 278, r1 + 21, NAVY_MID, "HTTPS")
    draw_arrow(ctx, x + 388, r1 + 21, x + 414, r1 + 21, MUTED, dashed=True)

    draw_box(ctx, x + 278, r2, 110, bh, "Gateway Client", "Outbound WSS +\nHTTPS .bit fetch", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.1, sub_size=6.0)
    draw_box(ctx, x + 142, r2, 108, bh, "Job + Programmer", "FIFO + dual lock\nshell=False", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.0, sub_size=6.0)
    draw_box(ctx, x + 14, r2, 100, bh, "PYNQ-Z2 FPGA", "XC7Z020 SRAM\n100.00% Done", fill=(0.89, 0.97, 0.92), stroke=(0.09, 0.50, 0.26), title_size=7.2, sub_size=6.0)
    draw_arrow(ctx, x + 333, r1 + bh, x + 333, r2, TEAL, "WSS")
    draw_arrow(ctx, x + 278, r2 + 21, x + 250, r2 + 21, NAVY_MID, "job")
    draw_arrow(ctx, x + 142, r2 + 21, x + 114, r2 + 21, (0.09, 0.50, 0.26), "JTAG")


def build_m6() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_06_Gateway_Server_Communication.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Gateway-Server Communication",
            subtitle="Milestone 6: Outbound Authenticated RFC 6455 WSS Control & HTTPS Bitstream Transfer",
            milestone_label="Milestone 06 Report",
            document_id="FNX-M06-REV1",
            version="1.0",
            date_str="2026-12-19",
            status_label="TESTED (TLS 1.2+ LOOPBACK)",
            extra_meta=[
                ("Transport", "Pure-stdlib RFC 6455 WSS + HTTPS (TLS >= 1.2)"),
                ("Auth", "Pre-provisioned Bearer token (SHA-256 hashed in DB)"),
                ("Inbound Gateway Ports", "None required (outbound-initiated)"),
                ("Test Suite", "44 / 44 combined tests PASS"),
            ],
            cover_summary=(
                "Milestone 6 connects the lightweight gateway to the central coordination server over an "
                "outbound-only authenticated TLS WebSocket (`wss://`) control channel paired with authenticated "
                "`https://` binary bitstream transfer. Zero third-party web frameworks were added. During live "
                "TLS testing, a real concurrent `ssl.SSLSocket` read/write race was discovered and eliminated "
                "using single-thread socket ownership with thread-safe per-connection outbox queues."
            ),
            cover_highlights=[
                ("WSS Transport", "RFC 6455 TLS", "TESTED"),
                ("Open GW Ports", "0 Inbound", "PASS"),
                ("SSL Race Fix", "Outbox Queue", "TESTED"),
                ("Reconnect Test", "Auto Backoff", "PASS"),
            ],
        )
    )
    rb.h1("Objectives & Architecture", "01")
    rb.bullets([
        "Initiate outbound authenticated `wss://` connection from gateway so home/lab NATs need no inbound port forwarding.",
        "Support gateway registration, periodic heartbeats, hardware status publishing, `job_assign` dispatch, `job_update` progress, and `job_result` reporting.",
        "Transfer `.bit` payloads via authenticated HTTPS with streaming size cap and SHA-256 verification before local execution.",
        "Reconnect automatically with exponential backoff (`0.2 s` -> `15 s`) and re-dispatch queued jobs on reconnect.",
        "Expose zero arbitrary shell execution message types — unknown JSON types are safely ignored.",
    ])
    rb.diagram(146, _draw_m6_diag, "Figure 6.1 — Outbound WSS control channel, HTTPS transfer, and single-thread SSL outbox design.")

    rb.h1("Files Created & Modified", "02")
    rb.table(
        ["Path", "Action", "Role"],
        [
            ["`common/security.py`", "Created", "`scrypt` password hashing, token generation/SHA-256 hashing, X.509 dev cert helper."],
            ["`common/ws.py`", "Created", "Pure-stdlib RFC 6455 client/server framing (masking, PING/PONG, CLOSE, 1 MiB cap)."],
            ["`gateway/services/remote_client.py`", "Created", "`GatewayRemoteClient` outbound WSS agent, HTTPS fetcher, outbox queue, reconnect."],
            ["`server/app.py`", "Created", "`NexusServer` TLS 1.2+ HTTP/1.1 + WebSocket upgrade server and outbox dispatcher."],
            ["`server/main.py`", "Created", "CLI launcher (`--provision-gateway`, `--create-admin`, `--dev-self-signed`)."],
            ["`gateway/agent.py`", "Modified", "Added `run-agent` subcommand to launch outbound gateway daemon."],
            ["`tests/test_m6_gateway_server.py`", "Created", "TLS rejection, registration, heartbeat, status, drop & auto-reconnect tests."],
        ],
        col_ratios=[0.36, 0.14, 0.50],
    )

    rb.h1("Critical Debugging Finding: SSLSocket Concurrency Race", "03")
    rb.callout(
        "WARNING",
        "Real Race Caught During Live Hardware E2E",
        "Initial mocked unit tests passed, but the first live physical PYNQ-Z2 E2E run timed out after 30 s "
        "because the worker thread called `ws.send_json(...)` while the main loop held `ws.recv_json(timeout=0.5)` "
        "on the same `ssl.SSLSocket`. OpenSSL is not safe for simultaneous `SSL_read`/`SSL_write` across threads "
        "with mutating socket timeouts. **Fix:** Introduced thread-safe `queue.Queue` outboxes on both "
        "`GatewayRemoteClient` and `NexusServer`; only the owning socket loop ever reads or writes the TLS socket. "
        "Re-test passed all 44 unit tests and completed real hardware programming in 5.90 s."
    )

    rb.h1("Verification Summary", "04")
    rb.table(
        ["Test", "Evidence", "Result"],
        [
            ["`test_unauthenticated_gateway_ws_rejected`", "Invalid Bearer token returns HTTP 401 before upgrade", "PASS"],
            ["`test_outbound_wss_register_heartbeat_status_and_reconnect`", "Registers `pynq_z2`, advances heartbeat, survives forced socket drop (`connection_count >= 2`), marks offline on stop", "PASS"],
            ["Live TLS E2E loopback (`gw-hp280-01`)", "Connected over `wss://`, received `job_assign`, fetched 4,045,667 B `.bit` over `https://`, returned `job_result`", "TESTED"],
        ],
        col_ratios=[0.42, 0.42, 0.16],
        status_col=2,
    )
    rb.h1("Security & Limitations", "05")
    rb.bullets([
        "Gateway auth tokens are stored strictly as SHA-256 hashes in `gateways.token_hash`; TLS enforces `TLSv1.2` minimum.",
        "Control frames are capped at 1 MiB (`DEFAULT_MAX_FRAME_BYTES`) and strictly reject unmasked client frames / masked server frames.",
        "Verified on localhost TLS loopback with self-signed X.509 cert; multi-host LAN/WAN deployment with CA-issued certificates is not yet tested.",
    ])
    rb.render(str(out))
    return out


def build_m7() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_07_Host_Server_Communication.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Host-Server Communication",
            subtitle="Milestone 7: Host Registration, Local Validation, Raw Binary Upload & Status Retrieval",
            milestone_label="Milestone 07 Report",
            document_id="FNX-M07-REV1",
            version="1.0",
            date_str="2026-12-19",
            status_label="TESTED (TLS 1.2+ LOOPBACK)",
            extra_meta=[
                ("Build Location", "host_pc_only (no server/gateway synthesis)"),
                ("Upload Format", "Raw application/octet-stream (0% base64 overhead)"),
                ("Integrity", "Dual SHA-256 + Xilinx .bit header check (host & server)"),
                ("Test Suite", "3 / 3 M7 tests PASS (44 / 44 total)"),
            ],
            cover_summary=(
                "Milestone 7 delivers the host-side Python API and CLI (`host/client.py`) plus the central "
                "server's host registration, bitstream upload, and job retrieval endpoints. Consistent with "
                "the core architectural invariant, synthesis, place-and-route, and bitstream generation stay "
                "exclusively on the user's host PC (`build_location: host_pc_only`). Uploaded `.bit` binaries "
                "are validated both locally on the host and independently on the server before staging."
            ),
            cover_highlights=[
                ("Build Invariant", "Host PC Only", "PASS"),
                ("Upload Codec", "Raw Binary", "TESTED"),
                ("Integrity Check", "Host + Server", "PASS"),
                ("M7 Tests", "3 / 3 PASS", "PASS"),
            ],
        )
    )
    rb.h1("API Endpoints & Architecture", "01")
    rb.table(
        ["Method / Path", "Auth", "Purpose"],
        [
            ["`POST /api/v1/hosts/register`", "User Bearer", "Register host workstation metadata; returns `build_location: host_pc_only`."],
            ["`GET /api/v1/boards`", "User Bearer", "List boards with detection, operational health, reservation, and availability."],
            ["`POST /api/v1/jobs`", "User Bearer + Owner", "Raw binary `.bit` upload with `X-Board-Id`, `X-Filename`, `X-Bitstream-SHA256`, `X-Host-Id`."],
            ["`GET /api/v1/jobs`", "User Bearer", "List caller's jobs (admin lists all)."],
            ["`GET /api/v1/jobs/{job_id}`", "User Bearer + Owner", "Retrieve job status, return code, and full programming result."],
            ["`GET /api/v1/gateway/jobs/{job_id}/bitstream`", "Gateway Bearer", "Authenticated download of assigned `.bit` binary for the target gateway."],
        ],
        col_ratios=[0.38, 0.20, 0.42],
        font_size=7.0,
    )
    rb.h1("Created Files & Debugging Fix", "02")
    rb.bullets([
        "`host/__init__.py` & `host/client.py`: `NexusHostClient` and CLI (`boards`, `reserve`, `release`, `submit --wait`, `status`).",
        "`tests/test_m7_host_server.py`: Tests host registration, offline-gateway queueing, wrong-part/bad-SHA rejection, and absence of synthesis endpoint (`404`).",
        "**Bug caught & fixed during M7 testing:** Server staging filename `{job_id}.bit.tmp` had extension `.tmp`, which `validate_bitstream_file()` rightly rejected (`invalid_extension`). Renamed staging file to `.{job_id}.uploading.bit` before atomic `replace()` so strict `.bit` allowlisting remains intact.",
    ])
    rb.h1("Verification Results", "03")
    rb.table(
        ["Test", "Expected & Verified Outcome", "Result"],
        [
            ["`test_host_register_and_valid_upload_stays_queued_offline_gw`", "Registers host, verifies SHA-256 round-trip, queues safely while gateway offline", "PASS"],
            ["`test_server_rejects_bad_sha256_and_wrong_part`", "Returns HTTP 400 for `xc7a50tcsg324-1` and mismatched SHA-256 digest", "PASS"],
            ["`test_no_synthesis_endpoint_on_server`", "`POST /api/v1/synthesize` returns HTTP 404 (no build workload on server)", "PASS"],
        ],
        col_ratios=[0.44, 0.40, 0.16],
        status_col=2,
    )
    rb.h1("Limitations & Next Milestone", "04")
    rb.bullets([
        "Host client is currently CLI/API only; no graphical web frontend yet.",
        "Uploaded `.bit` files remain on disk under `data/server/bitstreams/`; automated retention/cleanup policy is planned for future hardening.",
        "Next milestone: Milestone 8 — Authentication and FPGA Reservation.",
    ])
    rb.render(str(out))
    return out


def build_m8() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_08_Authentication_Reservation.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Authentication & FPGA Reservation",
            subtitle="Milestone 8: scrypt Auth, Hashed Sessions, TTL Reservations, Ownership Isolation & Audit Log",
            milestone_label="Milestone 08 Report",
            document_id="FNX-M08-REV1",
            version="1.0",
            date_str="2026-12-19",
            status_label="TESTED (SECURITY VERIFIED)",
            extra_meta=[
                ("Password KDF", "scrypt (N=16384, r=8, p=1, 16 B random salt)"),
                ("Session Storage", "SHA-256 hashed tokens only (revoked on logout)"),
                ("Reservation Lock", "SQLite partial UNIQUE index (1 active / board)"),
                ("M8 Tests", "3 / 3 PASS (44 / 44 total)"),
            ],
            cover_summary=(
                "Milestone 8 hardens multi-user access control across the central server. User passwords "
                "are stored as salted `scrypt` hashes, bearer session tokens are stored solely as SHA-256 "
                "digests with TTL expiry and logout revocation, and a SQLite partial unique index guarantees "
                "at most one active reservation per FPGA board. Cross-user protection ensures Bob cannot "
                "reserve, release, program, or inspect Alice's reserved board or jobs, with denied actions "
                "recorded in the admin-only `audit_log`."
            ),
            cover_highlights=[
                ("Password Hash", "scrypt + Salt", "PASS"),
                ("Token Store", "SHA-256 Only", "PASS"),
                ("Board Locking", "UNIQUE Active", "PASS"),
                ("Cross-User Test", "All Denied", "PASS"),
            ],
        )
    )
    rb.h1("Security Controls Implemented", "01")
    rb.table(
        ["Control", "Implementation Detail", "Status"],
        [
            ["Password hashing", "`hashlib.scrypt` (`N=16384, r=8, p=1`), random 16-byte salt, `hmac.compare_digest` verify", "TESTED"],
            ["Session tokens", "32-byte `secrets.token_urlsafe`, stored as SHA-256 hash in `sessions`; TTL + logout revoke", "TESTED"],
            ["Role separation", "`user` vs `admin` (`GET /api/v1/audit` requires `admin`; users view only own jobs)", "TESTED"],
            ["Single-owner reservation", "SQLite partial unique index `ON reservations(board_id) WHERE status = 'active'`", "TESTED"],
            ["Expiry cleanup", "On-demand sweep on every read/write + background 30 s cleanup thread for reservations & sessions", "TESTED"],
            ["Release guard", "Blocks releasing a board while any job is `queued`/`dispatched`/`validating`/`programming`", "TESTED"],
            ["Audit trail", "`audit_log` records registrations, logins, denials, reserves, releases, WS events, job completions", "TESTED"],
        ],
        col_ratios=[0.24, 0.60, 0.16],
        status_col=2,
        font_size=7.0,
    )
    rb.h1("Verification Matrix", "02")
    rb.table(
        ["Test", "Assertions Verified", "Result"],
        [
            ["`test_unauthenticated_and_bad_password_and_hashed_storage`", "401 anon & bad password; DB stores `scrypt$...` and SHA-256 token hash only", "PASS"],
            ["`test_cross_user_reservation_job_isolation_and_audit`", "Blocks submit without reserve (403), Bob reserve (409), Bob release (403), Bob submit (403), Bob read job (403), busy release (409), non-admin audit (403); admin sees denied audit row", "PASS"],
            ["`test_logout_revocation_and_reservation_expiry`", "Expired reservation auto-swept allowing Bob to reserve; Alice's logged-out token returns 401", "PASS"],
        ],
        col_ratios=[0.40, 0.44, 0.16],
        status_col=2,
        font_size=7.0,
    )
    rb.h1("Limitations & Next Milestone", "03")
    rb.bullets([
        "No rate limiting / brute-force lockout on `/api/v1/auth/login` yet (recommended before public Internet exposure).",
        "Self-registration is enabled by default for development/testing; pass `allow_self_register=False` in controlled lab deployments.",
        "Next milestone: Milestone 9 — End-to-End Remote FPGA Access verification.",
    ])
    rb.render(str(out))
    return out


def build_m9() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_09_End_to_End_Remote_Access.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="End-to-End Remote FPGA Access",
            subtitle="Milestone 9: Complete Verified Workflow — Host -> Server -> Gateway -> Physical PYNQ-Z2",
            milestone_label="Milestone 09 Report",
            document_id="FNX-M09-REV2",
            version="1.1",
            date_str="2026-12-19",
            status_label="PASS (HW + VISUAL CONFIRMED)",
            target_board="PYNQ-Z2 (xc7z020clg400-1)",
            extra_meta=[
                ("Full Test Suite", "44 / 44 passed (27.037 s)"),
                ("Live E2E Job ID", "673a8e33-efde-4c5f-9677-f8596e1991f7"),
                ("Bitstream", "nexus_blink.bit (4,045,667 B, SHA-256 verified)"),
                ("Physical SRAM Load", "100.00% Done, rc=0, 5.90 s"),
                ("Hardware Test Status", "passed_user_visual_confirmation"),
                ("LED0 Visual Check", "PASSED — ~1 Hz blinking observed by user"),
                ("Network Scope", "Localhost TLS 1.2+ loopback (WAN not yet deployed)"),
            ],
            cover_summary=(
                "Milestone 9 validates the complete FPGA Nexus remote access pipeline end to end over localhost "
                "TLS 1.2+ loopback: host authentication and registration, live gateway board publishing, "
                "single-owner reservation, raw binary upload with dual SHA-256 and Xilinx `.bit` header "
                "verification, outbound WSS dispatch, authenticated HTTPS bitstream download, SQLite job "
                "execution, physical `openFPGALoader` SRAM programming of the connected PYNQ-Z2, result "
                "delivery back to the host, and clean board release. Following job "
                "`673a8e33-efde-4c5f-9677-f8596e1991f7`, the user physically confirmed LED0 blinking at "
                "approximately 1 Hz (`passed_user_visual_confirmation`)."
            ),
            cover_highlights=[
                ("All Tests", "44 / 44 PASS", "PASS"),
                ("Live E2E HW", "100.00% Done", "TESTED"),
                ("Load Time", "5.90 s", "TESTED"),
                ("LED0 Visual", "PASSED (~1 Hz)", "PASS"),
            ],
        )
    )
    rb.h1("End-to-End Architecture", "01")
    rb.diagram(152, _draw_m9_e2e_diag, "Figure 9.1 — Complete verified FPGA Nexus remote access data and control flow.")

    rb.h1("Automated & Live Hardware Verification", "02")
    rb.p(
        "The full automated regression suite (`python3 -m unittest discover -s tests -p 'test_m*.py' -v`) passed "
        "**44 / 44 tests in 27.037 s** using real TLS sockets and mocked `openFPGALoader`. Subsequently, a dedicated "
        "live end-to-end TLS loopback script exercised the exact same code path with the **real** `/usr/bin/openFPGALoader` "
        "**programming the physical PYNQ-Z2** (`0403:6010`)."
    )
    rb.terminal(
        """{
  "host_build_location": "host_pc_only",
  "board_before_reserve": "available",
  "board_reserved_by": "sahil",
  "dispatched_over_wss": true,
  "job_id": "673a8e33-efde-4c5f-9677-f8596e1991f7",
  "status": "programmed",
  "hardware_test_status": "requires_user_confirmation",
  "return_code": 0,
  "sha256": "7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747",
  "size_bytes": 4045667,
  "duration_ms": 5896.53,
  "loader_stdout": "empty\\nJtag frequency : requested 6.00MHz -> real 6.00MHz\\nOpen file DONE\\nParse file DONE\\nload program\\nLoad SRAM: [===================================================] 100.00%\\nDone",
  "board_after_release": "available"
}""",
        caption="Preserved original captured output at programming time (before human LED0 observation)",
        font_size=6.2,
    )
    rb.h2("Post-Programming Hardware Execution Confirmation")
    rb.table(
        ["Verification Item", "Recorded Evidence", "Status"],
        [
            ["Original loader status (at runtime)", "`requires_user_confirmation` preserved verbatim above (exit code `0`, SRAM 100.00%).", "TESTED"],
            ["Updated hardware test status", "`passed_user_visual_confirmation` (updated 2026-12-19 16:47 IST after observation).", "PASS"],
            ["LED0 visual confirmation", "User physically observed LED0 on the PYNQ-Z2 blinking at approximately **1 Hz**.", "PASS"],
            ["Volatile SRAM readback", "Not performed (`openFPGALoader` does not read back general SRAM).", "NOT TESTED"],
            ["Network deployment scope", "Verified over **localhost TLS 1.2+ loopback** only; WAN/NAT deployment pending.", "PARTIAL"],
        ],
        col_ratios=[0.28, 0.56, 0.16],
        status_col=2,
        font_size=6.9,
    )
    rb.callout(
        "IMPORTANT",
        "Preserved Audit Evidence & Network Scope Boundary",
        "The raw JSON block above and all gateway logs (`data/logs/programming.log`, `data/gateway.db`) are preserved "
        "unchanged from execution time. The hardware test status is updated to `passed_user_visual_confirmation` "
        "solely on the basis of the user's explicit physical observation of LED0 blinking at ~1 Hz. "
        "Networking verification remains **localhost TLS 1.2+ loopback** with a self-signed X.509 certificate; "
        "multi-machine WAN deployment has **not** been completed."
    )

    rb.h1("Remaining Roadmap / Future Work", "03")
    rb.bullets([
        "Initialize Git repository (with user approval) and commit milestones cleanly.",
        "Deploy central server on a separate host with CA-issued TLS certificates and login rate limiting (WAN deployment not yet completed).",
        "Build web frontend UI (optional) wrapping the existing REST API.",
        "Add Numato Mimas A7 board profile **only after** testing on physical Mimas A7 hardware.",
        "Add automated bitstream retention/cleanup and optional automated UART/GPIO/camera self-test harness.",
    ])
    rb.render(str(out))
    return out


def build_master() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Master_Technical_Report.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Master Technical Report",
            subtitle="Consolidated Architecture, Verification Evidence & Milestone Status (Milestones 0–9)",
            milestone_label="Master Technical Record",
            document_id="FNX-MASTER-REV2",
            version="1.1",
            date_str="2026-12-19",
            status_label="M3-M9 COMPLETE (HW CONFIRMED)",
            target_board="PYNQ-Z2 (xc7z020clg400-1) — Verified",
            extra_meta=[
                ("Milestones Covered", "M0–M2 (Handover) + M3–M9 (Implemented & Verified)"),
                ("Total Automated Tests", "44 / 44 PASS (27.037 s)"),
                ("Live Physical E2E", "Job 673a8e33... PASS (100.00%, 5.90 s, LED0 ~1 Hz)"),
                ("Hardware Test Status", "passed_user_visual_confirmation"),
                ("Network Scope", "Localhost TLS 1.2+ loopback (WAN not yet deployed)"),
                ("Toolchain Build Location", "Host PC only (lightweight server & gateway)"),
            ],
            cover_summary=(
                "Master consolidated technical record for **FPGA Nexus**, an open-source remote FPGA access "
                "platform. Documents every completed milestone from open-source Xilinx 7-series bitstream "
                "generation (handover M0–M2) through safe automated programming (M3), SQLite job queues (M4), "
                "6-axis board state modeling (M5), outbound TLS WSS gateway communication (M6), host client "
                "API (M7), scrypt auth and reservations (M8), and live physical PYNQ-Z2 end-to-end remote "
                "programming over localhost TLS 1.2+ loopback with user-confirmed ~1 Hz LED0 blinking (M9)."
            ),
            cover_highlights=[
                ("Milestones", "M0 – M9", "COMPLETE"),
                ("Unit / TLS Tests", "44 / 44 PASS", "PASS"),
                ("LED0 Physical", "PASSED (~1 Hz)", "PASS"),
                ("WAN / Mimas A7", "Planned Only", "PLANNED"),
            ],
        )
    )
    rb.h1("Project Overview & Core Invariant", "01")
    rb.p(
        "FPGA Nexus lets remote users build Verilog bitstreams locally using open-source tools (Yosys 0.71, "
        "`nextpnr-himbaechel`, `fpga-as`) and program physical FPGA hardware via a central coordination server "
        "and lightweight edge gateway. **Synthesis, place-and-route, and bitstream generation always happen on "
        "the user's host PC.**"
    )
    rb.diagram(152, _draw_m9_e2e_diag, "Figure 1 — Consolidated FPGA Nexus distributed architecture.")

    rb.h1("Milestone Status Matrix", "02")
    rb.table(
        ["Milestone", "Deliverable", "Report PDF", "Status"],
        [
            ["M0–M2", "Toolchain, Yosys, nextpnr (282.65 MHz est.), `fpga-as`, `bitread`, USB/JTAG, manual PYNQ-Z2 blink", "Pre-handover", "TESTED"],
            ["M3", "Safe allowlisted `FPGAProgrammer`, dual lock, `.bit` parser, CLI", "`..._03_Automated_Programming.pdf`", "TESTED"],
            ["M4", "SQLite WAL `GatewayJobManager`, FIFO queue, logs, crash recovery", "`..._04_Job_Management.pdf`", "TESTED"],
            ["M5", "6-axis `BoardManager` + `detector.py` NUL sanitization", "`..._05_Board_Management.pdf`", "TESTED"],
            ["M6", "Outbound TLS `wss://` + HTTPS `GatewayRemoteClient` + `NexusServer`", "`..._06_Gateway_Server_Communication.pdf`", "TESTED"],
            ["M7", "Host API/CLI (`NexusHostClient`), raw binary upload, SHA-256 check", "`..._07_Host_Server_Communication.pdf`", "TESTED"],
            ["M8", "`scrypt` auth, hashed tokens, unique active reservation, audit log", "`..._08_Authentication_Reservation.pdf`", "TESTED"],
            ["M9", "Full localhost TLS loopback E2E + live PYNQ-Z2 SRAM load (`rc=0`) + LED0 ~1 Hz (`passed_user_visual_confirmation`)", "`..._09_End_to_End_Remote_Access.pdf`", "PASS"],
            ["Future", "Multi-host WAN deploy, CA certs, web UI, Mimas A7 HW test, optional automated self-test", "—", "PLANNED"],
        ],
        col_ratios=[0.14, 0.43, 0.29, 0.14],
        status_col=3,
        font_size=6.8,
    )

    rb.h1("Key Issues Caught & Resolved", "03")
    rb.table(
        ["Milestone", "Issue", "Root Cause & Fix"],
        [
            ["M3", "NUL bytes in `openFPGALoader` stdout", "Stripped `\\x00` in `_default_command_runner()` (and `detector.py` in M5)."],
            ["M3", "`ResourceWarning` in flock test", "Closed `Popen.stdout` in `finally`; re-ran cleanly."],
            ["M4", "`result_json: null` leak in dict", "Replaced conditional `pop` with unconditional `pop(..., None)`."],
            ["M5", "Diagram caption clipped table header", "Measured wrapped caption height dynamically in `pdf_builder.py`."],
            ["M7", "Temp upload rejected (`.tmp`)", "Renamed staging file to `.{job_id}.uploading.bit` before atomic `replace()`."],
            ["M9", "Live E2E TLS 30 s timeout", "Replaced concurrent cross-thread `ssl.SSLSocket` r/w with single-thread outbox queues on both client and server."],
        ],
        col_ratios=[0.14, 0.31, 0.55],
        font_size=7.0,
    )

    rb.h1("Verified Hardware & Test Evidence", "04")
    rb.bullets([
        "**Regression Suite:** 44 / 44 unit & TLS integration tests pass (`python3 -m unittest discover -s tests -p 'test_m*.py' -v`, `27.037 s`).",
        "**Physical PYNQ-Z2 SRAM loads executed in this session:** `m3-live-probe-001` (5.61 s), `m3-live-probe-002` (5.61 s), `m4-live-001` (5.85 s), and M9 TLS loopback E2E `673a8e33-efde-4c5f-9677-f8596e1991f7` (5.90 s) — all `Load SRAM: 100.00%`, `Done`, `return_code: 0`.",
        "**Milestone 9 Hardware Execution Confirmation:** Original runtime JSON emitted `requires_user_confirmation` (preserved unchanged in the M9 report and logs). Following explicit physical observation on 2026-12-19, the user confirmed **LED0 blinking at approximately 1 Hz** (`hardware_test_status: passed_user_visual_confirmation`, **PASSED**).",
        "**Still Pending / Not Yet Completed:** Multi-machine WAN/NAT deployment with CA-signed TLS certificates (current network verification remains localhost TLS 1.2+ loopback), login rate limiting, web UI, bitstream retention cleanup, Git repository initialization, volatile SRAM readback (unsupported by `openFPGALoader`), and Numato Mimas A7 hardware testing.",
    ])

    rb.render(str(out))
    return out


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # Also rebuild M5 with fixed dynamic caption spacing.
    import docs.tools.generate_m5_report as m5

    for p in (m5.build_report(), build_m6(), build_m7(), build_m8(), build_m9(), build_master()):
        print(f"OK: {p}")


if __name__ == "__main__":
    main()
