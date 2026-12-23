"""Generate separate detailed PDF reports for Milestones 10–14 and update the Master Technical Report.

Uses the repository's zero-install PyCairo + PangoCairo + Pygments report engine (docs/tools/pdf_builder.py).
Does NOT modify any existing M3–M9 milestone PDFs or original gateway hardware evidence.
"""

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


def _read_snippet(rel_path: str, max_lines: int = 85) -> str:
    p = REPO_ROOT / rel_path
    lines = p.read_text(encoding="utf-8").splitlines()
    if len(lines) > max_lines:
        return "\n".join(lines[:max_lines]) + f"\n# ... ({len(lines) - max_lines} more lines in {rel_path})"
    return "\n".join(lines)


def _draw_m10_ssh_arch(ctx, x, y, w, h) -> None:
    r1 = y + 18
    r2 = y + 92
    draw_box(ctx, x + 10, r1, 102, 46, "User Browser", "Web SPA + ANSI\nTerminal UI", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.2, sub_size=6.0)
    draw_box(ctx, x + 148, r1, 120, 46, "NexusServer :8443", "Auth + Reserve + Audit\nWS Ticket (30s, 1-use)", fill=BG_LIGHT, stroke=NAVY, title_size=7.1, sub_size=5.8)
    draw_box(ctx, x + 306, r1, 118, 46, "SSHCoordinator", "CIDR/SSRF Policy\nNO gateway shell!", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.1, sub_size=5.8)
    draw_box(ctx, x + 448, r1, 48, 46, "Audit", "SQLite\nWAL", fill=(0.98, 0.98, 0.99), stroke=MUTED, title_size=6.8, sub_size=5.7)
    draw_arrow(ctx, x + 112, r1 + 23, x + 148, r1 + 23, TEAL, "WSS")
    draw_arrow(ctx, x + 268, r1 + 23, x + 306, r1 + 23, NAVY_MID, "ticket")
    draw_arrow(ctx, x + 424, r1 + 23, x + 448, r1 + 23, MUTED, dashed=True)

    draw_box(ctx, x + 148, r2, 146, 44, "MockBoardSSHSession", "Active M10-M14 Simulator\nZero OS cmd execution", fill=(0.996, 0.957, 0.875), stroke=(0.725, 0.435, 0.024), title_size=6.9, sub_size=5.8)
    draw_box(ctx, x + 332, r2, 152, 44, "PYNQ-Z2 Direct SSH", "192.168.100.10:22\nPending M15 (SD + NIC)", fill=(0.94, 0.94, 0.96), stroke=MUTED, title_size=6.9, sub_size=5.8)
    draw_arrow(ctx, x + 340, r1 + 46, x + 221, r2, (0.725, 0.435, 0.024), "mock")
    draw_arrow(ctx, x + 390, r1 + 46, x + 408, r2, MUTED, dashed=True, label="M15")


def _draw_m11_web_arch(ctx, x, y, w, h) -> None:
    r1 = y + 20
    draw_box(ctx, x + 16, r1, 114, 52, "web/index.html", "Semantic SPA Shell\nCSP: default-src 'self'", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.2, sub_size=5.8)
    draw_box(ctx, x + 150, r1, 108, 52, "styles.css", "Dark Lab Console\nResponsive Grid/Badges", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.2, sub_size=5.8)
    draw_box(ctx, x + 278, r1, 102, 52, "api.js + app.js", "REST Client + SHA-256\nViews & Auto-Poll", fill=BG_LIGHT, stroke=NAVY, title_size=7.1, sub_size=5.8)
    draw_box(ctx, x + 400, r1, 92, 52, "terminal.js", "ANSI/VT Console\n1st-Frame Auth", fill=(0.89, 0.97, 0.92), stroke=(0.09, 0.50, 0.26), title_size=7.1, sub_size=5.8)
    draw_arrow(ctx, x + 130, r1 + 26, x + 150, r1 + 26, TEAL)
    draw_arrow(ctx, x + 258, r1 + 26, x + 278, r1 + 26, NAVY_MID)
    draw_arrow(ctx, x + 380, r1 + 26, x + 400, r1 + 26, (0.09, 0.50, 0.26))


def _draw_m12_integration_arch(ctx, x, y, w, h) -> None:
    r1 = y + 18
    r2 = y + 84
    draw_box(ctx, x + 16, r1, 128, 44, "Browser SPA (web/)", "Same-origin HTTPS\nNo Node/npm build", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.1, sub_size=5.9)
    draw_box(ctx, x + 188, r1, 146, 44, "Existing /api/v1/*", "auth, boards, jobs,\nhosts, audit (reused)", fill=(0.89, 0.97, 0.92), stroke=(0.09, 0.50, 0.26), title_size=7.0, sub_size=5.8)
    draw_box(ctx, x + 368, r1, 126, 44, "Additive Endpoints", "board-profiles, projects,\nsessions, /ws/terminal", fill=BG_LIGHT, stroke=NAVY, title_size=6.9, sub_size=5.8)
    draw_arrow(ctx, x + 144, r1 + 22, x + 188, r1 + 22, TEAL, "REST")
    draw_arrow(ctx, x + 334, r1 + 22, x + 368, r1 + 22, NAVY_MID, "ext")

    draw_box(ctx, x + 188, r2, 146, 40, "CentralStore (SQLite)", "WAL + users/sessions/\nboards/jobs + projects/ssh", fill=BG_LIGHT, stroke=NAVY_MID, title_size=6.9, sub_size=5.7)
    draw_box(ctx, x + 368, r2, 126, 40, "Gateway Pipeline", "Untouched M3-M9\nWSS + openFPGALoader", fill=(0.98, 0.98, 0.99), stroke=MUTED, title_size=6.9, sub_size=5.7)
    draw_arrow(ctx, x + 261, r1 + 44, x + 261, r2, NAVY_MID)
    draw_arrow(ctx, x + 431, r1 + 44, x + 334, r2 + 20, MUTED, dashed=True)


