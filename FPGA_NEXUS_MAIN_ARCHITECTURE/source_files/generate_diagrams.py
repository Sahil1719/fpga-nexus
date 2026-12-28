"""Generate all 11 FPGA Nexus New Architecture diagrams (Cairo vector funcs + PNG + Mermaid .mmd).

Reusable directly inside PDFs via ReportBuilder.diagram(height, DRAWERS[key], caption)
and exported standalone to FPGA_NEXUS_MAIN_ARCHITECTURE/diagrams/.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Dict, Tuple

import cairo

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
    draw_arrow,
    draw_box,
)

ARCH_ROOT = REPO_ROOT / "FPGA_NEXUS_MAIN_ARCHITECTURE"
DIAG_DIR = ARCH_ROOT / "diagrams"

GREEN_BG = (0.890, 0.969, 0.922)
GREEN = (0.086, 0.498, 0.259)
AMBER_BG = (0.996, 0.957, 0.875)
AMBER = (0.725, 0.435, 0.024)
RED_BG = (0.992, 0.918, 0.929)
RED = (0.643, 0.133, 0.192)
GRAY_BG = (0.937, 0.945, 0.961)


def _draw_label(ctx, x, y, text, color=SLATE, size=6.2, bold=False):
    ctx.save()
    ctx.set_source_rgb(*color)
    ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    ctx.move_to(x, y)
    ctx.show_text(text)
    ctx.restore()


def draw_01_overall_system(ctx, x, y, w, h):
    r1, r2 = y + 20, y + 96
    draw_box(ctx, x + 8, r1, 104, 48, "1. Host PC", "Yosys 0.71 / nextpnr\nfpga-as -> .bit file\n(Build ALWAYS here)", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.2, sub_size=5.6)
    draw_box(ctx, x + 136, r1, 114, 48, "2. Web Console", "web/ SPA (ES2022)\nAuth, Reserve, Upload\nJob Status & Logs", fill=BG_LIGHT, stroke=NAVY_MID, title_size=7.1, sub_size=5.6)
    draw_box(ctx, x + 274, r1, 116, 48, "3. Central Server", "TLS 1.2+ :8443\nscrypt, SQLite WAL\nSHA-256 & Queue Hub", fill=BG_LIGHT, stroke=NAVY, title_size=7.1, sub_size=5.6)
    draw_box(ctx, x + 414, r1, 82, 48, "Audit / DB", "central.db\nbitstreams/\nNO synthesis", fill=GRAY_BG, stroke=MUTED, title_size=6.9, sub_size=5.6)
    draw_arrow(ctx, x + 112, r1 + 24, x + 136, r1 + 24, TEAL, ".bit")
    draw_arrow(ctx, x + 250, r1 + 24, x + 274, r1 + 24, NAVY_MID, "HTTPS")
    draw_arrow(ctx, x + 390, r1 + 24, x + 414, r1 + 24, MUTED, dashed=True)

    draw_box(ctx, x + 264, r2, 136, 48, "4. Ubuntu Gateway PC", "HP 280 Pro G4 SFF\nOutbound WSS + HTTPS\nBoard/Job/Locks/Agent", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.0, sub_size=5.6)
    draw_box(ctx, x + 80, r2, 140, 48, "5. PYNQ-Z2 (XC7Z020)", "No SD card / No Linux\nNo PYNQ Ethernet / No SSH\nSRAM via FT2232H JTAG", fill=GREEN_BG, stroke=GREEN, title_size=6.9, sub_size=5.5)
    draw_arrow(ctx, x + 332, r1 + 48, x + 332, r2, TEAL, "WSS/HTTPS")
    draw_arrow(ctx, x + 264, r2 + 24, x + 220, r2 + 24, GREEN, "USB-JTAG")
    _draw_label(ctx, x + 8, r2 + 58, "Result flows back: openFPGALoader rc=0 -> WSS job_result -> Server DB -> Browser UI (status=programmed)", MUTED, 5.7)


def draw_02_old_vs_new(ctx, x, y, w, h):
    _draw_label(ctx, x + 10, y + 14, "DEPRECATED ARCHITECTURE (DISCARDED)", RED, 6.8, bold=True)
    ctx.save()
    ctx.set_source_rgba(0.643, 0.133, 0.192, 0.25)
    ctx.set_dash([4, 3])
    ctx.rectangle(x + 8, y + 20, w - 16, 56)
    ctx.stroke()
    ctx.restore()
    r1 = y + 28
    draw_box(ctx, x + 18, r1, 78, 38, "Browser", "Terminal UI\n/ws/terminal", fill=RED_BG, stroke=RED, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 114, r1, 86, 38, "Server/SSH", "ssh_coordinator\nWS tickets", fill=RED_BG, stroke=RED, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 218, r1, 86, 38, "2nd USB NIC", "RTL8153 5000M\n192.168.100.1", fill=RED_BG, stroke=RED, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 322, r1, 80, 38, "PYNQ Linux", "microSD Card\nOpenSSH :22", fill=RED_BG, stroke=RED, title_size=6.7, sub_size=5.4)
    draw_box(ctx, x + 418, r1, 68, 38, "FPGA PL", "Overlay\nvia Linux", fill=RED_BG, stroke=RED, title_size=6.7, sub_size=5.4)
    for a, b in ((96, 114), (200, 218), (304, 322), (402, 418)):
        draw_arrow(ctx, x + a, r1 + 19, x + b, r1 + 19, RED, dashed=True)

    _draw_label(ctx, x + 10, y + 95, "NEW ARCHITECTURE (ACTIVE DIRECTION — SIMPLER & NO PYNQ LINUX)", GREEN, 6.8, bold=True)
    ctx.save()
    ctx.set_source_rgba(0.086, 0.498, 0.259, 0.45)
    ctx.rectangle(x + 8, y + 101, w - 16, 56)
    ctx.stroke()
    ctx.restore()
    r2 = y + 109
    draw_box(ctx, x + 18, r2, 92, 38, "Host PC", "Build .bit\nlocally", fill=TEAL_LIGHT, stroke=TEAL, title_size=6.9, sub_size=5.4)
    draw_box(ctx, x + 132, r2, 102, 38, "Website / Server", "Auth + Reserve\nUpload + Queue", fill=BG_LIGHT, stroke=NAVY, title_size=6.8, sub_size=5.4)
    draw_box(ctx, x + 256, r2, 104, 38, "Ubuntu Gateway", "Validate + Lock\nopenFPGALoader", fill=TEAL_LIGHT, stroke=TEAL, title_size=6.8, sub_size=5.4)
    draw_box(ctx, x + 384, r2, 102, 38, "PYNQ-Z2 FPGA", "USB-JTAG ONLY\nNo SD / No ETH", fill=GREEN_BG, stroke=GREEN, title_size=6.8, sub_size=5.4)
    draw_arrow(ctx, x + 110, r2 + 19, x + 132, r2 + 19, TEAL)
    draw_arrow(ctx, x + 234, r2 + 19, x + 256, r2 + 19, NAVY_MID, "WSS")
    draw_arrow(ctx, x + 360, r2 + 19, x + 384, r2 + 19, GREEN, "JTAG")


def draw_03_data_flow(ctx, x, y, w, h):
    r1, r2 = y + 18, y + 92
    draw_box(ctx, x + 10, r1, 88, 42, "1. Verilog", "Host PC build\n-> .bit (4 MB)", fill=TEAL_LIGHT, stroke=TEAL, title_size=6.8, sub_size=5.5)
    draw_box(ctx, x + 120, r1, 100, 42, "2. SHA-256", "Web Crypto\nhash in browser", fill=BG_LIGHT, stroke=NAVY_MID, title_size=6.8, sub_size=5.5)
    draw_box(ctx, x + 242, r1, 112, 42, "3. Server Check", "Reserve + .bit hdr\npart + SHA match", fill=BG_LIGHT, stroke=NAVY, title_size=6.8, sub_size=5.5)
    draw_box(ctx, x + 376, r1, 114, 42, "4. Queue & Store", "central.db + disk\njob_assign (WSS)", fill=GRAY_BG, stroke=MUTED, title_size=6.8, sub_size=5.5)
    draw_arrow(ctx, x + 98, r1 + 21, x + 120, r1 + 21, TEAL)
    draw_arrow(ctx, x + 220, r1 + 21, x + 242, r1 + 21, NAVY_MID, "POST")
    draw_arrow(ctx, x + 354, r1 + 21, x + 376, r1 + 21, NAVY)

    draw_box(ctx, x + 376, r2, 114, 42, "5. HTTPS Fetch", "Gateway downloads\n& re-hashes .bit", fill=TEAL_LIGHT, stroke=TEAL, title_size=6.8, sub_size=5.5)
    draw_box(ctx, x + 242, r2, 112, 42, "6. Lock + Detect", "flock + lsusb +\nopenFPGALoader -d", fill=BG_LIGHT, stroke=NAVY_MID, title_size=6.8, sub_size=5.5)
    draw_box(ctx, x + 120, r2, 100, 42, "7. SRAM Load", "USB-JTAG Ch. A\n~5.6–5.9 s", fill=GREEN_BG, stroke=GREEN, title_size=6.8, sub_size=5.5)
    draw_box(ctx, x + 10, r2, 88, 42, "8. Report", "rc=0, status,\nlogs -> Website", fill=AMBER_BG, stroke=AMBER, title_size=6.8, sub_size=5.5)
    draw_arrow(ctx, x + 433, r1 + 42, x + 433, r2, TEAL, "WSS")
    draw_arrow(ctx, x + 376, r2 + 21, x + 354, r2 + 21, NAVY_MID)
    draw_arrow(ctx, x + 242, r2 + 21, x + 220, r2 + 21, GREEN)
    draw_arrow(ctx, x + 120, r2 + 21, x + 98, r2 + 21, AMBER)


def draw_04_hw_jtag_vs_uart(ctx, x, y, w, h):
    draw_box(ctx, x + 10, y + 34, 112, 78, "Ubuntu Gateway PC", "HP 280 Pro G4 SFF\ni7-8700 · 15 GiB RAM\nopenFPGALoader 0.12.0\n/usr/bin/python3 3.12\nenp1s0: IIT LAN", fill=TEAL_LIGHT, stroke=TEAL, title_size=6.9, sub_size=5.3)
    draw_box(ctx, x + 166, y + 40, 128, 66, "FTDI FT2232H Bridge", "USB VID:PID 0403:6010\nMicro-USB port J14\n(silkscreen: PROG/UART)\nudev: 99-openfpgaloader", fill=AMBER_BG, stroke=AMBER, title_size=6.8, sub_size=5.3)
    draw_arrow(ctx, x + 122, y + 73, x + 166, y + 73, TEAL, "USB")

    draw_box(ctx, x + 344, y + 16, 148, 52, "Channel A: USB-JTAG", "TCK / TDI / TDO / TMS\nTAP 0: ARM A9 (0x4ba00477)\nTAP 1: XC7Z020 (0x3727093)\nACTUAL BITSTREAM PATH", fill=GREEN_BG, stroke=GREEN, title_size=6.9, sub_size=5.2)
    draw_box(ctx, x + 344, y + 84, 148, 52, "Channel B: USB-UART", "TX / RX (/dev/ttyUSBx)\nZynq PS UART0 console\nSerial data ONLY — NOT\nFPGA bitstream loading!", fill=GRAY_BG, stroke=MUTED, title_size=6.9, sub_size=5.2)
    draw_arrow(ctx, x + 294, y + 58, x + 344, y + 42, GREEN, "Ch. A")
    draw_arrow(ctx, x + 294, y + 88, x + 344, y + 110, MUTED, dashed=True, label="Ch. B")
    _draw_label(ctx, x + 10, y + 148, "Power: USB micro-B (JP5=USB) or external 12V supply (JP5=REG). Boot mode jumper JP4=JTAG (no SD required).", MUTED, 5.7)


def draw_05_gateway_sw_arch(ctx, x, y, w, h):
    draw_box(ctx, x + 12, y + 16, 134, 42, "gateway/agent.py", "CLI: scan, boards, validate,\nprogram, jobs, board-status,\nrun-agent", fill=BG_LIGHT, stroke=NAVY, title_size=7.0, sub_size=5.5)
    draw_box(ctx, x + 180, y + 16, 150, 42, "GatewayRemoteClient", "Outbound wss:// + HTTPS fetch\nSingle-thread SSL outbox\nExponential reconnect", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.0, sub_size=5.5)
    draw_box(ctx, x + 362, y + 16, 130, 42, "GatewayConfig", "paths, allowlisted dirs,\nmax bytes, timeout=120s", fill=GRAY_BG, stroke=MUTED, title_size=7.0, sub_size=5.5)

    draw_box(ctx, x + 12, y + 82, 112, 46, "BoardManager", "6-axis state DB\nhardware/ops/avail/\nreserve/prog/error", fill=BG_LIGHT, stroke=NAVY_MID, title_size=6.9, sub_size=5.3)
    draw_box(ctx, x + 142, y + 82, 116, 46, "GatewayJobManager", "SQLite WAL FIFO queue\nlogs & crash recovery", fill=BG_LIGHT, stroke=NAVY_MID, title_size=6.9, sub_size=5.3)
    draw_box(ctx, x + 276, y + 82, 112, 46, "FPGAProgrammer", "allowlist + .bit check\nlock + shell=False", fill=GREEN_BG, stroke=GREEN, title_size=6.9, sub_size=5.3)
    draw_box(ctx, x + 404, y + 82, 90, 46, "detector.py", "lsusb 0403:6010\nopenFPGALoader -d", fill=AMBER_BG, stroke=AMBER, title_size=6.9, sub_size=5.3)
    draw_arrow(ctx, x + 255, y + 58, x + 200, y + 82, TEAL)
    draw_arrow(ctx, x + 195, y + 58, x + 70, y + 82, NAVY_MID)
    draw_arrow(ctx, x + 258, y + 105, x + 276, y + 105, GREEN)
    draw_arrow(ctx, x + 388, y + 105, x + 404, y + 105, AMBER)
    _draw_label(ctx, x + 12, y + 144, "Deprecated & unused in new architecture: gateway/services/ssh_coordinator.py (preserved for historical record).", RED, 5.7)


def draw_06_web_backend_comm(ctx, x, y, w, h):
    draw_box(ctx, x + 12, y + 26, 116, 92, "Browser SPA (web/)", "index.html\nstyles.css\napi.js (Bearer)\napp.js (2s poll)\nNo Node/npm build\n\n[terminal.js DEPRECATED]", fill=TEAL_LIGHT, stroke=TEAL, title_size=7.0, sub_size=5.4)
    draw_box(ctx, x + 186, y + 20, 144, 104, "NexusServer :8443", "POST /api/v1/auth/*\nGET /api/v1/boards\nPOST .../reserve | release\nCRUD /api/v1/projects\nPOST /api/v1/jobs (raw .bit)\nGET /api/v1/jobs[/{id}]\nGET /api/v1/audit (admin)\n[/ws/terminal DEPRECATED]", fill=BG_LIGHT, stroke=NAVY, title_size=7.0, sub_size=5.3)
    draw_box(ctx, x + 388, y + 26, 104, 92, "Gateway Agent", "wss:// /ws/gateway\n- register\n- heartbeat\n- board_status\n- job_assign\n- job_update/result\nHTTPS GET .bit", fill=GREEN_BG, stroke=GREEN, title_size=6.9, sub_size=5.3)
    draw_arrow(ctx, x + 128, y + 54, x + 186, y + 54, TEAL, "HTTPS")
    draw_arrow(ctx, x + 186, y + 86, x + 128, y + 86, NAVY_MID, "JSON")
    draw_arrow(ctx, x + 388, y + 54, x + 330, y + 54, GREEN, "WSS")
    draw_arrow(ctx, x + 330, y + 86, x + 388, y + 86, NAVY_MID, "HTTPS .bit")


def draw_07_programming_seq(ctx, x, y, w, h):
    cols = [(x + 48, "User/Web"), (x + 165, "Server"), (x + 292, "Gateway"), (x + 426, "PYNQ-Z2")]
    for cx, label in cols:
        draw_box(ctx, cx - 40, y + 8, 80, 22, label, "", fill=NAVY, stroke=NAVY, title_size=6.6, title_color=WHITE)
        ctx.save()
        ctx.set_source_rgb(*BORDER)
        ctx.set_dash([3, 2])
        ctx.move_to(cx, y + 30)
        ctx.line_to(cx, y + h - 10)
        ctx.stroke()
        ctx.restore()
    msgs = [
        (0, 1, 46, "1. POST /boards/pynq_z2/reserve", TEAL),
        (0, 1, 64, "2. POST /jobs (raw .bit + SHA-256 + X-Project-Id)", NAVY_MID),
        (1, 2, 84, "3. WSS job_assign (job_id, sha256, download_path)", TEAL),
        (2, 1, 102, "4. HTTPS GET /gateway/jobs/{id}/bitstream", NAVY_MID),
        (2, 3, 120, "5. openFPGALoader --detect & -b pynq_z2 .bit", GREEN),
        (2, 1, 138, "6. WSS job_result (programmed, rc=0)", GREEN),
        (1, 0, 156, "7. Poll /jobs/{id} -> programmed / requires_user_conf", AMBER),
    ]
    for src, dst, dy, label, col in msgs:
        sx, dx = cols[src][0], cols[dst][0]
        draw_arrow(ctx, sx, y + dy, dx, y + dy, col)
        lx = min(sx, dx) + 6
        _draw_label(ctx, lx, y + dy - 3, label, SLATE, 5.4)


def draw_08_reservation_sm(ctx, x, y, w, h):
    r1, r2 = y + 26, y + 92
    draw_box(ctx, x + 12, r1, 96, 38, "unavailable", "offline / fault /\nno JTAG detect", fill=GRAY_BG, stroke=MUTED, title_size=7.0, sub_size=5.5)
    draw_box(ctx, x + 148, r1, 98, 38, "available", "ready & unreserved\n(can reserve)", fill=GREEN_BG, stroke=GREEN, title_size=7.0, sub_size=5.5)
    draw_box(ctx, x + 286, r1, 100, 38, "reserved", "1 active owner\nTTL countdown", fill=AMBER_BG, stroke=AMBER, title_size=7.0, sub_size=5.5)
    draw_box(ctx, x + 416, r1, 80, 38, "busy", "programming\nlock held", fill=RED_BG, stroke=RED, title_size=7.0, sub_size=5.5)
    draw_arrow(ctx, x + 108, r1 + 19, x + 148, r1 + 19, GREEN, "probe ok")
    draw_arrow(ctx, x + 246, r1 + 19, x + 286, r1 + 19, AMBER, "reserve")
    draw_arrow(ctx, x + 386, r1 + 19, x + 416, r1 + 19, RED, "job")
    draw_arrow(ctx, x + 286, r1 + 38, x + 246, r1 + 38, GREEN, "rel/exp")
    draw_box(ctx, x + 136, r2, 260, 34, "Uniqueness Invariant", "SQLite partial UNIQUE index: reservations(board_id) WHERE status='active'\n+ gateway threading.Lock + fcntl.flock(LOCK_EX | LOCK_NB)", fill=TEAL_LIGHT, stroke=TEAL, title_size=6.6, sub_size=5.3)


def draw_09_job_lifecycle(ctx, x, y, w, h):
    ry = y + 26
    bw, gap = 74, 10
    sx = x + 8
    nodes = [
        ("queued", "saved + FIFO", GRAY_BG, MUTED),
        ("dispatched", "WSS sent", TEAL_LIGHT, TEAL),
        ("validating", "SHA + .bit", BG_LIGHT, NAVY_MID),
        ("programming", "JTAG SRAM", AMBER_BG, AMBER),
        ("programmed", "rc=0 (untest)", GREEN_BG, GREEN),
        ("failed", "err logged", RED_BG, RED),
    ]
    for i, (t, s, fl, st) in enumerate(nodes):
        bx = sx + i * (bw + gap)
        draw_box(ctx, bx, ry, bw, 40, t, s, fill=fl, stroke=st, title_size=6.6, sub_size=5.2)
        if i < 4:
            draw_arrow(ctx, bx + bw, ry + 20, bx + bw + gap, ry + 20, NAVY_MID)
    draw_arrow(ctx, sx + 3 * (bw + gap) + bw, ry + 20, sx + 4 * (bw + gap), ry + 20, GREEN)
    draw_box(ctx, sx + 120, y + 90, 260, 34, "cancelled (from queued only)  |  hardware_test_status (separate)", "programmed != hardware_test_passed! Emits requires_user_confirmation.", fill=BG_LIGHT, stroke=NAVY, title_size=6.3, sub_size=5.3)


def draw_10_failure_flowchart(ctx, x, y, w, h):
    r1, r2 = y + 14, y + 86
    draw_box(ctx, x + 8, r1, 102, 42, "Upload / Auth Check", "401/403/429/400\nReject before disk", fill=BG_LIGHT, stroke=NAVY, title_size=6.6, sub_size=5.3)
    draw_box(ctx, x + 132, r1, 106, 42, ".bit & SHA Verify", "Bad magic/part/size\nUnlink temp file", fill=AMBER_BG, stroke=AMBER, title_size=6.6, sub_size=5.3)
    draw_box(ctx, x + 260, r1, 106, 42, "Lock & USB/JTAG", "Busy? Wait/409\nNo JTAG? Fault", fill=AMBER_BG, stroke=AMBER, title_size=6.6, sub_size=5.3)
    draw_box(ctx, x + 388, r1, 104, 42, "openFPGALoader", "rc!=0 or timeout\nCapture stderr", fill=GREEN_BG, stroke=GREEN, title_size=6.6, sub_size=5.3)
    draw_arrow(ctx, x + 110, r1 + 21, x + 132, r1 + 21, NAVY_MID)
    draw_arrow(ctx, x + 238, r1 + 21, x + 260, r1 + 21, AMBER)
    draw_arrow(ctx, x + 366, r1 + 21, x + 388, r1 + 21, GREEN)

    draw_box(ctx, x + 84, r2, 160, 42, "Fail Safe & Release Lock", "Always release flock & thread lock\nMark job failed, keep error_code", fill=RED_BG, stroke=RED, title_size=6.6, sub_size=5.3)
    draw_box(ctx, x + 276, r2, 178, 42, "Report & Audit Log", "WSS job_result -> central.db\nprogramming.log JSONL + UI toast", fill=TEAL_LIGHT, stroke=TEAL, title_size=6.6, sub_size=5.3)
    draw_arrow(ctx, x + 185, r1 + 42, x + 164, r2, RED, dashed=True, label="err")
    draw_arrow(ctx, x + 313, r1 + 42, x + 190, r2, RED, dashed=True)
    draw_arrow(ctx, x + 440, r1 + 42, x + 220, r2, RED, dashed=True)
    draw_arrow(ctx, x + 244, r2 + 21, x + 276, r2 + 21, NAVY_MID)


def draw_11_milestone_dag(ctx, x, y, w, h):
    r1, r2 = y + 16, y + 84
    draw_box(ctx, x + 8, r1, 102, 40, "M1: HW Connect", "USB-JTAG FT2232\n[PREV VERIFIED]", fill=GREEN_BG, stroke=GREEN, title_size=6.6, sub_size=5.2)
    draw_box(ctx, x + 132, r1, 104, 40, "M2: Gateway PC", "Ubuntu/udev/Python\n[PARTIAL/READY]", fill=GREEN_BG, stroke=GREEN, title_size=6.6, sub_size=5.2)
    draw_box(ctx, x + 258, r1, 108, 40, "M3: Prog Infra", "openFPGALoader\n[PREV VERIFIED]", fill=GREEN_BG, stroke=GREEN, title_size=6.6, sub_size=5.2)
    draw_box(ctx, x + 388, r1, 104, 40, "M4: GW Agent", "WSS + Job Queue\n[REUSABLE/MOD]", fill=TEAL_LIGHT, stroke=TEAL, title_size=6.6, sub_size=5.2)
    draw_arrow(ctx, x + 110, r1 + 20, x + 132, r1 + 20, GREEN)
    draw_arrow(ctx, x + 236, r1 + 20, x + 258, r1 + 20, GREEN)
    draw_arrow(ctx, x + 366, r1 + 20, x + 388, r1 + 20, TEAL)

    draw_box(ctx, x + 388, r2, 104, 40, "M5: Web/Backend", "REST + SPA (no SSH)\n[REQUIRES MOD]", fill=AMBER_BG, stroke=AMBER, title_size=6.6, sub_size=5.2)
    draw_box(ctx, x + 258, r2, 108, 40, "M6: Reserve/Lock", "Multi-user FIFO\n[REUSABLE]", fill=GREEN_BG, stroke=GREEN, title_size=6.6, sub_size=5.2)
    draw_box(ctx, x + 132, r2, 104, 40, "M7: Security", "TLS/CA/RateLimit\n[PARTIAL]", fill=AMBER_BG, stroke=AMBER, title_size=6.6, sub_size=5.2)
    draw_box(ctx, x + 8, r2, 102, 40, "M8: E2E Testing", "Multi-PC + HW\n[NOT STARTED]", fill=GRAY_BG, stroke=MUTED, title_size=6.6, sub_size=5.2)
    draw_arrow(ctx, x + 440, r1 + 40, x + 440, r2, TEAL)
    draw_arrow(ctx, x + 388, r2 + 20, x + 366, r2 + 20, AMBER)
    draw_arrow(ctx, x + 258, r2 + 20, x + 236, r2 + 20, GREEN)
    draw_arrow(ctx, x + 132, r2 + 20, x + 110, r2 + 20, MUTED)


DRAWERS: Dict[str, Tuple[Callable, float]] = {
    "01_overall_system_architecture": (draw_01_overall_system, 162),
    "02_old_vs_new_architecture": (draw_02_old_vs_new, 166),
    "03_end_to_end_data_flow": (draw_03_data_flow, 148),
    "04_hardware_connectivity_jtag_vs_uart": (draw_04_hw_jtag_vs_uart, 156),
    "05_gateway_software_architecture": (draw_05_gateway_sw_arch, 156),
    "06_website_backend_communication": (draw_06_web_backend_comm, 140),
    "07_fpga_programming_sequence": (draw_07_programming_seq, 170),
    "08_board_reservation_state_machine": (draw_08_reservation_sm, 138),
    "09_programming_job_lifecycle": (draw_09_job_lifecycle, 138),
    "10_failure_handling_flowchart": (draw_10_failure_flowchart, 142),
    "11_milestone_dependency_dag": (draw_11_milestone_dag, 138),
}

MERMAID_SOURCES: Dict[str, str] = {
    "01_overall_system_architecture": """flowchart LR
    H["Host PC (Yosys 0.71 / nextpnr / fpga-as)"] -->|.bit file| W["FPGA Nexus Website (web/ SPA)"]
    W -->|HTTPS REST /api/v1/*| S["Central Server (:8443 TLS 1.2+)"]
    S --> DB[("SQLite WAL + bitstreams/")]
    G["Ubuntu Gateway PC (HP 280 Pro G4)"] -->|Outbound WSS + HTTPS| S
    G -->|USB-JTAG 0403:6010 openFPGALoader| F["PYNQ-Z2 XC7Z020 (No SD / No Linux / No ETH)"]
""",
    "02_old_vs_new_architecture": """flowchart TB
    subgraph OLD["DEPRECATED (Discarded)"]
      B1[Browser Terminal] --> S1[SSH Coordinator] --> N1[2nd USB NIC] --> P1[PYNQ Linux SD/SSH] --> F1[FPGA PL]
    end
    subgraph NEW["NEW ARCHITECTURE (Active)"]
      H2[Host PC Build] --> W2[Website / Server] -->|WSS/HTTPS| G2[Ubuntu Gateway] -->|USB-JTAG| F2[PYNQ-Z2 FPGA]
    end
""",
    "03_end_to_end_data_flow": """flowchart LR
    A[1. Build .bit on Host] --> B[2. Web Crypto SHA-256] --> C[3. Server Header + Reserve Check]
    C --> D[4. Queue + WSS job_assign] --> E[5. Gateway HTTPS Fetch + Re-hash]
    E --> F[6. Lock + JTAG Detect] --> G[7. SRAM Load ~5.6-5.9s] --> H[8. Report Result to UI]
""",
    "04_hardware_connectivity_jtag_vs_uart": """flowchart LR
    GW["Ubuntu Gateway PC (openFPGALoader 0.12.0)"] -->|Micro-USB J14 PROG/UART| FT["FTDI FT2232H (0403:6010)"]
    FT -->|Channel A: TCK/TDI/TDO/TMS| JTAG["Zynq JTAG Chain: ARM 0x4ba00477 + XC7Z020 0x3727093"]
    FT -.->|Channel B: TX/RX /dev/ttyUSBx| UART["PS UART0 Serial Only (NOT Programming)"]
""",
    "05_gateway_software_architecture": """flowchart TB
    CLI["gateway/agent.py"] --> BM["BoardManager (6-axis DB)"]
    RC["GatewayRemoteClient (WSS/HTTPS)"] --> BM
    RC --> JM["GatewayJobManager (SQLite FIFO)"]
    JM --> PG["FPGAProgrammer (locks + .bit + shell=False)"]
    PG --> DT["detector.py (lsusb + openFPGALoader --detect)"]
""",
    "06_website_backend_communication": """flowchart LR
    UI["Browser SPA (web/)"] <-->|HTTPS REST /api/v1/*| SRV["NexusServer :8443"]
    GW["Gateway Agent"] <-->|Outbound WSS /ws/gateway + HTTPS .bit| SRV
""",
    "07_fpga_programming_sequence": """sequenceDiagram
    participant U as User / Web
    participant S as Central Server
    participant G as Gateway Agent
    participant F as PYNQ-Z2 (JTAG)
    U->>S: POST /api/v1/boards/pynq_z2/reserve
    U->>S: POST /api/v1/jobs (.bit + SHA-256)
    S->>G: WSS job_assign
    G->>S: HTTPS GET bitstream
    G->>F: openFPGALoader -b pynq_z2 .bit
    G->>S: WSS job_result (programmed, rc=0)
    S-->>U: GET /api/v1/jobs/{id}
""",
    "08_board_reservation_state_machine": """stateDiagram-v2
    [*] --> unavailable
    unavailable --> available : hardware probe ok
    available --> reserved : user reserves (TTL)
    reserved --> available : release / expiry
    reserved --> busy : job starts (lock)
    busy --> reserved : job ends (lock freed)
    busy --> unavailable : hardware fault
""",
    "09_programming_job_lifecycle": """stateDiagram-v2
    [*] --> queued
    queued --> cancelled : user cancel
    queued --> dispatched : WSS job_assign
    dispatched --> validating : GW downloads + hashes
    validating --> programming : JTAG + lock acquired
    programming --> programmed : rc=0 (requires_user_confirmation)
    validating --> failed : invalid .bit / hash
    programming --> failed : USB / JTAG / timeout
""",
    "10_failure_handling_flowchart": """flowchart TD
    A[Request] --> B{Auth / Reserve?}
    B -->|No| X[HTTP 401/403/429]
    B -->|Yes| C{.bit + SHA-256 OK?}
    C -->|No| Y[Delete temp + HTTP 400]
    C -->|Yes| D{Lock + JTAG OK?}
    D -->|No| Z[Mark failed + release lock]
    D -->|Yes| E[Run openFPGALoader]
    E -->|rc!=0 / timeout| Z
    E -->|rc=0| OK[programmed + JSONL + WSS result]
""",
    "11_milestone_dependency_dag": """flowchart LR
    M1[M1: HW Connectivity] --> M2[M2: Gateway PC] --> M3[M3: Prog Infra] --> M4[M4: GW Agent]
    M4 --> M5[M5: Web/Backend] --> M6[M6: Reserve/Lock] --> M7[M7: Security] --> M8[M8: E2E Testing]
""",
}


def export_all() -> None:
    DIAG_DIR.mkdir(parents=True, exist_ok=True)
    w, h_pad = 503.0, 24.0
    scale = 2.5
    for name, (fn, dh) in DRAWERS.items():
        # Save Mermaid source
        (DIAG_DIR / f"{name}.mmd").write_text(MERMAID_SOURCES[name].strip() + "\n", encoding="utf-8")
        # Render crisp PNG
        iw, ih = int((w + 24) * scale), int((dh + 16) * scale)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, iw, ih)
        ctx = cairo.Context(surf)
        ctx.scale(scale, scale)
        ctx.set_source_rgb(*WHITE)
        ctx.paint()
        ctx.set_source_rgb(*BORDER)
        ctx.set_line_width(0.8)
        ctx.rectangle(4, 4, w + 16, dh + 8)
        ctx.stroke()
        fn(ctx, 12, 8, w, dh)
        surf.write_to_png(str(DIAG_DIR / f"{name}.png"))
        print(f"diagram OK: {name}.png + .mmd")


if __name__ == "__main__":
    export_all()
