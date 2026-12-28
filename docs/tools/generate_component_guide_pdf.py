"""Generate FPGA_Nexus_Complete_Layer_and_Component_Guide.pdf.

Simple, presentation-ready guide explaining every layer, every active component,
how data moves end-to-end, database/storage layout, security protections, and
likely viva questions so the project can be explained clearly to a faculty guide.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from docs.tools.pdf_builder import (  # noqa: E402
    BG_LIGHT,
    BORDER,
    MUTED,
    NAVY,
    NAVY_MID,
    SLATE,
    TEAL,
    TEAL_LIGHT,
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
RED_SOFT = (0.992, 0.925, 0.925)
RED_LINE = (0.761, 0.231, 0.231)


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
    ctx.set_font_size(6.4)
    ctx.move_to(x + 6, y + 9.5)
    ctx.show_text(title)
    ctx.restore()


def draw_master_block_diagram(ctx, x: float, y: float, w: float, h: float) -> None:
    """Custom Cairo 8-layer architecture block diagram fitting CONTENT_W (~503 pt)."""
    pad = 4.0
    lw = w - 2 * pad

    # Layer 1: Clients
    y1 = y + 4
    _lane(ctx, x + pad, y1, lw, 42, "LAYER 1 — USERS & EXTERNAL CLIENTS (Bitstream generated on Host PC)", BG_LIGHT, MUTED)
    draw_box(ctx, x + 12, y1 + 14, 146, 23, "Standard User Browser", "role: user (HTTPS)", fill=WHITE, stroke=BLUE_LINE, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 174, y1 + 14, 146, 23, "Admin Browser", "role: admin (HTTPS + RBAC)", fill=WHITE, stroke=BLUE_LINE, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 336, y1 + 14, 151, 23, "Host CLI (host/client.py)", "Python SDK (HTTPS + Bearer)", fill=WHITE, stroke=GREEN_LINE, title_size=6.7, sub_size=5.4)

    # Layer 2: Web Frontend
    y2 = y1 + 52
    _lane(ctx, x + pad, y2, lw, 42, "LAYER 2 — WEB FRONTEND (web/ · Arctic White · Zero innerHTML · No Node.js)", BG_LIGHT, MUTED)
    draw_box(ctx, x + 12, y2 + 14, 108, 23, "index.html + CSS", "SPA shell + ?v=20261223.2", fill=WHITE, stroke=NAVY_MID, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 130, y2 + 14, 108, 23, "api.js", "Bearer + SHA-256 helper", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 248, y2 + 14, 114, 23, "app.js (User Portal)", "6 views · 5-step upload", fill=WHITE, stroke=GREEN_LINE, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 372, y2 + 14, 115, 23, "admin.js (Admin Portal)", "9 views · live DB KPIs", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=5.0)

    # Short clean vertical arrows between lane 1 and lane 2
    draw_arrow(ctx, x + 85, y1 + 46, x + 85, y2, BLUE_LINE)
    draw_arrow(ctx, x + 247, y1 + 46, x + 247, y2, BLUE_LINE)
    draw_arrow(ctx, x + 412, y1 + 46, x + 412, y2, GREEN_LINE, dashed=True)

    # Layer 3: Central Server
    y3 = y2 + 52
    _lane(ctx, x + pad, y3, lw, 44, "LAYER 3 — CENTRAL SERVER (server/ · TLS 1.2+ · default 127.0.0.1:8443)", BLUE_SOFT, BLUE_LINE)
    draw_box(ctx, x + 12, y3 + 14, 110, 25, "server/main.py", "CLI, pre-bind TLS, SIGHUP", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 132, y3 + 14, 112, 25, "server/app.py (REST)", "Limits, CSP, timeout=30", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 254, y3 + 14, 110, 25, "/ws/gateway Hub", "WSS auth, outbox=256", fill=WHITE, stroke=AMBER_LINE, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 374, y3 + 14, 113, 25, "server/db.py", "RBAC, scrypt, SQLite WAL", fill=WHITE, stroke=BLUE_LINE, title_size=6.2, sub_size=5.0)

    draw_arrow(ctx, x + 184, y2 + 42, x + 184, y3, BLUE_LINE)
    draw_arrow(ctx, x + 305, y2 + 42, x + 305, y3, BLUE_LINE)

    # Split Layer 4 (Storage) + Layer 5 (Shared Core)
    y4 = y3 + 54
    half_w = (lw - 10) / 2
    _lane(ctx, x + pad, y4, half_w + 18, 62, "LAYER 4 — SERVER STORAGE (data/server/)", BG_LIGHT, SLATE)
    draw_box(ctx, x + 12, y4 + 14, 118, 20, "central.db (0600)", "12 app tables + legacy", fill=WHITE, stroke=RED_LINE, title_size=5.9, sub_size=4.8)
    draw_box(ctx, x + 137, y4 + 14, 118, 20, "project_artifacts/", "0700 · Permanent (512 MiB)", fill=WHITE, stroke=GREEN_LINE, title_size=5.9, sub_size=4.8)
    draw_box(ctx, x + 12, y4 + 38, 118, 20, "bitstreams/ (0700)", "Temp job staging (168 h)", fill=WHITE, stroke=AMBER_LINE, title_size=5.9, sub_size=4.8)
    draw_box(ctx, x + 137, y4 + 38, 118, 20, "tls/*.crt & *.key", "0600 key · Dev cert", fill=WHITE, stroke=RED_LINE, title_size=5.9, sub_size=4.8)

    rx = x + pad + half_w + 28
    rw = lw - (half_w + 28)
    _lane(ctx, rx, y4, rw, 62, "LAYER 5 — SHARED CORE (common/)", PURPLE_SOFT, PURPLE_LINE)
    bw = (rw - 18) / 2
    draw_box(ctx, rx + 6, y4 + 14, bw, 20, "security.py", "scrypt, tokens, 0600", fill=WHITE, stroke=PURPLE_LINE, title_size=5.9, sub_size=4.8)
    draw_box(ctx, rx + 12 + bw, y4 + 14, bw, 20, "bitstream.py", ".bit header, 64 MiB", fill=WHITE, stroke=PURPLE_LINE, title_size=5.9, sub_size=4.8)
    draw_box(ctx, rx + 6, y4 + 38, bw, 20, "boards.py", "pynq_z2 allowlist", fill=WHITE, stroke=PURPLE_LINE, title_size=5.9, sub_size=4.8)
    draw_box(ctx, rx + 12 + bw, y4 + 38, bw, 20, "ws.py", "Stdlib RFC 6455 WS", fill=WHITE, stroke=PURPLE_LINE, title_size=5.9, sub_size=4.8)

    # Clean non-crossing arrows between layer 3 and layers 4/5
    draw_arrow(ctx, x + 135, y3 + 44, x + 135, y4, BLUE_LINE, dashed=True)
    draw_arrow(ctx, x + 385, y3 + 44, x + 385, y4, PURPLE_LINE, dashed=True)

    # Layer 6: Gateway Agent
    y6 = y4 + 74
    _lane(ctx, x + pad, y6, lw, 68, "LAYER 6 — GATEWAY AGENT (gateway/ · Outbound-Only · Zero Open Inbound Ports)", GREEN_SOFT, GREEN_LINE)
    draw_box(ctx, x + 12, y6 + 14, 110, 22, "agent.py / config.py", "CLI, token-file, SIGTERM", fill=WHITE, stroke=GREEN_LINE, title_size=6.1, sub_size=4.9)
    draw_box(ctx, x + 132, y6 + 14, 112, 22, "remote_client.py", "WSS client, queues 512/64", fill=WHITE, stroke=AMBER_LINE, title_size=6.1, sub_size=4.9)
    draw_box(ctx, x + 254, y6 + 14, 110, 22, "job_manager.py", "Per-board FIFO + logs", fill=WHITE, stroke=GREEN_LINE, title_size=6.1, sub_size=4.9)
    draw_box(ctx, x + 374, y6 + 14, 113, 22, "board_manager.py", "6-axis state & lock", fill=WHITE, stroke=GREEN_LINE, title_size=6.1, sub_size=4.9)

    draw_box(ctx, x + 12, y6 + 41, 110, 22, "programmer.py", "flock, shell=False, killpg", fill=WHITE, stroke=RED_LINE, title_size=6.1, sub_size=4.9)
    draw_box(ctx, x + 132, y6 + 41, 112, 22, "detector.py", "lsusb, udevadm, JTAG", fill=WHITE, stroke=AMBER_LINE, title_size=6.1, sub_size=4.9)
    draw_box(ctx, x + 254, y6 + 41, 110, 22, "inventory.py", "boards.json usb_path", fill=WHITE, stroke=GREEN_LINE, title_size=6.1, sub_size=4.9)
    draw_box(ctx, x + 374, y6 + 41, 113, 22, "gateway.db & token", "0600 local state/logs", fill=WHITE, stroke=RED_LINE, title_size=6.1, sub_size=4.9)

    # Clean vertical WSS / HTTPS link through center gap between Layer 4 & Layer 5
    gx_mid = x + pad + half_w + 23
    draw_arrow(ctx, gx_mid, y6, gx_mid, y3 + 44, AMBER_LINE)
    draw_arrow(ctx, x + 385, y6, x + 385, y4 + 62, PURPLE_LINE, dashed=True)

    # Split Layer 7 (Hardware) + Layer 8 (Deploy)
    y7 = y6 + 80
    _lane(ctx, x + pad, y7, 250, 42, "LAYER 7 — PHYSICAL HARDWARE (No SD/Linux/SSH)", AMBER_SOFT, AMBER_LINE)
    draw_box(ctx, x + 12, y7 + 14, 114, 22, "FTDI USB-JTAG Cable", "0403:6010 · plugdev", fill=WHITE, stroke=AMBER_LINE, title_size=6.0, sub_size=4.9)
    draw_box(ctx, x + 134, y7 + 14, 112, 22, "PYNQ-Z2 (XC7Z020)", "JP4=JTAG · LED0 ~1 Hz", fill=WHITE, stroke=AMBER_LINE, title_size=6.0, sub_size=4.9)

    _lane(ctx, x + pad + 260, y7, lw - 260, 42, "LAYER 8 — DEPLOY TEMPLATES (deploy/ · Not Installed)", BG_LIGHT, MUTED)
    draw_box(ctx, x + pad + 268, y7 + 14, 108, 22, "systemd/*.service", "fpga-nexus, LoadCredential", fill=WHITE, stroke=MUTED, title_size=5.9, sub_size=4.8)
    draw_box(ctx, x + pad + 383, y7 + 14, 104, 22, "*.example configs", "gateway.env, boards.json", fill=WHITE, stroke=MUTED, title_size=5.9, sub_size=4.8)

    draw_arrow(ctx, x + 69, y6 + 68, x + 69, y7, GREEN_LINE)
    draw_arrow(ctx, x + 188, y6 + 68, x + 188, y7, AMBER_LINE)
    draw_arrow(ctx, x + 126, y7 + 25, x + 134, y7 + 25, AMBER_LINE)
    draw_arrow(ctx, x + 368, y7, x + 368, y6 + 68, MUTED, dashed=True)


def draw_storage_map(ctx, x: float, y: float, w: float, h: float) -> None:
    """Visual separation of central.db, permanent library, temp staging, and gateway.db."""
    _lane(ctx, x + 4, y + 4, 240, 148, "SERVER DATABASE: data/server/central.db (0600, WAL)", BLUE_SOFT, BLUE_LINE)
    draw_box(ctx, x + 14, y + 20, 220, 26, "Identity & Audit", "users · sessions · hosts · audit_log", fill=WHITE, stroke=BLUE_LINE, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 14, y + 51, 220, 26, "Hardware & Reservations", "gateways · boards · reservations (unique active)", fill=WHITE, stroke=BLUE_LINE, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 14, y + 82, 220, 26, "Projects, Artifacts & Jobs", "projects · project_artifacts · remote_jobs · job_events", fill=WHITE, stroke=GREEN_LINE, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 14, y + 113, 220, 26, "Config & Historical", "platform_settings · sqlite_sequence · ssh_sessions (dormant)", fill=WHITE, stroke=MUTED, title_size=6.7, sub_size=5.2)

    _lane(ctx, x + 256, y + 4, 243, 82, "SERVER FILESYSTEM DIRS & TLS", BG_LIGHT, SLATE)
    draw_box(ctx, x + 266, y + 20, 223, 20, "project_artifacts/ (0700) — PERMANENT", "Up to 100 files / 512 MiB per project · Never TTL-purged", fill=GREEN_SOFT, stroke=GREEN_LINE, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 266, y + 44, 223, 20, "bitstreams/ (0700) — TEMPORARY STAGING", "168 h TTL · 2 GiB quota · 1 h orphan cleanup · 410 after purge", fill=AMBER_SOFT, stroke=AMBER_LINE, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 266, y + 66, 223, 15, "tls/lan_dev.crt & *.key (0600, gitignored)", "", fill=RED_SOFT, stroke=RED_LINE, title_size=5.8, sub_size=4.6)

    _lane(ctx, x + 256, y + 92, 243, 60, "GATEWAY LOCAL STATE (data/)", GREEN_SOFT, GREEN_LINE)
    draw_box(ctx, x + 266, y + 108, 108, 34, "gateway.db (0600)", "jobs · job_logs\nboard_states · seq", fill=WHITE, stroke=GREEN_LINE, title_size=6.2, sub_size=5.0)
    draw_box(ctx, x + 381, y + 108, 108, 34, "Local Runtime Files", "gateway.token (0600)\njobs/ locks/ logs/", fill=WHITE, stroke=RED_LINE, title_size=6.2, sub_size=5.0)

    draw_arrow(ctx, x + 234, y + 90, x + 266, y + 30, GREEN_LINE, dashed=True)
    draw_arrow(ctx, x + 234, y + 96, x + 266, y + 54, AMBER_LINE, dashed=True)


def draw_twelve_step_flow(ctx, x: float, y: float, w: float, h: float) -> None:
    """Clean 3x4 grid depicting the 12-step programming workflow."""
    steps = [
        ("1. Login", "scrypt + token", BLUE_LINE),
        ("2. Live Scan", "USB + JTAG -> WSS", AMBER_LINE),
        ("3. Reserve", "Unique board lock", BLUE_LINE),
        ("4. Upload .bit", "Once to My Projects", GREEN_LINE),
        ("5. Save Forever", "project_artifacts/", GREEN_LINE),
        ("6. Submit Job", "Stage temp copy", GREEN_LINE),
        ("7. Dispatch", "WSS job_dispatch", AMBER_LINE),
        ("8. Fetch .bit", "Regex + no-store", GREEN_LINE),
        ("9. FIFO & Lock", "queue + flock", NAVY_MID),
        ("10. Flash FPGA", "openFPGALoader", RED_LINE),
        ("11. Status/Logs", "Allowlisted result", AMBER_LINE),
        ("12. Confirm/Free", "LED OK -> release", BLUE_LINE),
    ]
    bw, bh = 112, 34
    gx, gy = 14, 18
    x0 = x + 6
    y0 = y + 8

    for idx, (title, sub, color) in enumerate(steps):
        row = idx // 4
        col = idx % 4
        bx = x0 + col * (bw + gx)
        by = y0 + row * (bh + gy)
        draw_box(ctx, bx, by, bw, bh, title, sub, fill=WHITE, stroke=color, title_size=6.8, sub_size=5.3)
        if col < 3:
            draw_arrow(ctx, bx + bw, by + bh / 2, bx + bw + gx, by + bh / 2, color)
        elif row < 2:
            # Wrap connector from end of row to start of next row
            ctx.save()
            ctx.set_source_rgb(*MUTED)
            ctx.set_line_width(0.9)
            ctx.set_dash([3, 2])
            mx = bx + bw + 5
            ny = by + bh + gy / 2
            ctx.move_to(bx + bw, by + bh / 2)
            ctx.line_to(mx, by + bh / 2)
            ctx.line_to(mx, ny)
            ctx.line_to(x0 - 3, ny)
            ctx.line_to(x0 - 3, by + bh + gy + bh / 2)
            ctx.line_to(x0, by + bh + gy + bh / 2)
            ctx.stroke()
            ctx.restore()


def build_report() -> Path:
    out_path = REPO_ROOT / "docs" / "FPGA_Nexus_Complete_Layer_and_Component_Guide.pdf"
    meta = DocMeta(
        project="FPGA Nexus",
        report_title="Complete System, Layer & Component Guide",
        subtitle="Simple Plain-Language Explanation of Every Layer, File, Data Flow, Security Control & Viva Q&A",
        milestone_label="Architecture Guide",
        document_id="FNX-GUIDE-V1",
        version="1.0",
        date_str="2026-12-24",
        status_label="CURRENT (127/127 PASS)",
        target_board="PYNQ-Z2 (xc7z020clg400-1)",
        extra_meta=[
            ("Active Architecture", "Direct USB-JTAG via openFPGALoader (No SD/Linux/SSH on board)"),
            ("Central Server", "Python 3.12 stdlib HTTPS REST + WSS Hub (SQLite WAL)"),
            ("Gateway Agent", "Outbound-only Ubuntu 24.04 daemon (zero open inbound ports)"),
            ("Automated Suite", "127 / 127 tests PASS (22 unittest modules)"),
            ("Hardware Proof", "PYNQ-Z2 JP4=JTAG · LED0 blinking ~1 Hz confirmed"),
        ],
        cover_summary=(
            "This guide explains the entire FPGA Nexus project from top to bottom in simple, everyday language "
            "so you can present and defend every part of the system confidently to your professor. It walks through "
            "all 8 architecture layers, explains what each component actually does, shows how data moves from "
            "a browser click to a blinking FPGA LED, clarifies how storage and security work, and ends with a "
            "quick viva Q&A cheat sheet and plain-English glossary."
        ),
        cover_highlights=[
            ("Layers", "8 Active", "TESTED"),
            ("Components", "31 Blocks", "TESTED"),
            ("Auto Tests", "127 / 127", "PASS"),
            ("Hardware", "LED0 ~1 Hz", "VERIFIED"),
        ],
    )

    rb = ReportBuilder(meta)

    # ── SECTION 01 ──
    rb.h1("The Big Picture (30-Second Explanation)", "01")
    rb.p(
        "If your professor asks, 'In two sentences, what is FPGA Nexus?', you can say: "
        "FPGA Nexus is a secure website that lets students and researchers share physical FPGA boards over a lab network. "
        "Users compile their FPGA design (`.bit` file) on their own laptop, upload it once to their project on the website, "
        "reserve an available board, and press a button — a Linux gateway PC wired to the board automatically flashes the "
        "chip over USB-JTAG and shows the logs back in the browser."
    )
    rb.callout(
        "NOTE",
        "Simple Real-World Analogy",
        "Think of the Ubuntu Gateway PC as a trusted lab assistant sitting physically next to the FPGA board. "
        "The website is the front desk where students book a time slot and drop off their design file. "
        "The lab assistant checks the booking, verifies the file is genuine, plugs it straight into the chip via USB-JTAG, "
        "and reports back whether it worked — without ever letting students run random commands on the lab PC.",
    )
    rb.h2("Why We Built It This Way (Old vs New Architecture)")
    rb.table(
        ["Topic", "Old Approach (Deprecated)", "Current Approach (Active)"],
        [
            ["Board OS & SD Card", "Required PYNQ Linux image on microSD card", "No SD card and no Linux on the FPGA board"],
            ["Board Ethernet", "Needed extra USB-Ethernet adapter + static IP", "No separate Ethernet cable to the board"],
            ["User Access", "Browser SSH terminal directly into board Linux", "Direct USB-JTAG flashing — no board SSH"],
            ["Where Synthesis Runs", "Host PC (never on gateway)", "Still Host PC (gateway never runs Vivado/Yosys)"],
            ["Programming Method", "USB-JTAG / SSH hybrid plan", "Direct USB-JTAG via `openFPGALoader` (SRAM load)"],
            ["Hardware Result", "M15 stopped at PHY link (no SD card)", "LED0 blinking at ~1 Hz physically verified"],
        ],
        col_ratios=[0.24, 0.38, 0.38],
        font_size=7.4,
    )
    rb.p(
        "Why is this better? Because removing PYNQ Linux, microSD cards, extra Ethernet cables, and SSH lowers cost, "
        "removes failure points, and works the same way for bare-metal FPGA boards that do not even run Linux."
    )
    rb.diagram(
        396,
        draw_master_block_diagram,
        "Figure 1 — Complete 8-layer block diagram of FPGA Nexus showing every active component and data path.",
    )

    # ── SECTION 02 ──
    rb.h1("Layer 1 — Users & External Clients", "02")
    rb.p(
        "Layer 1 is everyone sitting outside the lab system who interacts with FPGA Nexus. "
        "One core rule applies here: all FPGA coding, synthesis, placement, routing, and `.bit` generation happen on "
        "the user's own PC (the Host PC), never on the central server or gateway."
    )
    rb.table(
        ["Component", "What It Is (Simple Words)", "Exact Work It Performs", "Key Rule / Protection"],
        [
            [
                "Standard User Browser\n(`role: user`)",
                "A normal student or researcher opening the website.",
                "Creates an account, logs in, checks which boards are actually powered on, reserves a board, saves `.bit` files permanently in My Projects, starts programming, checks logs, confirms LED/hardware works, and releases the board.",
                "Self-registration always assigns `role = user`. Cannot view raw USB/gateway internals or other users' files.",
            ],
            [
                "Administrator Browser\n(`role: admin`)",
                "The lab manager or professor opening the same website with admin rights.",
                "Opens the separate Admin Portal to approve or suspend accounts, manage roles, put boards into maintenance mode, inspect live gateway heartbeats, view analytics charts, inspect audit logs, change lab policy settings, and export CSV reports.",
                "Every admin action is enforced on the backend (`_require_admin()`), never just hidden in the browser. Last active admin cannot be removed.",
            ],
            [
                "Host CLI / SDK\n(`host/client.py`)",
                "An optional command-line Python tool for people who prefer terminals over clicking.",
                "Registers a host PC, checks board status, reserves/releases a board, and uploads a local `.bit` file directly over encrypted HTTPS (`boards`, `reserve`, `submit`, `release`, `status`).",
                "Refuses plain unencrypted `http://` to any non-loopback remote server so tokens cannot leak across the network.",
            ],
        ],
        col_ratios=[0.20, 0.21, 0.36, 0.23],
        font_size=7.2,
    )

    # ── SECTION 03 ──
    rb.h1("Layer 2 — Web Frontend (web/)", "03")
    rb.p(
        "Layer 2 is the Arctic White website that runs inside the user's browser. "
        "It uses plain HTML5, CSS3, and modern JavaScript with zero frameworks, zero Node.js/npm build step, "
        "and zero external CDN links — so it works reliably even in an offline college lab network."
    )
    rb.table(
        ["File / Component", "Simple Meaning", "Exact Work It Performs"],
        [
            [
                "`web/index.html` &\n`web/static/css/styles.css`",
                "The skeleton and clean Arctic White look of the website.",
                "Contains both `#user-portal` (6 screens) and `#admin-portal` (9 screens) sharing one login page. Adds version tags (`?v=20261223.2`) to CSS/JS links so browsers always download fresh updates instead of stale cached copies. Uses strict CSP-compatible markup (no inline JavaScript).",
            ],
            [
                "`web/static/js/api.js`",
                "The website's messenger and fingerprint calculator.",
                "Wraps every `fetch()` API call to the central server, keeps the user's temporary login token in `sessionStorage`, adds the `Authorization: Bearer` header automatically, calculates a browser-side `SHA-256` fingerprint before uploading a `.bit` file, and converts error codes into readable messages.",
            ],
            [
                "`web/static/js/app.js`\n(User Portal Logic)",
                "The brain of the 6 student screens.",
                "Runs Dashboard, Explore Boards (shows live availability only; USB-JTAG badges removed), My Projects (multi-file permanent `.bit` library), the 5-step Upload & Program flow (select board -> project -> saved file -> highlight -> program), My Jobs (with persistent `#last-submission-card` status tracker), and My Account.",
            ],
            [
                "`web/static/js/admin.js`\n(Admin Portal Logic)",
                "The brain of the 9 administrator screens.",
                "Displays live database-backed KPIs, registration/job trend charts, User Management, Reservations, Hardware & Gateways diagnostics (keeps USB/JTAG/heartbeat info here), Jobs, Projects, Analytics, Audit & Security log, and Settings. No hardcoded fake numbers.",
            ],
        ],
        col_ratios=[0.24, 0.22, 0.54],
        font_size=7.3,
    )
    rb.callout(
        "SECURITY",
        "Why Zero innerHTML Matters",
        "Every dynamic string rendered in `app.js` and `admin.js` uses safe DOM calls (`textContent`, `createElement`). "
        "We never insert untrusted text via `innerHTML`, `outerHTML`, or `document.write`. Even if someone names a project "
        "`<script>alert(1)</script>`, the browser prints those exact characters safely instead of running a script (XSS prevention).",
    )

    # ── SECTION 04 ──
    rb.h1("Layer 3 — Central Server (server/)", "04")
    rb.p(
        "Layer 3 is the central coordinator — the rulebook and traffic controller of FPGA Nexus. "
        "It runs using Python 3.12's built-in `ThreadingHTTPServer` wrapped in TLS 1.2+ encryption "
        "(default bind: `127.0.0.1:8443`, configurable via `--host` for controlled LAN testing)."
    )
    rb.table(
        ["Component", "Simple Analogy", "Exact Work It Performs", "Key Hardening / Limits"],
        [
            [
                "`server/main.py`\n(CLI & TLS Supervisor)",
                "The building manager who unlocks doors safely.",
                "Builds and checks the TLS `SSLContext` BEFORE opening the listening socket. Supports `SIGHUP` to reload renewed certificates without dropping active connections (keeps old cert if new one fails). Provides `--create-admin`, `--set-user-role`, `--provision-gateway` (`0600`, never prints token), `--revoke-gateway`, retention flags, and optional `--with-local-gateway`.",
                "Fails closed if TLS cert/key is broken. Refuses plain HTTP on non-loopback hosts unless explicit dev flag is set.",
            ],
            [
                "`server/app.py`\n(REST Router)",
                "The reception desk checking every request.",
                "Serves the website files and all `/api/v1/*` JSON/binary endpoints plus `/health`. Adds `CSP`, `X-Content-Type-Options: nosniff`, `Cache-Control`, and `HSTS` (on TLS). Serves staged `.bit` files to gateways.",
                "Masks `Server: FPGA-Nexus` header. Socket `timeout=30 s`. Login limiter + `30/min` per-user upload limiter (capped at `4096` keys). Rejects non-JSON `Content-Type` (`415`), null bytes in `DELETE`, bad `?limit=` (`400`), `/` or `\\` in `X-Filename`, and symlinks in downloads.",
            ],
            [
                "`/ws/gateway` Hub\n(inside `server/app.py`)",
                "Encrypted hotline where lab PCs dial in.",
                "Pure-stdlib RFC 6455 WebSocket endpoint. Authenticates each gateway using its secret Bearer token, receives periodic heartbeats and live hardware scan results, dispatches `job_dispatch` messages, and collects `job_update` / `job_result` updates.",
                "Checks `Sec-WebSocket-Version: 13` and 16-byte base64 `Sec-WebSocket-Key`. Bounds per-gateway outbox queue to `256` messages. Allowlists status/hardware values and integer `return_code`.",
            ],
            [
                "`server/db.py`\n(`CentralStore`)",
                "The strict accountant & security guard.",
                "Manages all rules over parameterized SQLite WAL queries: user login/sessions, RBAC, ownership isolation, strict live board availability (gateway online + USB & JTAG matched + not busy/maintenance), unique active reservation per board, project bitstream library, job lifecycle, retention purge, CSV export, and audit logging.",
                "Uses `scrypt` + dummy check on unknown usernames (stops timing attacks). Blocks cross-gateway hijack of online boards (audited). Terminal job states (`cancelled`, `programmed`, `failed`) are immutable. Escapes leading-space CSV formulas.",
            ],
        ],
        col_ratios=[0.20, 0.16, 0.37, 0.27],
        font_size=7.0,
    )

    # ── SECTION 05 ──
    rb.h1("Layer 4 — Storage, Databases & TLS Files", "05")
    rb.p(
        "A very common question during project reviews is: 'Where are the uploaded `.bit` files stored — inside SQLite or on disk?' "
        "The answer is: binary `.bit` files are NOT stuffed inside SQLite (which would bloat and slow down the database). "
        "Instead, SQLite stores only the metadata (filename, owner, SHA-256, size, date, project ID), while the actual binary `.bit` "
        "files live safely inside locked filesystem folders (`0700`)."
    )
    rb.diagram(
        166,
        draw_storage_map,
        "Figure 2 — Separation of SQLite metadata tables, permanent project bitstreams, temporary job staging, and gateway local state.",
    )
    rb.page_break()
    rb.h2("Every Database Table Explained Simply")
    rb.table(
        ["Database / Table", "Plain-English Meaning"],
        [
            ["`central.db` — `users`", "Registered accounts, `scrypt` password hashes, role (`user` or `admin`), full name, email, status (`active`/`pending`/`suspended`)."],
            ["`central.db` — `sessions`", "Active login tokens stored ONLY as SHA-256 hashes (never plaintext), with expiry and logout/password-change revocation."],
            ["`central.db` — `hosts`", "Optional host machines registered through `host/client.py`."],
            ["`central.db` — `audit_log`", "Append-only security record of logins, suspensions, role changes, admin denials, and blocked board hijacks."],
            ["`central.db` — `gateways`", "Registered gateway PCs (e.g., `gw-local-01`), their hashed auth tokens, online/offline state, and last heartbeat timestamp."],
            ["`central.db` — `boards`", "Live board records: USB/JTAG detection, expected FPGA part, owning gateway ID, maintenance flag, last scan time."],
            ["`central.db` — `reservations`", "Board bookings with owner, start/expiry TTL, and a partial unique index ensuring only ONE active booking per board."],
            ["`central.db` — `projects`", "User-owned FPGA projects (name, description, target board model, metadata)."],
            ["`central.db` — `project_artifacts`", "Permanent `.bit` library entries (unique `artifact_id`, original display filename, SHA-256, byte size, upload timestamp)."],
            ["`central.db` — `remote_jobs`", "Every programming job: user, board, project/artifact link, status, return code, duration, hardware verification status."],
            ["`central.db` — `job_events`", "Chronological history log of state transitions for each programming job."],
            ["`central.db` — `platform_settings`", "Admin-configurable lab rules (reservation min/max TTL, concurrent limit, registration policy, maintenance, retention)."],
            ["`central.db` — `sqlite_sequence`", "SQLite's internal counter table for auto-increment IDs."],
            ["`central.db` — `ssh_sessions`", "Dormant read-only legacy table kept strictly for historical preservation (zero active SSH routes exist)."],
            ["`gateway.db` — `jobs`, `job_logs`, `board_states`", "Local gateway execution queue, captured `openFPGALoader` stdout/stderr lines, and 6-axis board state snapshots."],
        ],
        col_ratios=[0.33, 0.67],
        font_size=7.1,
    )
    rb.callout(
        "IMPORTANT",
        "Permanent Library vs Temporary Staging (Key Difference)",
        "`data/server/project_artifacts/` (`0700`) keeps the user's saved `.bit` files permanently (up to `100` files / `512 MiB` per project) "
        "so users can log out, switch PCs, and reprogram without re-uploading. When a job starts, the server copies that file into "
        "`data/server/bitstreams/` (`0700`) for the gateway to fetch. That staging folder auto-cleans completed copies after `168 hours` "
        "(7 days) or above `2 GiB`, and removes orphaned `.uploading.bit` temp files after `1 hour` — returning `410 Gone` if a purged job "
        "is requested later. Active running jobs are never deleted.",
    )

    # ── SECTION 06 ──
    rb.h1("Layer 5 — Shared Core Library (common/)", "06")
    rb.p(
        "Instead of copying the same security and validation code into both the server and the gateway, "
        "shared logic lives once inside `common/`. Every module here uses pure Python standard library — except "
        "`common/security.py`, which optionally imports system `cryptography` only for generating local self-signed dev certs "
        "and warning when a certificate is close to expiring."
    )
    rb.table(
        ["Module", "Simple Purpose", "Exact Work & Safety Guarantees"],
        [
            [
                "`common/security.py`",
                "Shared toolbox for passwords, tokens, keys, and certs.",
                "Hashes/verifies passwords using `scrypt` with strict upper bounds on `n` (`1024..131072`, power of 2), `r` (`1..16`), and `p` (`1..8`) so a tampered DB cannot stall CPU/RAM. Provides `dummy_verify_password()`, 256-bit random token generation (`SHA-256` hashed before DB storage), atomic `0600` secret/key file writes (`os.open(..., 0o600)`), cert expiry warnings, and secret redaction.",
            ],
            [
                "`common/bitstream.py`",
                "Quality inspector for `.bit` files.",
                "Reads Xilinx 7-series `.bit` headers before programming: verifies file extension, rejects empty/directory/oversized files (`64 MiB` max), checks header lengths and FPGA sync word, blocks path traversal, and computes `SHA-256` digests.",
            ],
            [
                "`common/boards.py`",
                "Official menu of approved FPGA boards.",
                "Holds the strict `SUPPORTED_BOARDS` allowlist. Right now ONLY `pynq_z2` (`xc7z020clg400-1`, `0403:6010`, `openFPGALoader -b pynq_z2`) is enabled because it is physically tested. Rejects arbitrary or unverified board IDs with `UnsupportedBoardError`.",
            ],
            [
                "`common/ws.py`",
                "Built-in WebSocket messenger.",
                "Implements minimal RFC 6455 WebSocket client framing directly over Python TCP/TLS sockets (zero pip installs needed) with IPv6-safe `Host:` header formatting (`[::1]:port`).",
            ],
        ],
        col_ratios=[0.22, 0.24, 0.54],
        font_size=7.3,
    )

    # ── SECTION 07 ──
    rb.h1("Layer 6 — Gateway Agent (gateway/)", "07")
    rb.p(
        "The Gateway Agent runs on the Ubuntu PC that is physically plugged into the PYNQ-Z2 board. "
        "Notice its most important networking property: it opens ZERO incoming ports. It only dials outbound to the "
        "central server over encrypted `wss://` and `https://`. That means even behind a strict campus firewall or NAT, "
        "attackers cannot connect directly to the gateway."
    )
    rb.table(
        ["Component", "Simple Meaning", "Exact Work It Performs"],
        [
            [
                "`gateway/agent.py` &\n`gateway/config.py`",
                "The starter switch and settings card.",
                "CLI supporting `scan`, `list-usb`, `boards`, `validate`, `program`, `jobs`, `board-status`, and `run-agent`. Loads the secret token from `--token-file` (`0600`/`0400`/`0640`, no symlinks), `$CREDENTIALS_DIRECTORY`, env var, or TTY prompt — never printing the token. Sets `120 s` programming timeout and stops cleanly on `SIGTERM`.",
            ],
            [
                "`gateway/services/\nremote_client.py`",
                "The gateway's messenger to the central server.",
                "Maintains the outbound WSS connection, sends periodic heartbeats and USB/JTAG scan reports, receives jobs, and downloads `.bit` files over HTTPS. Checks `download_path` against strict `SAFE_DOWNLOAD_PATH_RE` before attaching its secret token (stops URL trickery). Caps `_outbox` at `512` and `_intake_queues` at `64`, and uses non-blocking `_scan_lock` so scan threads cannot pile up.",
            ],
            [
                "`gateway/services/\njob_manager.py`",
                "The single-file waiting line (queue manager).",
                "Maintains a persistent per-board FIFO (First-In, First-Out) queue in `gateway.db` (`0600`). A worker thread processes jobs strictly one at a time per board, blocks duplicate/invalid IDs, cancels queued jobs safely, rejects cancelling already-finished jobs, and records every line of programming output.",
            ],
            [
                "`gateway/services/\nboard_manager.py`",
                "The honest status board for hardware.",
                "Tracks 6 separate state axes: `hardware_detected`, `operational_status` (`offline`/`operational`/`fault`), `availability`, `reservation_state`, `programming_state` (`idle`/`programming`), and `error_state`. USB-only without matching JTAG ID is NEVER marked `available`.",
            ],
            [
                "`gateway/services/\nprogrammer.py`",
                "The careful technician who flashes the chip.",
                "Re-validates the `.bit` file, acquires BOTH an in-process `threading.Lock` AND a cross-process OS `fcntl.flock`, builds a fixed `openFPGALoader` argument list with `shell=False` (impossible to inject shell commands), runs inside its own process group (`start_new_session=True`), and kills the entire process group if the `120 s` timeout hits.",
            ],
            [
                "`gateway/hardware/\ndetector.py`",
                "The eyes checking what is plugged in.",
                "Runs `lsusb`, `udevadm`, and `openFPGALoader --detect` to check USB presence and FPGA JTAG chain IDs (stripping NUL bytes). Validates `busdev_num` and `ftdi_serial` selectors strictly with regexes so metacharacters like `;` or `$(...)` are rejected.",
            ],
            [
                "`gateway/hardware/\ninventory.py`",
                "The port-label map for multiple identical boards.",
                "Single-board setups default to `pynq_z2`. When multiple identical boards share the same factory FTDI serial (like `1234-tul`), an optional `boards.json` pins each board ID (`pynq_z2_slot1`, etc.) to its stable physical sysfs `usb_path`. If ambiguous, it fails closed rather than flashing the wrong board.",
            ],
            [
                "Gateway Local State\n(`data/`)",
                "The gateway's private notebook.",
                "`gateway.db` (`0600`) stores local queue/logs/states. `gateway.token` (`0600`, gitignored) holds the auth secret. `jobs/` holds temporary `.bit` downloads (cleaned up after execution). `locks/` holds `flock` files. `logs/programming.log` stores local history.",
            ],
        ],
        col_ratios=[0.22, 0.21, 0.57],
        font_size=7.0,
    )

    # ── SECTION 08 ──
    rb.h1("Layer 7 (Hardware) & Layer 8 (Deploy Templates)", "08")
    rb.h2("Layer 7 — Physical FPGA Hardware")
    rb.table(
        ["Hardware Item", "Details & Verified Facts", "Why It Matters"],
        [
            [
                "FTDI USB-JTAG Cable\n(Port J14, `0403:6010`)",
                "Onboard FT2232H dual-channel USB bridge (`If 0` = Channel A JTAG, `If 1` = Channel B UART). Linux rule `/lib/udev/rules.d/99-openfpgaloader.rules` assigns `GROUP=\"plugdev\", MODE=\"664\"`.",
                "Because `plugdev` allows non-root USB access, the gateway never needs dangerous `sudo`/root privileges to flash the FPGA.",
            ],
            [
                "PYNQ-Z2 Board\n(`xc7z020clg400-1`)",
                "Xilinx Zynq-7000 board with jumper `JP4` set to `JTAG`. Detection matches ARM Cortex-A9 DAP (`0x4ba00477`) and XC7Z020 PL TAP (`0x3727093`). Volatile SRAM load takes ~5.6–5.9 s (`Load SRAM: 100.00%`, `rc=0`).",
                "Zero SD card, zero PYNQ Linux, zero board Ethernet, zero SSH needed. LED0 blinking at ~1 Hz was physically confirmed by the operator.",
            ],
        ],
        col_ratios=[0.24, 0.44, 0.32],
        font_size=7.3,
    )
    rb.h2("Layer 8 — Production Deployment Templates (deploy/ — Not Installed Yet)")
    rb.table(
        ["Template File", "Purpose for Future Separate-Machine Production Rollout"],
        [
            [
                "`deploy/systemd/fpga-nexus-server.service`\n`deploy/systemd/fpga-nexus-gateway.service`",
                "Prepared for `/opt/fpga-nexus` under a dedicated non-root `fpga-nexus` account. Uses `LoadCredential=gateway_token`, `ProtectSystem=strict` (read-only code), `UMask=0027`, automatic restarts, and `SupplementaryGroups=plugdev` on the gateway.",
            ],
            [
                "`deploy/env/gateway.env.example`\n`deploy/boards.json.example`",
                "Safe templates showing non-secret URLs/IDs and how to map multiple identical boards (`pynq_z2_slot1`, `pynq_z2_slot2`) by physical USB path. No real tokens or passwords appear in these files.",
            ],
        ],
        col_ratios=[0.36, 0.64],
        font_size=7.3,
    )
    rb.callout(
        "WARNING",
        "Always Be Honest About Deployment Status",
        "If sir asks whether this is already running as a full college-wide production service: clearly state that the `systemd` "
        "units and institutional CA TLS certificate are prepared as templates/plans but NOT installed yet. Current verified operation "
        "is local/LAN prototype testing with a self-signed development certificate.",
    )

    # ── SECTION 09 ──
    rb.h1("End-to-End Story: What Happens When You Click Program", "09")
    rb.diagram(
        158,
        draw_twelve_step_flow,
        "Figure 3 — Complete 12-step runtime flow from user login through physical USB-JTAG flashing and board release.",
    )
    rb.table(
        ["Step", "Who -> Who", "What Actually Happens (Plain Words)"],
        [
            ["1", "User -> Server", "User logs in (`POST /api/v1/auth/login`). Server checks `scrypt` password hash (running a dummy check if username is missing) and returns a 256-bit Bearer token stored in `sessionStorage`."],
            ["2", "Gateway -> Server", "Gateway runs `lsusb`/`udevadm`/JTAG scan and sends heartbeat + status over WSS. If the board is powered off or gateway disconnects/goes stale, the board shows OFFLINE and blocks bookings."],
            ["3", "User -> Server", "User reserves an available board (`POST /api/v1/boards/{id}/reserve`). SQLite partial unique index guarantees nobody else can book the same board at the same time."],
            ["4", "User -> Server", "In **My Projects**, user uploads a `.bit` file once. Browser computes its `SHA-256` fingerprint before upload (`POST /api/v1/projects/{pid}/artifacts`)."],
            ["5", "Server -> Disk", "Server checks extension, `64 MiB` limit, Xilinx header & sync word, SHA-256, and project quota (`100` files / `512 MiB`), then writes atomically to `project_artifacts/{artifact_id}.bit` (`0700`)."],
            ["6", "User -> Server", "In **Upload & Program**, user picks board, project, and saved `.bit` (no re-upload). Server verifies ownership & reservation, copies file to `bitstreams/{job_id}.bit`, creates job (`202`)."],
            ["7", "Server -> Gateway", "Server pushes `job_dispatch` (job ID, download path, SHA-256, board ID) over the WSS hub's bounded outbox (`256`)."],
            ["8", "Gateway -> Server", "Gateway checks `download_path` against `SAFE_DOWNLOAD_PATH_RE`, downloads staged `.bit` via HTTPS (symlink-safe, `no-store`), and verifies integrity."],
            ["9", "Gateway -> Queue", "`GatewayJobManager` places the job in the board's persistent FIFO queue (`gateway.db`). `FPGAProgrammer` acquires in-process lock + OS `flock` and re-verifies SHA-256 & JTAG ID."],
            ["10", "Programmer -> FPGA", "Launches `openFPGALoader -b pynq_z2 ...` (`shell=False`, `start_new_session=True`, `120 s` timeout) to load volatile SRAM directly over FT2232H USB-JTAG."],
            ["11", "Gateway -> Server", "Captures exit code, duration, and stdout/stderr logs in `gateway.db`, then sends allowlisted `job_update` / `job_result` back over WSS. Terminal states cannot be overwritten."],
            ["12", "User -> Server", "User reads logs, visually confirms physical output (e.g., LED0 blinking ~1 Hz), clicks hardware confirm, and releases the board reservation for the next user."],
        ],
        col_ratios=[0.09, 0.21, 0.70],
        font_size=7.0,
    )

    # ── SECTION 10 ──
    rb.h1("Viva Q&A Cheat Sheet & Plain-English Glossary", "10")
    rb.h2("10 Questions Your Professor Is Likely to Ask")
    rb.table(
        ["Likely Question", "Clear, Accurate Answer You Can Give"],
        [
            ["1. Why don't users SSH into the PYNQ-Z2?", "Direct board SSH required a microSD card, PYNQ Linux, an extra Ethernet adapter, and managing Linux SSH keys/host-keys on every board. Direct USB-JTAG via `openFPGALoader` is simpler, cheaper, safer, and works for bare-metal FPGA boards too."],
            ["2. Where is the `.bit` file synthesized?", "Always on the user's own Host PC (Vivado or openXC7/Yosys/nextpnr). The gateway PC only validates and programs already-built `.bit` files — it never runs synthesis."],
            ["3. What if two students try to program the same board simultaneously?", "Three layers stop it: (1) SQLite partial unique index prevents two active reservations, (2) per-board FIFO queue in `gateway.db` serializes jobs, and (3) `threading.Lock` + cross-process `fcntl.flock` lock the physical USB programmer."],
            ["4. What if the board is turned off or unplugged?", "The website never trusts a static board profile. A board shows AVAILABLE only if its gateway heartbeat is fresh AND both USB + expected JTAG FPGA ID are detected. Otherwise it shows OFFLINE and blocks reservations and jobs."],
            ["5. Can a student attack the server via upload, SQL, or shell injection?", "SQL uses parameterized queries everywhere. Shell uses fixed argv lists with `shell=False` and validated regex selectors. Uploads check extension, `64 MiB` cap, Xilinx header/sync word, SHA-256, `X-Filename` slashes, symlink rejection, and `30/min` rate limits."],
            ["6. Why don't users have to re-upload their `.bit` file every time?", "Uploaded files are saved permanently in `data/server/project_artifacts/` under unique `artifact_id`s (linked in `project_artifacts`). Only temporary copies inside `data/server/bitstreams/` expire after 7 days / 2 GiB."],
            ["7. What if `openFPGALoader` freezes or hangs?", "It runs with a `120 s` timeout inside its own process group (`start_new_session=True`). On timeout, the gateway kills the entire process group, logs the error, releases locks, and marks the job `failed`."],
            ["8. Does the gateway need root/sudo or open firewall ports?", "No to both. `udev` grants non-root USB access to group `plugdev`, and the gateway dials outbound only over `wss://`/`https://` — zero inbound ports."],
            ["9. What if we plug in two identical PYNQ-Z2 boards?", "Both share factory FTDI serial `1234-tul`. Our `inventory.py` reads an optional `boards.json` mapping board IDs to physical sysfs USB paths (`usb_path`). If unpinned and ambiguous, it fails closed rather than flashing the wrong student's board."],
            ["10. What is verified vs still pending?", "Verified: `127/127` automated tests PASS, full end-to-end programming on PYNQ-Z2 (LED0 ~1 Hz), separated portals, permanent bitstream library, and code-level security audit. Pending: institutional CA TLS cert, installing `deploy/systemd/*.service`, multi-board physical test, `host/client.py` Step C parity, and automated SQLite backups."],
        ],
        col_ratios=[0.33, 0.67],
        font_size=7.0,
    )

    rb.h2("Plain-English Glossary of Technical Terms")
    rb.table(
        ["Term", "Simple Meaning"],
        [
            ["FPGA", "Field-Programmable Gate Array — a chip whose internal digital logic circuits can be rewired electronically using software files."],
            ["Bitstream (`.bit`)", "The final compiled binary blueprint that configures all switches and logic blocks inside an FPGA chip."],
            ["JTAG / USB-JTAG", "Standard hardware programming/debug port on FPGA boards. FTDI chip converts USB from the PC into JTAG signals."],
            ["SRAM vs Flash", "Volatile SRAM loading (`openFPGALoader -b pynq_z2`) is fast (~5.6 s) and clears when power turns off. Flash survives power-off (not enabled here)."],
            ["FTDI FT2232H", "The USB bridge chip on the PYNQ-Z2 (`0403:6010`) exposing Channel A for JTAG and Channel B for UART serial."],
            ["FIFO Queue", "First-In, First-Out — a fair waiting line where the earliest submitted job always runs first."],
            ["`fcntl.flock`", "An operating-system file lock ensuring even two separate Python processes cannot flash the same board at once."],
            ["HTTPS / TLS / CA", "Encrypted web traffic. Dev testing uses a self-signed cert; production uses a Certificate Authority (CA) trusted by browsers automatically."],
            ["WebSocket (`wss://`)", "A persistent two-way encrypted connection letting the server push jobs instantly to a gateway that dialed in."],
            ["`scrypt`", "A slow, memory-hard password-hashing algorithm designed to make brute-force guessing very expensive."],
            ["SHA-256", "A cryptographic fingerprint of a file or token. Changing even 1 bit produces a completely different 64-char hex string."],
            ["RBAC / IDOR", "Role-Based Access Control (user vs admin permissions). IDOR is a bug where changing an ID lets one user peek at another user's resource — prevented on the backend."],
            ["SQLite WAL", "Write-Ahead Logging mode allowing smoother concurrent reads and writes on a single-file SQLite database."],
            ["`0600` / `0700`", "Linux file/folder permissions meaning ONLY the owning user can read/write (no access for other users on the machine)."],
            ["`udev` / `plugdev`", "Linux device rule mechanism granting non-root members of group `plugdev` access to the USB-JTAG cable."],
            ["CSP / XSS", "Content Security Policy restricts where scripts can load/run, helping stop Cross-Site Scripting (XSS) attacks."],
            ["Symlink Attack", "Placing a shortcut inside a folder pointing to a secret file elsewhere — blocked by rejecting symlinks and checking resolved paths."],
            ["`SIGHUP` / `SIGTERM`", "Linux signals: `SIGHUP` triggers live TLS cert reload without downtime; `SIGTERM` asks the server/gateway to shut down cleanly."],
            ["`systemd`", "Ubuntu's background service manager that will auto-start and restart FPGA Nexus safely once deployed."],
        ],
        col_ratios=[0.24, 0.76],
        font_size=6.9,
    )
    rb.callout(
        "NOTE",
        "Suggested 2-Minute Presentation Order for Sir",
        "1. Open with the lab-assistant analogy on Page 3 and explain why we dropped PYNQ Linux / SD-card / SSH.  "
        "2. Walk top-to-bottom through Figure 1 (Host PC -> Web -> Central Server -> Outbound Gateway -> FT2232H USB-JTAG -> PYNQ-Z2).  "
        "3. Show Figure 2 to highlight why permanent project bitstreams are separate from temporary job staging.  "
        "4. Walk Figure 3 quickly, then close with real evidence: 127/127 automated tests PASS, physical LED0 ~1 Hz blink verified, "
        "and clearly list what remains pending (institutional CA TLS certificate, systemd install, and multi-board hardware validation).",
    )

    pages = rb.render(str(out_path))
    print(f"Generated {out_path} ({pages} pages, {out_path.stat().st_size // 1024} KB)")
    return out_path


if __name__ == "__main__":
    build_report()