def _draw_m14_lifecycle(ctx, x, y, w, h) -> None:
    bw, bh, ry = 82, 38, y + 32
    states = [
        ("1. Reserve", "Active lease\non board", TEAL_LIGHT, TEAL),
        ("2. Create", "status: ready\nTTL capped", BG_LIGHT, NAVY_MID),
        ("3. Ticket", "30s TTL\nSHA-256 hash", BG_LIGHT, NAVY),
        ("4. Attach", "1st WS frame\nsingle-use", (0.89, 0.97, 0.92), (0.09, 0.50, 0.26)),
        ("5. Terminate", "Manual/Release\nor Expiry", (0.992, 0.918, 0.929), (0.643, 0.133, 0.192)),
    ]
    gap = 18
    sx = x + 8
    for idx, (t, s, fill, stroke) in enumerate(states):
        bx = sx + idx * (bw + gap)
        draw_box(ctx, bx, ry, bw, bh, t, s, fill=fill, stroke=stroke, title_size=7.0, sub_size=5.7)
        if idx < len(states) - 1:
            draw_arrow(ctx, bx + bw, ry + bh / 2, bx + bw + gap, ry + bh / 2, NAVY_MID)


def _repo_tree() -> str:
    return (
        "fpga-nexus/\n"
        "├── common/\n"
        "│   ├── boards.py              # M10: SSH/PS capability metadata added\n"
        "│   ├── bitstream.py, security.py, ws.py\n"
        "├── gateway/\n"
        "│   ├── agent.py, config.py, hardware/detector.py\n"
        "│   └── services/\n"
        "│       ├── board_manager.py, job_manager.py, programmer.py, remote_client.py\n"
        "│       └── ssh_coordinator.py # M10/M14: Policy, Mock SSH & M15 stub\n"
        "├── server/\n"
        "│   ├── app.py                 # M12/M14: Static SPA, REST ext, /ws/terminal\n"
        "│   ├── db.py                  # M12/M14: projects + ssh_sessions tables\n"
        "│   └── main.py\n"
        "├── web/                       # M11-M14: Zero-install vanilla ES2022 SPA\n"
        "│   ├── index.html\n"
        "│   └── static/{css/styles.css, js/api.js, js/terminal.js, js/app.js}\n"
        "├── tests/\n"
        "│   ├── test_m3..test_m9*.py   # 44 existing tests (M8 flake fixed)\n"
        "│   ├── test_m10_ssh_architecture.py\n"
        "│   ├── test_m11_m12_web_api.py\n"
        "│   └── test_m14_sessions_terminal.py\n"
        "└── docs/\n"
        "    ├── NETWORK_AND_SSH_ARCHITECTURE.md\n"
        "    ├── ARCHITECTURE_DECISIONS.md (ADR-001..ADR-015)\n"
        "    ├── PROJECT_STATUS.md\n"
        "    └── milestone-reports/ (M3..M14 PDFs + Master Report)"
    )


TEST_SUMMARY_66 = """Ran 66 tests in 59.053s

OK
- M3 (Automated Programming):        24 / 24 PASS
- M4 (Job Management):                7 /  7 PASS
- M5 (Board Management):              4 /  4 PASS
- M6 (Gateway-Server WSS):            2 /  2 PASS
- M7 (Host-Server HTTPS):             3 /  3 PASS
- M8 (Auth & Reservation, fixed):     3 /  3 PASS
- M9 (E2E Remote TLS Loopback):       1 /  1 PASS
- M10 (SSH Architecture & Policy):    5 /  5 PASS
- M11-M12 (Web SPA & X-Project-Id):   9 /  9 PASS
- M14 (Sessions & WS Terminal):       5 /  5 PASS
- Security/SQLi/Rate-Limit Hardening: 3 /  3 PASS"""

TEST_SUMMARY_63 = """Ran 63 tests in 53.894s

OK
- M3 (Automated Programming):        24 / 24 PASS
- M4 (Job Management):                7 /  7 PASS
- M5 (Board Management):              4 /  4 PASS
- M6 (Gateway-Server WSS):            2 /  2 PASS
- M7 (Host-Server HTTPS):             3 /  3 PASS
- M8 (Auth & Reservation, fixed):     3 /  3 PASS
- M9 (E2E Remote TLS Loopback):       1 /  1 PASS
- M10 (SSH Architecture & Policy):    5 /  5 PASS
- M11-M12 (Web SPA & X-Project-Id):   9 /  9 PASS
- M14 (Sessions & WS Terminal):       5 /  5 PASS"""

TEST_SUMMARY_58 = """Ran 58 tests in 45.891s

OK
- M3 (Automated Programming):        24 / 24 PASS
- M4 (Job Management):                7 /  7 PASS
- M5 (Board Management):              4 /  4 PASS
- M6 (Gateway-Server WSS):            2 /  2 PASS
- M7 (Host-Server HTTPS):             3 /  3 PASS
- M8 (Auth & Reservation, fixed):     3 /  3 PASS
- M9 (E2E Remote TLS Loopback):       1 /  1 PASS
- M10 (SSH Architecture & Policy):    5 /  5 PASS
- M11-M12 (Web SPA & API Ext):        4 /  4 PASS
- M14 (Sessions & WS Terminal):       5 /  5 PASS"""


def build_m10() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_10_Network_SSH_Architecture.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Network & Controlled SSH Architecture",
            subtitle="Milestone 10: Direct Board PS SSH Design, Capability Matrix & Mock-First Hardware Gate",
            milestone_label="Milestone 10 Report",
            document_id="FNX-M10-REV1",
            version="1.0",
            date_str="2026-12-19",
            status_label="COMPLETE (HW SSH PENDING M15)",
            target_board="PYNQ-Z2 (xc7z020clg400-1)",
            extra_meta=[
                ("Gateway NIC Reality", "enp1s0 only (10.240.158.21/23) — no extra NIC"),
                ("PYNQ Linux microSD", "Not prepared (real SSH gated until M15)"),
                ("USB/JTAG Now", "Detached (previous M3–M9 HW logs preserved)"),
                ("Tests", "5 / 5 M10 PASS (58 / 58 total)"),
            ],
            cover_summary=(
                "Milestone 10 corrects project assumptions after a full repository audit and finalizes the "
                "network and controlled SSH architecture. Users never receive gateway PC shell access. "
                "Direct SSH is reserved exclusively for Linux-capable board processing systems (PYNQ-Z2), "
                "coordinated through reservation-bound sessions and CIDR/SSRF policy. Because neither a PYNQ "
                "Linux microSD card nor a second Ethernet interface is installed yet, a safe pure-Python "
                "`MockBoardSSHSession` enables full M10–M14 testing while real OpenSSH fails closed until M15."
            ),
            cover_highlights=[
                ("Gateway Shell", "BLOCKED", "PASS"),
                ("SSRF Policy", "CIDR Guard", "PASS"),
                ("M10 Tests", "5 / 5 PASS", "PASS"),
                ("PYNQ Linux SSH", "Pending M15", "PENDING HW"),
            ],
        )
    )
    rb.h1("Objectives & Verified Baseline", "01")
    rb.bullets([
        "Audit `/home/sahiln/fpga-nexus` to verify existing code, docs, tests, Python environment, and network interfaces.",
        "Confirm zero existing frontend/website code, no Node.js/npm, single NIC (`enp1s0`: `10.240.158.21/23`), and no PYNQ Linux microSD card.",
        "Define direct board PS SSH architecture with zero gateway host shell exposure.",
        "Add backward-compatible SSH capability metadata to `common/boards.py` and reject SSH on non-Linux FPGA boards.",
        "Implement `gateway/services/ssh_coordinator.py` with SSRF CIDR allowlisting, `MockBoardSSHSession`, and fail-closed `OpenSSHBoardSession`.",
    ])
    rb.diagram(152, _draw_m10_ssh_arch, "Figure 10.1 — Controlled direct board SSH architecture and mock-first hardware gate.")

    rb.h1("Folder Structure & New Files", "02")
    rb.code(_repo_tree(), lang="text", caption="repository-layout", font_size=6.3)

    rb.h1("Key Implementation: SSH Policy & Coordinator", "03")
    rb.code(_read_snippet("gateway/services/ssh_coordinator.py", 78), lang="python", caption="gateway/services/ssh_coordinator.py", font_size=6.0)

    rb.h1("Commands & Explanations", "04")
    rb.table(
        ["Command", "Purpose"],
        [
            ["`ip -brief addr`", "Verified only `lo` and `enp1s0` exist (no dedicated board Ethernet NIC)."],
            ["`lsusb`", "Verified current USB state (no PYNQ-Z2 attached at audit time)."],
            ["`/usr/bin/python3 -m unittest tests.test_m10_ssh_architecture -v`", "Runs M10 policy, mock safety, fail-closed SSH, and non-Linux rejection tests."],
        ],
        col_ratios=[0.50, 0.50],
    )

    rb.h1("Tests & Actual Outputs", "05")
    rb.terminal(
        "test_direct_ssh_fails_closed_without_m15_hardware ... ok\n"
        "test_mock_session_never_executes_os_commands ... ok\n"
        "test_non_linux_board_rejected_for_ssh ... ok\n"
        "test_pynq_z2_profile_ssh_metadata ... ok\n"
        "test_ssh_policy_blocks_ssrf_and_bad_usernames_ports ... ok\n"
        "----------------------------------------------------------------------\n"
        "Ran 5 tests -> OK (Part of 58 / 58 PASS in 45.891s)",
        caption="Actual unittest output for Milestone 10",
        font_size=6.5,
    )

    rb.h1("Errors Found & Fixes", "06")
    rb.table(
        ["Issue", "Root Cause & Fix"],
        [
            ["openXC7 venv lacks `cryptography`", "Activated venv Python errored on 9 TLS tests; switched verification to system `/usr/bin/python3` which ships `cryptography`, `pycairo`, `PangoCairo`, and `pygments`."],
            ["Intermittent M8 test failure", "`tests/test_m8_auth_reservation.py:77` queried `SELECT token_hash FROM sessions LIMIT 1` without filtering `WHERE user_id = ?`, returning Bob's hash ~50% of runs. Fixed by scoping query to Alice's `user_id`."],
        ],
        col_ratios=[0.32, 0.68],
    )

    rb.h1("Completed, Pending & Next Milestone", "07")
    rb.bullets([
        "**Completed:** `docs/NETWORK_AND_SSH_ARCHITECTURE.md`, ADR-013/014/015, `common/boards.py` SSH capability fields, `gateway/services/ssh_coordinator.py`, and M10 unit tests (5/5 PASS).",
        "**Pending Hardware:** PYNQ Linux microSD card and USB-to-Gigabit Ethernet adapter (or managed VLAN) required for real SSH testing (M15).",
        "**Next Milestone:** Milestone 11 — Develop the FPGA Nexus user-facing website (`web/`).",
    ])
    rb.render(str(out))
    return out


def build_m11() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_11_Website_Frontend.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="FPGA Nexus Website Frontend",
            subtitle="Milestone 11: Zero-Install Dark Engineering Console SPA (HTML5 / CSS3 / ES2022)",
            milestone_label="Milestone 11 Report",
            document_id="FNX-M11-REV1",
            version="1.0",
            date_str="2026-12-19",
            status_label="COMPLETE (NO NODE/NPM NEEDED)",
            extra_meta=[
                ("Stack", "Vanilla ES2022 JS + Semantic HTML5 + CSS3"),
                ("Build Step", "None (aligns with ADR-006 zero-install)"),
                ("CSP Policy", "default-src 'self'; frame-ancestors 'none'"),
                ("DOM XSS Audit", "0 innerHTML, 0 eval(), 0 inline handlers"),
            ],
            cover_summary=(
                "Milestone 11 creates the missing user-facing FPGA Nexus website under `web/`. Because "
                "Node.js/npm are not installed on the Ubuntu 24.04 machine and the repository follows ADR-006 "
                "(zero-install offline-capable tooling), the frontend is implemented as a clean, modular, "
                "zero-build ES2022 SPA with a dark hardware-lab theme, strict CSP compliance, and zero "
                "external CDN dependencies."
            ),
            cover_highlights=[
                ("Views Built", "7 Console Views", "COMPLETE"),
                ("External CDNs", "0 (Offline OK)", "PASS"),
                ("Unsafe Sinks", "0 Found", "PASS"),
                ("Static Serving", "CSP + Headers", "PASS"),
            ],
        )
    )
    rb.h1("Objectives & Architecture", "01")
    rb.bullets([
        "Provide a responsive, lab-grade web UI covering auth, dashboard, boards, projects/upload, jobs, SSH terminal, and admin audit.",
        "Operate completely offline with zero external fonts, scripts, or Node.js build toolchains.",
        "Eliminate XSS sinks: construct all DOM elements via `document.createElement` and `textContent` (zero `innerHTML`).",
        "Clearly surface hardware realities (host-side builds only; PYNQ Linux SSH in Mock Mode pending M15).",
    ])
    rb.diagram(96, _draw_m11_web_arch, "Figure 11.1 — Modular zero-install web/ frontend architecture.")

    rb.h1("Folder Structure & Asset Metrics", "02")
    rb.table(
        ["File", "Size", "Role"],
        [
            ["`web/index.html`", "14 KB", "Semantic SPA shell: Auth screen + Sidebar + 6 authenticated views."],
            ["`web/static/css/styles.css`", "13.5 KB", "Dark slate theme, responsive grids, status badges, ANSI terminal styling."],
            ["`web/static/js/api.js`", "4.8 KB", "REST API wrapper + Web Crypto SHA-256 + raw `.bit` upload."],
            ["`web/static/js/terminal.js`", "6.4 KB", "Pure-JS ANSI/VT terminal emulator with first-frame ticket WS auth."],
            ["`web/static/js/app.js`", "29.5 KB", "Router, state store, adaptive polling, view rendering, toast alerts."],
        ],
        col_ratios=[0.34, 0.14, 0.52],
    )

    rb.h1("Important Source Code Excerpt", "03")
    rb.code(_read_snippet("web/static/js/api.js", 72), lang="javascript", caption="web/static/js/api.js", font_size=6.2)

    rb.h1("Commands & Explanations", "04")
    rb.table(
        ["Command", "Purpose"],
        [
            ["`which node npm`", "Confirmed Node.js/npm are absent; drove ADR-013 zero-install ES2022 decision."],
            ["`/usr/bin/python3 -m server.main --host 127.0.0.1 --port 8443 --dev-self-signed`", "Serves the SPA over TLS 1.2+ with CSP and security headers."],
            ["`python3` asset & sink audit script", "Verified all `/static/*` assets, zero `innerHTML`/`eval`/inline handlers, and balanced JS."],
        ],
        col_ratios=[0.48, 0.52],
    )

    rb.h1("Static Security Audit & Verification", "05")
    rb.terminal(
        "asset OK: /static/css/styles.css (13491 bytes)\n"
        "asset OK: /static/js/api.js (4798 bytes)\n"
        "asset OK: /static/js/terminal.js (6424 bytes)\n"
        "asset OK: /static/js/app.js (29479 bytes)\n"
        "JS audit OK: api.js (172 lines)  — 0 innerHTML / 0 eval / 0 document.write\n"
        "JS audit OK: app.js (829 lines)  — 0 innerHTML / 0 eval / 0 document.write\n"
        "JS audit OK: terminal.js (209 lines) — 0 innerHTML / 0 eval / 0 document.write\n"
        "balance OK: api.js, app.js, terminal.js",
        caption="Actual frontend asset, XSS sink, and syntax balance check output",
        font_size=6.4,
    )

    rb.h1("Errors Found & Fixes", "06")
    rb.p(
        "Initial Python bracket-balance check flagged `terminal.js:205` due to the regex literal `/\\x1b\\[([0-9;]*)m/g` "
        "containing an escaped `[`. Excluding that regex literal confirmed all three JS modules are strictly balanced."
    )

    rb.h1("Completed, Pending & Next Milestone", "07")
    rb.bullets([
        "**Completed:** Full `web/` SPA UI with dark engineering console aesthetic, zero inline scripts/handlers, and 100% CSP compliance.",
        "**Pending:** Browser visual screenshot testing (Chromium/Playwright not installed in this headless environment).",
        "**Next Milestone:** Milestone 12 — Integrate the website with existing backend APIs and minimal additive endpoints.",
    ])
    rb.render(str(out))
    return out


def build_m12() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_12_Backend_API_Integration.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Website & Backend API Integration",
            subtitle="Milestone 12: Reusing Existing M6–M9 Endpoints with Minimal Additive Server Extensions",
            milestone_label="Milestone 12 Report",
            document_id="FNX-M12-REV2",
            version="1.1",
            date_str="2026-12-19",
            status_label="COMPLETE (63 / 63 PASS)",
            extra_meta=[
                ("Reused APIs", "/api/v1/auth/*, /boards*, /jobs*, /hosts, /audit"),
                ("New Endpoints", "/board-profiles, /projects, /sessions, /ws/terminal"),
                ("Static Security", "Path traversal guard + CSP + X-Frame-Options: DENY"),
                ("Backend Rewrite", "None — strictly additive changes (+ X-Project-Id)"),
            ],
            cover_summary=(
                "Milestone 12 connects the `web/` SPA directly to the existing `NexusServer` backend without "
                "rewriting authentication, reservations, job dispatch, or gateway communication. Only strictly "
                "missing capabilities were added: same-origin static serving with security headers, board "
                "capability profiles, user-scoped project metadata CRUD, and controlled SSH session tables."
            ),
            cover_highlights=[
                ("Reused Core", "100% Intact", "PASS"),
                ("Traversal Guard", "Blocked", "PASS"),
                ("Projects Isolation", "Owner/Admin", "PASS"),
                ("M11-M12 Tests", "9 / 9 PASS", "PASS"),
            ],
        )
    )
    rb.h1("Integration Architecture", "01")
    rb.diagram(140, _draw_m12_integration_arch, "Figure 12.1 — Same-origin SPA integration reusing existing M6–M9 APIs.")

    rb.h1("Backend API Surface (Reused vs. Added)", "02")
    rb.table(
        ["Endpoint", "Status", "Auth / Purpose"],
        [
            ["`POST /api/v1/auth/{register,login,logout}`", "Reused (M8)", "scrypt password hashing & SHA-256 bearer sessions."],
            ["`GET /api/v1/auth/me`", "Reused (M8)", "Restore logged-in user state in SPA."],
            ["`GET /api/v1/boards`", "Enriched (M12)", "Adds `gateway_status`, `ssh_supported`, `ssh_status`, `access_modes`."],
            ["`POST /api/v1/boards/{id}/{reserve,release}`", "Reused + Hook", "Release auto-terminates attached SSH sessions."],
            ["`POST /api/v1/jobs`, `GET /api/v1/jobs[/{id}]`", "Reused (M7–M8)", "Raw `.bit` upload with `X-Bitstream-SHA256` verification."],
            ["`GET /api/v1/audit`", "Reused (M8)", "Admin-only audit log viewer in SPA."],
            ["`GET /api/v1/board-profiles`", "Added (M12)", "Exposes `SUPPORTED_BOARDS` including Linux PS/SSH capability."],
            ["`GET/POST/DELETE /api/v1/projects[/{id}]`", "Added (M12)", "Host-built project metadata CRUD (zero synthesis on server)."],
            ["`GET/POST /api/v1/sessions`, `/ticket`, `/terminate`", "Added (M14)", "Reservation-bound SSH session lifecycle & 30 s WS ticket."],
            ["`GET /`, `/static/*`", "Added (M12)", "Static SPA serving with `relative_to(web_dir)` traversal guard."],
        ],
        col_ratios=[0.40, 0.18, 0.42],
        font_size=6.7,
    )

    rb.h1("Key Source Code: Static Serving & Traversal Guard", "03")
    rb.code(
        'def _serve_static(self, rel_path: str) -> None:\n'
        '    web_root = self.server.web_dir\n'
        '    clean = rel_path.lstrip("/") or "index.html"\n'
        '    if ".." in clean.split("/") or "\\x00" in clean or "\\\\" in clean:\n'
        '        self._send_error(400, "invalid_path", "Disallowed static path")\n'
        '        return\n'
        '    candidate = (web_root / clean).resolve()\n'
        '    try:\n'
        '        candidate.relative_to(web_root)\n'
        '    except ValueError:\n'
        '        self._send_error(403, "forbidden", "Access outside web root is forbidden")\n'
        '        return',
        lang="python",
        caption="server/app.py — path-containment check & CSP headers",
        font_size=6.2,
    )

    rb.h1("Commands & Explanations", "04")
    rb.table(
        ["Command", "Purpose"],
        [
            ["`/usr/bin/python3 -m unittest tests.test_m11_m12_web_api -v`", "Verifies static SPA serving, CSP/headers, traversal blocking, board profiles, and project CRUD isolation."],
            ["`/usr/bin/python3 -m server.main --host 127.0.0.1 --port 8443 --dev-self-signed --data-dir <tmp>`", "Integration audit launch test verifying `/health`, `/`, key perms `0o600`, and blocked traversal to `server.key`."],
        ],
        col_ratios=[0.52, 0.48],
    )

    rb.h1("Tests & Actual Outputs", "05")
    rb.terminal(
        "test_board_profiles_and_enriched_board_view ... ok\n"
        "test_failed_uploads_do_not_update_project_metadata ... ok\n"
        "test_frontend_wires_upload_project_header ... ok\n"
        "test_projects_crud_and_cross_user_isolation ... ok\n"
        "test_static_frontend_and_security_headers ... ok\n"
        "test_static_path_traversal_blocked ... ok\n"
        "test_upload_invalid_unauthorized_and_mismatched_project_rejected ... ok\n"
        "test_upload_with_selected_project_updates_only_that_project ... ok\n"
        "test_upload_without_project_still_works ... ok\n"
        "----------------------------------------------------------------------\n"
        "Ran 9 tests -> OK (Part of 63 / 63 PASS in 53.894s)",
        caption="Actual unittest output for Milestones 11–12 API, security & X-Project-Id tests",
        font_size=6.3,
    )

    rb.h1("Audit Findings, Errors & Fixes", "06")
    rb.table(
        ["Item", "Observation & Status"],
        [
            ["`upload-project` dropdown (RESOLVED)", "Wired `X-Project-Id` in `api.js` / `app.js`, pre-write ownership & board check in `server/app.py`, `update_project_last_bitstream()` in `server/db.py` (only after successful validation & job insert), and `Last Bitstream` column in `web/index.html`. 5 new tests pass."],
            ["Historical baseline preserved", "Previous 58/58 audit run remains preserved; updated suite passes 63/63 in 53.894 s."],
        ],
        col_ratios=[0.30, 0.70],
    )

    rb.h1("Completed, Pending & Next Milestone", "07")
    rb.bullets([
        "**Completed:** Zero-rewrite integration between `web/` and `NexusServer`, security headers (`CSP`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `nosniff`), static traversal guard, project CRUD, and board profile endpoint.",
        "**Pending:** Automated login rate limiting and bitstream retention cleanup (scheduled for M16/M17).",
        "**Next Milestone:** Milestone 13 — User dashboard, reservations, and real-time job management UI.",
    ])
    rb.render(str(out))
    return out


def build_m13() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_13_Dashboard_Reservations_Jobs_UI.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Dashboard, Reservations & Jobs UI",
            subtitle="Milestone 13: Real-Time Board State, Client-Side SHA-256 Upload & Job Lifecycle Tracking",
            milestone_label="Milestone 13 Report",
            document_id="FNX-M13-REV1",
            version="1.0",
            date_str="2026-12-19",
            status_label="COMPLETE (M3-M9 PIPELINE INTACT)",
            extra_meta=[
                ("Board State Model", "6-axis ADR-008 display with TTL reserve/release"),
                ("Bitstream Upload", "Drag-and-drop + Web Crypto SHA-256 pre-flight"),
                ("Real-Time Updates", "Adaptive 2 s polling while jobs/sessions active"),
                ("HW Verification Rule", "Preserves requires_user_confirmation (ADR-005)"),
            ],
            cover_summary=(
                "Milestone 13 implements the interactive user workflows inside the FPGA Nexus web console: "
                "KPI dashboard, 6-axis board inventory and connection status cards, reservation TTL and release "
                "controls, project creation and drag-and-drop `.bit` upload with browser-side Web Crypto SHA-256 "
                "hashing, and real-time programming job monitoring with raw JSON inspection."
            ),
            cover_highlights=[
                ("6-Axis Cards", "Implemented", "COMPLETE"),
                ("SHA-256 Upload", "Web Crypto API", "COMPLETE"),
                ("Adaptive Poll", "2 s Live Mode", "COMPLETE"),
                ("Full Regression", "63 / 63 PASS", "PASS"),
            ],
        )
    )
    rb.h1("Implemented User Workflows (Requirements 1–8)", "01")
    rb.table(
        ["Requirement", "UI View / Feature", "Backend Contract"],
        [
            ["1. Register & Login", "Auth tabs, scrypt error display, sessionStorage token, logout", "`/api/v1/auth/*`"],
            ["2. User Dashboard", "4 KPI cards, board snapshot, recent 5 jobs, hardware notice", "`/boards`, `/jobs`, `/sessions`"],
            ["3. Board Inventory", "6-axis cards + approved capability profile table", "`/boards`, `/board-profiles`"],
            ["4. Reserve / Release", "TTL selector (5–60 min), owner-aware Reserve/Release actions", "`/boards/{id}/{reserve,release}`"],
            ["5. Project & `.bit` Upload", "Project CRUD + drag-and-drop `.bit` + client SHA-256 digest", "`/projects`, `POST /jobs`"],
            ["6. Job Submission", "Raw binary `application/octet-stream` bound to reserved board", "`POST /api/v1/jobs`"],
            ["7. Real-Time Job Status", "2 s adaptive polling, detail JSON drawer, explicit HW status badge", "`GET /api/v1/jobs`"],
            ["8. Connection Status", "Gateway online status, USB/JTAG indicators, SSH capability badge", "`GET /api/v1/boards`"],
        ],
        col_ratios=[0.24, 0.50, 0.26],
        font_size=6.8,
    )

    rb.h1("Key Source Code: Client-Side SHA-256 & Upload", "02")
    rb.code(
        'async submitBitstream(boardId, file, projectId = "") {\n'
        '  const buffer = await file.arrayBuffer();\n'
        '  const sha256 = await this.sha256Hex(buffer);\n'
        '  const headers = {\n'
        '    Authorization: `Bearer ${this.token}`,\n'
        '    "Content-Type": "application/octet-stream",\n'
        '    "X-Board-Id": boardId,\n'
        '    "X-Filename": file.name,\n'
        '    "X-Bitstream-SHA256": sha256,\n'
        '  };\n'
        '  if (projectId) headers["X-Project-Id"] = projectId;\n'
        '  const res = await fetch("/api/v1/jobs", { method: "POST", headers, body: buffer });\n'
        '  return res.json();\n'
        '}',
        lang="javascript",
        caption="web/static/js/api.js — raw binary upload with optional X-Project-Id linking",
        font_size=6.2,
    )

    rb.h1("How to Launch the Console Locally", "03")
    rb.terminal(
        "# 1. Launch central server with HTTPS + web console (system Python 3)\n"
        "/usr/bin/python3 -m server.main --host 127.0.0.1 --port 8443 --dev-self-signed\n\n"
        "# 2. (Optional) Provision a gateway token\n"
        "/usr/bin/python3 -m server.main --provision-gateway gw-hp280-01\n\n"
        "# 3. Open https://127.0.0.1:8443/ in a browser (accept local dev cert)\n"
        "#    Bitstreams remain built locally on your host PC.",
        caption="Local HTTPS startup commands (uses /usr/bin/python3 for cryptography support)",
        font_size=6.3,
    )

    rb.h1("Regression Verification & Errors/Fixes", "04")
    rb.terminal(TEST_SUMMARY_63, caption="Full M3–M14 automated regression test results (after X-Project-Id fix)", font_size=6.4)
    rb.p(
        "**Audit & Fix Note:** Optional `upload-project` dropdown in `app.js` is now wired through "
        "`X-Project-Id` to update `last_bitstream_name`, `last_bitstream_sha256`, and `last_bitstream_size` "
        "only after server validation and job creation succeed, and is displayed in the `Last Bitstream` column."
    )

    rb.h1("Completed, Pending & Next Milestone", "05")
    rb.bullets([
        "**Completed:** Complete dashboard, 6-axis board inventory, reservations/release, project CRUD, client-side SHA-256 `.bit` upload, and real-time job tracking UI.",
        "**Pending:** Live browser screenshot capture with a real GUI browser (no Chromium/Playwright installed in this environment) and WebSocket push notifications for sub-second job updates.",
        "**Next Milestone:** Milestone 14 — Controlled browser terminal and SSH session management.",
    ])
    rb.render(str(out))
    return out


def build_m14() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Milestone_14_Browser_Terminal_SSH_Management.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Browser Terminal & SSH Session Management",
            subtitle="Milestone 14: Ticketed WSS Console, Pure-JS ANSI Emulator & Reservation-Bound Termination",
            milestone_label="Milestone 14 Report",
            document_id="FNX-M14-REV1",
            version="1.0",
            date_str="2026-12-19",
            status_label="COMPLETE (MOCK TARGET; HW M15)",
            extra_meta=[
                ("WebSocket Endpoint", "wss://.../ws/terminal (RFC 6455)"),
                ("Auth Mechanism", "Single-use 30 s ticket in 1st JSON frame"),
                ("Gateway Shell Exposure", "ZERO (strictly prohibited by policy)"),
                ("Auto-Termination", "On manual kill, board release, or expiry"),
            ],
            cover_summary=(
                "Milestone 14 delivers controlled browser-based terminal access and SSH session management. "
                "Sessions are strictly bound to authenticated reservation owners, authenticated via single-use "
                "SHA-256-hashed tickets sent inside the first WebSocket JSON frame (never in query URLs), and "
                "automatically terminated when the backing board reservation is released or expires. All tests "
                "use `MockBoardSSHSession` while `direct_ssh` fails closed until Milestone 15 hardware arrives."
            ),
            cover_highlights=[
                ("1st-Frame Ticket", "Single-Use", "PASS"),
                ("Release Auto-Kill", "Verified WS", "PASS"),
                ("Direct SSH Gate", "Fails Closed", "PASS"),
                ("M14 Tests", "5 / 5 PASS", "PASS"),
            ],
        )
    )
    rb.h1("Controlled Session Lifecycle", "01")
    rb.diagram(106, _draw_m14_lifecycle, "Figure 14.1 — Reservation-bound SSH session and single-use WS ticket lifecycle.")

    rb.h1("Security Controls Verified", "02")
    rb.bullets([
        "**No URL Token Leakage:** Browser requests `POST /api/v1/sessions/{id}/ticket` (30 s TTL, stored as SHA-256 digest) and sends it in the first WebSocket JSON message `{type: 'auth', session_id, ticket}`.",
        "**Single-Use Replay Defense:** Reusing a consumed ticket on a second socket is rejected with `error: ticket_used_or_missing`.",
        "**Cross-User Isolation:** Users cannot create sessions, request tickets, or terminate sessions on boards/sessions owned by other users (`HTTP 403`).",
        "**Reservation Release Auto-Termination:** Releasing a board immediately sets attached SSH sessions to `terminated (reason=reservation_released)` and closes the active WebSocket relay.",
        "**Non-Linux Board Rejection:** Boards with `has_linux_ps=False` return `400 ssh_not_supported`.",
        "**Zero Hardware Misrepresentation:** `MockBoardSSHSession` prints an explicit `[MOCK SSH SIMULATOR — NO PYNQ LINUX HARDWARE ATTACHED]` banner; `direct_ssh` returns `ssh_hardware_unavailable`.",
    ])

    rb.h1("Key Source Code: First-Frame Ticket Auth", "03")
    rb.code(
        'ws.addEventListener("open", () => {\n'
        '  // First-frame ticket auth — secret never touches URL or query logs!\n'
        '  ws.send(JSON.stringify({ type: "auth", session_id: sessionId, ticket }));\n'
        '});',
        lang="javascript",
        caption="web/static/js/terminal.js — browser WS first-frame ticket authentication",
        font_size=6.2,
    )

    rb.h1("Commands & Explanations", "04")
    rb.table(
        ["Command", "Purpose"],
        [
            ["`/usr/bin/python3 -m unittest tests.test_m14_sessions_terminal -v`", "Verifies reservation guard, single-use ticket replay block, mock console, release auto-kill, and fail-closed `direct_ssh`."],
            ["Live expiry integration audit script", "Backdated active reservation `expires_at` and verified active `/ws/terminal` received `terminated` (`reason=reservation_expired`)."],
        ],
        col_ratios=[0.48, 0.52],
    )

    rb.h1("Tests & Actual Outputs", "05")
    rb.terminal(
        "test_direct_ssh_fails_closed_over_ws_without_hardware ... ok\n"
        "test_interactive_mock_terminal_and_single_use_ticket ... ok\n"
        "test_non_linux_board_rejected_via_api ... ok\n"
        "test_release_board_auto_terminates_active_terminal_ws ... ok\n"
        "test_requires_reservation_and_enforces_user_isolation ... ok\n"
        "----------------------------------------------------------------------\n"
        "Ran 5 tests -> OK (Part of 58 / 58 PASS in 45.891s)\n"
        "[PASS] 5b. Reservation EXPIRY auto-terminated active WS terminal (reason=reservation_expired)",
        caption="Actual TLS WebSocket terminal, release & expiry auto-termination test output",
        font_size=6.4,
    )

    rb.h1("Errors, Edge Cases & Completed Roadmap", "06")
    rb.bullets([
        "**Errors/Edge Cases Checked:** Reused WS ticket rejected (`ticket_used_or_missing`); `direct_ssh` without M15 hardware rejected (`ssh_hardware_unavailable`) and session record closed; `echo $(id); rm -rf /` echoed literally without execution.",
        "**Completed:** `/ws/terminal` TLS relay, `MockBoardSSHSession`, `web/static/js/terminal.js`, session history & termination UI, release + expiry auto-kill, and 5/5 M14 security tests.",
        "**Pending (Hardware Blocked):** Real PYNQ-Z2 OpenSSH session transport, host-key pinning, and board Ethernet validation — **NOT tested on hardware** (see `docs/M15_HARDWARE_INTEGRATION_CHECKLIST.md`).",
        "**Next Milestone:** Milestone 15 — Integrate PYNQ Linux microSD image and dedicated board Ethernet when hardware is available.",
    ])
    rb.render(str(out))
    return out


def build_master_v2() -> Path:
    out = OUT_DIR / "FPGA_Nexus_Master_Technical_Report.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="Master Technical Report",
            subtitle="Consolidated Architecture, Verification Evidence & Milestone Status (Milestones 0–15 Prep)",
            milestone_label="Master Technical Record",
            document_id="FNX-MASTER-REV8",
            version="2.5",
            date_str="2026-12-21",
            status_label="M3-M14 DONE; M15 PARTIAL (1000Mb/s LINK)",
            target_board="PYNQ-Z2 (xc7z020clg400-1)",
            extra_meta=[
                ("Completed Milestones", "M0–M9 (HW) + M10–M14 (Web/SSH) + SQLi/UI Hardening"),
                ("Total Automated Tests", "66 / 66 PASS (59.053 s, system /usr/bin/python3)"),
                ("Physical JTAG/LED0", "M9 Job 673a8e33... PASS (~1 Hz, user confirmed)"),
                ("M15 USB-Ethernet", "5000M · 1000Mb/s Full PHY · 192.168.100.1/24 live"),
                ("PYNQ Linux SSH", "NOT tested on HW (no microSD / no OS yet)"),
                ("Build Location", "Host PC only (never on server or gateway)"),
            ],
            cover_summary=(
                "Consolidated Master Technical Report v2.5 for **FPGA Nexus**. Preserves all verified Milestone "
                "0–14 evidence, SQLi/rate-limit hardening and UI/UX upgrade (**66/66 automated tests PASS**), "
                "and records M15 Part 1 bring-up on the HP 280 Pro G4 SFF: Realtek RTL8153 (`0bda:8153`, `r8152`) "
                "at **5000M USB 3.20**, live **`1000Mb/s Full`** physical link to PYNQ-Z2 PHY (`LOWER_UP`), "
                "and auto-activated `fpga-nexus-boards` (`192.168.100.1/24`). Route separation (`8.8.8.8` -> `enp1s0`; "
                "`192.168.100.10` -> `enx00e04c0f51a8`) and `ip_forward=0` are verified. No microSD/OS/SSH on PYNQ yet."
            ),
            cover_highlights=[
                ("Milestones Done", "M0 – M14", "COMPLETE"),
                ("Automated Suite", "66 / 66 PASS", "PASS"),
                ("M15 Gateway Link", "1000Mb/s Full", "PARTIAL"),
                ("PYNQ OS / SSH", "No microSD", "PENDING HW"),
            ],
        )
    )
    rb.h1("Executive Status Matrix (M0–M17)", "01")
    rb.table(
        ["Milestone", "Deliverable", "Report PDF", "Status"],
        [
            ["M0–M2", "OpenXC7 toolchain, Yosys, nextpnr, `fpga-as`, manual PYNQ-Z2 LED0 blink", "Pre-handover", "TESTED"],
            ["M3", "Safe allowlisted `FPGAProgrammer`, dual lock, `.bit` parser (24 tests)", "`..._03_Automated_Programming.pdf`", "TESTED"],
            ["M4", "SQLite WAL `GatewayJobManager`, FIFO queue, logs (7 tests)", "`..._04_Job_Management.pdf`", "TESTED"],
            ["M5", "6-axis `BoardManager` + `detector.py` NUL sanitization (4 tests)", "`..._05_Board_Management.pdf`", "TESTED"],
            ["M6", "Outbound TLS `wss://` + HTTPS `GatewayRemoteClient` (2 tests)", "`..._06_Gateway_Server_Communication.pdf`", "TESTED"],
            ["M7", "Host API/CLI (`NexusHostClient`), binary upload, SHA-256 (3 tests)", "`..._07_Host_Server_Communication.pdf`", "TESTED"],
            ["M8", "`scrypt` auth, hashed tokens, unique reservations, audit (3 tests)", "`..._08_Authentication_Reservation.pdf`", "TESTED"],
            ["M9", "Localhost TLS loopback E2E + physical PYNQ-Z2 LED0 ~1 Hz (1 test)", "`..._09_End_to_End_Remote_Access.pdf`", "PASS"],
            ["M10", "Network & direct-SSH architecture, board caps, SSRF guard (5 tests)", "`..._10_Network_SSH_Architecture.pdf`", "COMPLETE"],
            ["M11", "Zero-install ES2022/HTML5/CSS3 SPA website (`web/`, CSP strict)", "`..._11_Website_Frontend.pdf`", "COMPLETE"],
            ["M12", "Same-origin API integration, static guard, projects CRUD + `X-Project-Id` (9 tests)", "`..._12_Backend_API_Integration.pdf`", "COMPLETE"],
            ["M13", "Dashboard, 6-axis boards, reserve/release, SHA-256 upload, jobs UI", "`..._13_Dashboard_Reservations_Jobs_UI.pdf`", "COMPLETE"],
            ["M14", "Controlled WS terminal, 1st-frame tickets, mock SSH (5 tests)", "`..._14_Browser_Terminal_SSH_Management.pdf`", "COMPLETE"],
            ["M15a", "USB 3.20 `5000M` + `1000Mb/s Full` PHY link + `192.168.100.1/24` auto-active (L1/L2 only)", "`..._15_USB_Ethernet_Preparation.pdf`", "PARTIAL"],
            ["M15b", "Apply `192.168.100.1/24` + PYNQ Linux microSD + real SSH test", "Pending microSD", "PENDING HW"],
            ["M16", "Multi-machine deployment, CA-issued TLS certs, WSS SSH relay", "Pending machines", "PLANNED"],
            ["M17", "Full security audit & multi-board hardware validation", "Pending M15–M16", "PLANNED"],
        ],
        col_ratios=[0.11, 0.44, 0.30, 0.15],
        status_col=3,
        font_size=6.2,
    )

    rb.h1("System Architecture & Core Invariants", "02")
    rb.diagram(152, _draw_m10_ssh_arch, "Figure 1 — Consolidated web console, central server, gateway, and controlled SSH architecture.")
    rb.bullets([
        "**Host-side builds only:** Yosys, `nextpnr-himbaechel`, and `fpga-as` never execute on the server or gateway.",
        "**Zero gateway shell:** Gateway PC shell access is strictly forbidden; direct SSH targets only Linux-capable FPGA boards.",
        "**Existing backend preserved:** M3–M9 programming, locking, WSS control, scrypt auth, and reservation enforcement remain intact.",
        "**Honest hardware claims:** LED0 blinking (~1 Hz) is confirmed on physical PYNQ-Z2 (`passed_user_visual_confirmation`, M9 job `673a8e33-efde-4c5f-9677-f8596e1991f7`). IIT NIC `enp1s0` (`10.240.158.21/23`) and `ip_forward=0` are untouched; Realtek RTL8153 (`enx00e04c0f51a8`, `r8152`) is verified at **USB 3.20 5000M**, **1000Mb/s Full** PHY link (`LOWER_UP`), and live `192.168.100.1/24`. Because no microSD card is inserted, PYNQ IP connectivity and direct SSH are **NOT tested on HW**.",
    ])

    rb.h1("Repository Structure & Key Excerpts", "03")
    rb.code(_repo_tree(), lang="text", caption="fpga-nexus repository layout (M0–M14)", font_size=6.1)

    rb.h1("Repository Verification & Key Fixes", "04")
    rb.terminal(TEST_SUMMARY_66, caption="Complete verified regression & security suite (66 / 66 PASS)", font_size=6.3)
    rb.table(
        ["Milestone", "Issue Discovered", "Resolution"],
        [
            ["M3–M9", "NUL bytes, `.uploading.bit`, SSLSocket r/w race", "Preserved fixes verified across all 44 original tests."],
            ["Audit", "openXC7 venv lacks `cryptography`", "Use `/usr/bin/python3` for server, tests, and PDF generator."],
            ["M8 fix", "Flaky `LIMIT 1` session token query", "Scoped query to `WHERE user_id = ?` in `tests/test_m8_auth_reservation.py`."],
            ["M11", "Regex literal tripped naive JS brace check", "Excluded regex literal line; confirmed all JS modules balanced and XSS-clean."],
            ["M12 fix", "`upload-project` dropdown did not link uploads", "Wired `X-Project-Id` across `api.js`, `app.js`, `server/app.py`, `server/db.py`, and `index.html`; 5 new regression tests added."],
            ["Hardening", "Audit limit `ValueError`, auth brute-force & SQL PRAGMAs", "Added `trusted_schema=OFF`, `secure_delete=ON`, `429` rate limiters, strict ASCII/ID/SHA-256 checks, COOP/PP headers & UI redesign (+3 tests)."],
            ["M15a", "`dmesg` restricted; initially `480M` on port `1-14`", "Mapped `usb2-port1..4` via sysfs; moved to `usb2-port4` (`2-4`) and verified **5000M (USB 3.20)**."],
        ],
        col_ratios=[0.14, 0.34, 0.52],
        font_size=6.6,
    )

    rb.h1("Pending Work & Hardware Prerequisites", "05")
    rb.bullets([
        "Once the **PYNQ Linux microSD card** is ready, flash PYNQ Linux, set JP4=`SD`, verify UART boot, configure `192.168.100.10/24` on PYNQ `eth0`, apply host firewall rules, pin the Ed25519 host key, and validate real SSH per `docs/M15_HARDWARE_INTEGRATION_CHECKLIST.md`.",
        "Acquire and flash a **microSD card with PYNQ Linux** + OpenSSH server, then follow `docs/M15_HARDWARE_INTEGRATION_CHECKLIST.md` to configure `192.168.100.10/24`, pin the Ed25519 host key, and validate real SSH.",
        "Deploy across separate host/server/gateway machines with CA-issued TLS certificates, WSS SSH relay, and bitstream retention cleanup (M16).",
        "Perform full penetration/security testing, live browser screenshot verification, and multi-board validation once hardware arrives (M17).",
        "Initialize Git repository (`.git` is still absent pending user approval).",
    ])

    rb.render(str(out))
    return out


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for fn in (build_m10, build_m11, build_m12, build_m13, build_m14, build_master_v2):
        path = fn()
        print(f"OK: {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
