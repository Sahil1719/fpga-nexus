"""Generate Milestone 15 USB-Ethernet Preparation PDF report.

Uses the repository's zero-install PyCairo + PangoCairo + Pygments report engine.
Documents ONLY verified real hardware outputs from 2026-12-21.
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


def _draw_dual_nic_diag(ctx, x, y, w, h) -> None:
    r1 = y + 20
    r2 = y + 92
    draw_box(
        ctx, x + 12, r1, 134, 48,
        "IIT Campus LAN",
        "10.240.158.0/23\nGW: 10.240.158.2 (default)",
        fill=BG_LIGHT, stroke=NAVY, title_size=7.3, sub_size=5.8,
    )
    draw_box(
        ctx, x + 186, r1, 138, 48,
        "HP 280 Pro G4 Gateway",
        "enp1s0: 10.240.158.21/23\nip_forward = 0 (isolated)",
        fill=TEAL_LIGHT, stroke=TEAL, title_size=7.0, sub_size=5.8,
    )
    draw_box(
        ctx, x + 362, r1, 132, 48,
        "USB Adapter (USB 3.0 OK)",
        "RTL8153 (0bda:8153)\nenx00e04c0f51a8 · r8152 · 5000M",
        fill=(0.89, 0.97, 0.92), stroke=(0.09, 0.50, 0.26), title_size=6.8, sub_size=5.6,
    )
    draw_arrow(ctx, x + 146, r1 + 24, x + 186, r1 + 24, NAVY, "untouched")
    draw_arrow(ctx, x + 324, r1 + 24, x + 362, r1 + 24, (0.09, 0.50, 0.26), "USB 3.20")

    draw_box(
        ctx, x + 186, r2, 138, 44,
        "Gateway NM Active",
        "fpga-nexus-boards (connected)\n192.168.100.1/24 · metric 101",
        fill=(0.89, 0.97, 0.92), stroke=(0.09, 0.50, 0.26), title_size=6.8, sub_size=5.6,
    )
    draw_box(
        ctx, x + 362, r2, 132, 44,
        "PYNQ-Z2 PHY Only",
        "1000Mb/s Full (L1/L2 UP)\nNo microSD · No OS/IP/SSH",
        fill=(0.996, 0.957, 0.875), stroke=(0.725, 0.435, 0.024), title_size=6.9, sub_size=5.6,
    )
    draw_arrow(ctx, x + 428, r1 + 48, x + 428, r2, (0.09, 0.50, 0.26), label="1000Mb/s")
    draw_arrow(ctx, x + 324, r2 + 22, x + 362, r2 + 22, (0.725, 0.435, 0.024), dashed=True, label="no OS")


def build_report() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "FPGA_Nexus_Milestone_15_USB_Ethernet_Preparation.pdf"
    rb = ReportBuilder(
        DocMeta(
            project="FPGA Nexus",
            report_title="USB-Ethernet Adapter Preparation",
            subtitle="Milestone 15 (Part 1): Dedicated Board NIC Detection, Driver Verification & Safe Network Plan",
            milestone_label="Milestone 15 Prep Report",
            document_id="FNX-M15A-REV4",
            version="1.3",
            date_str="2026-12-21",
            status_label="PARTIAL (L1/L2 LINK UP; NO microSD)",
            target_board="PYNQ-Z2 (xc7z020clg400-1) — JTAG Mode, No microSD",
            extra_meta=[
                ("Gateway PC / OS", "HP 280 Pro G4 SFF · Ubuntu 24.04.5 LTS · Kernel 7.0.0-44-generic"),
                ("Existing IIT NIC", "enp1s0 (10.240.158.21/23, default route untouched)"),
                ("New USB NIC", "enx00e04c0f51a8 · Realtek RTL8153 (0bda:8153) · r8152"),
                ("USB / Ethernet Link", "USB 3.20 5000M · 1000Mb/s Full (LOWER_UP)"),
                ("Gateway Live IP", "192.168.100.1/24 (auto-activated fpga-nexus-boards)"),
                ("IP Forwarding", "net.ipv4.ip_forward = 0 (disabled)"),
            ],
            cover_summary=(
                "Documents Milestone 15 Part 1 on the HP 280 Pro G4 SFF gateway PC through physical Ethernet "
                "bring-up: Realtek RTL8153 verified at **5000M USB 3.20 SuperSpeed**, dedicated NetworkManager "
                "profile `fpga-nexus-boards` **auto-activated** with **`192.168.100.1/24`**, and physical "
                "**`1000Mb/s Full`** Ethernet carrier confirmed to the powered PYNQ-Z2 PHY (`LOWER_UP`). "
                "Route isolation keeps internet traffic on `enp1s0` and `192.168.100.0/24` on `enx00e04c0f51a8` "
                "with `ip_forward=0`. Because no microSD card is inserted, **no OS, IP (`192.168.100.10`), or "
                "SSH exists on the PYNQ-Z2 yet**."
            ),
            cover_highlights=[
                ("USB 3.0 Speed", "5000M OK", "PASS"),
                ("ETH PHY Link", "1000Mb/s Full", "PASS"),
                ("Gateway IP", "192.168.100.1", "PASS"),
                ("PYNQ OS / SSH", "No microSD", "PENDING HW"),
            ],
        )
    )

    rb.h1("Why a Second Ethernet Interface Is Required", "01")
    rb.p(
        "FPGA Nexus isolates lab FPGA boards from the campus network. The Ubuntu gateway PC needs **two** "
        "separate Ethernet connections: one interface for campus/server communication and a second dedicated "
        "interface solely for direct board-level management (such as SSH to a PYNQ-Z2 running Linux)."
    )
    rb.bullets([
        "**Why enp1s0 (IIT Ethernet) must stay untouched:** It carries the gateway's active campus IP (`10.240.158.21/23`) and static default route (`via 10.240.158.2`). Altering it could cut off internet, campus access, or central server connectivity.",
        "**Security isolation:** Keeping PYNQ-Z2 on its own private `192.168.100.0/24` subnet with `net.ipv4.ip_forward = 0` prevents an experimental board from reaching the IIT LAN or internet directly.",
        "**Code alignment:** `gateway/services/ssh_coordinator.py` already enforces `DEFAULT_ALLOWED_CIDRS = ('192.168.100.0/24',)`.",
    ])
    rb.diagram(152, _draw_dual_nic_diag, "Figure 15.1 — Dual-NIC isolation topology showing verified adapter vs. pending PYNQ-Z2 link.")

    rb.h1("USB Adapter Detection Results", "02")
    rb.p(
        "The adapter was inspected using read-only commands (`lsusb`, `lsusb -t`, `ip`, `nmcli`, and `/sys`). "
        "It was **successfully detected** without installing third-party drivers."
    )
    rb.table(
        ["Property", "Verified Value (2026-12-21)"],
        [
            ["USB ID (`lsusb`)", "`0bda:8153` — Realtek Semiconductor Corp. RTL8153 (`Bus 002 Device 002`, initially `Bus 001 Device 031`)"],
            ["xHCI Controller (`lspci -nn`)", "`00:14.0` Intel 200 Series/Z370 USB 3.0 xHCI Controller `[8086:a2af]`"],
            ["Sysfs Manufacturer / Product", "`Realtek` / `USB 10/100/1000 LAN` (`/sys/bus/usb/devices/2-4`)"],
            ["Serial / `bcdDevice` / Power", "`DF1300E04C0F51A8` / `31fd` / `184mA` (was `140mA` on port `1-14`)"],
            ["Linux Network Interface", "`enx00e04c0f51a8` (MAC `00:e0:4c:0f:51:a8`, `UP,LOWER_UP`, NM `connected`)"],
            ["Kernel Driver / Firmware", "`r8152` (`7.0.0-44-generic`) / `rtl8153b-2 v2 04/27/23`"],
            ["Bus Info / USB Version", "`usb-0000:00:14.0-4` / `version=3.20` (`usb2-port4`, peer `usb1-port8`)"],
            ["Negotiated USB Speed", "**5000M (USB 3.0 SuperSpeed)** — upgraded from `480M` on USB 2.0-only port `1-14` (`peer=none`)"],
            ["Root Hub Capabilities", "`usb1`: USB `2.00` (`480M`, 16p); `usb2`: USB `3.00` (`5000M`, 8p; ports 1–4 hotplug)"],
            ["Existing IIT Interface", "`enp1s0` (`10.240.158.21/23`, NM `Profile 1`, default route `via 10.240.158.2`)"],
        ],
        col_ratios=[0.33, 0.67],
        font_size=6.8,
    )
    rb.callout(
        "NOTE",
        "USB 3.0 SuperSpeed Upgrade Verified via Companion Port Topology",
        "Initially the adapter enumerated at `480M` (`bcdUSB 2.10`) on port `1-14`, which sysfs showed had `peer=none` "
        "(a USB 2.0-only port). Mapping `usb2-port1..4` revealed 4 hotplug SuperSpeed ports paired with `usb1-port3,1,10,8`. "
        "After manually moving the adapter to `usb2-port4` (`2-4`), `lsusb -t` and sysfs confirmed **5000M (USB 3.20)** "
        "with `bMaxPower=184mA` while `enx00e04c0f51a8` stayed identical and `enp1s0` remained untouched."
    )

    rb.h1("Linux Driver & Ethernet Capabilities", "03")
    rb.terminal(
        "=== lsusb -t (after moving to usb2-port4) ===\n"
        "/:  Bus 002.Port 001: Dev 001, Class=root_hub, Driver=xhci_hcd/8p, 5000M\n"
        "    |__ Port 004: Dev 002, If 0, Class=Vendor Specific Class, Driver=r8152, 5000M\n\n"
        "=== ethtool -i enx00e04c0f51a8 ===\n"
        "driver: r8152\n"
        "version: 7.0.0-44-generic\n"
        "firmware-version: rtl8153b-2 v2 04/27/23\n"
        "bus-info: usb-0000:00:14.0-4\n"
        "supports-statistics: yes  supports-test: no\n\n"
        "=== ethtool enx00e04c0f51a8 (cable connected to powered PYNQ-Z2) ===\n"
        "Supported link modes:    10baseT/Half,Full  100baseT/Half,Full  1000baseT/Half,Full\n"
        "Advertised link modes:   10baseT/Half,Full  100baseT/Half,Full  1000baseT/Full\n"
        "Link partner advertised: 10baseT/Half,Full  100baseT/Half,Full  1000baseT/Full (Symmetric pause)\n"
        "Auto-negotiation: on     Port: MII          PHYAD: 32\n"
        "Speed: 1000Mb/s          Duplex: Full       Link detected: yes",
        caption="Actual USB 3.0 topology, driver & live 1000Mb/s Full PHY link output",
        font_size=6.1,
    )

    rb.h1("NetworkManager Auto-Activation & Route Isolation", "04")
    rb.p(
        "When the Ethernet cable connected the RTL8153 adapter to the powered PYNQ-Z2 (JTAG mode, no microSD), "
        "NetworkManager **automatically activated** `fpga-nexus-boards` (`bcd1fd62-00d2-4ac8-8f77-9a7c3cdaafa6`) "
        "and assigned `192.168.100.1/24` to `enx00e04c0f51a8` without any manual `nmcli connection up`. "
        "Ubuntu 24.04 persisted the profile in `/etc/netplan/90-NM-bcd1fd62-00d2-4ac8-8f77-9a7c3cdaafa6.yaml` "
        "while leaving `enp1s0`'s files untouched."
    )
    rb.callout(
        "IMPORTANT",
        "Physical Ethernet Link != IP Connectivity or SSH",
        "`Link detected: yes` (`1000Mb/s Full`, `LOWER_UP`) proves only **Layer 1/2 PHY negotiation** between the "
        "RTL8153 and the PYNQ-Z2 Ethernet transceiver chip (which powers on in hardware). With **no microSD card** "
        "inserted, the PYNQ-Z2 has no Linux OS, no TCP/IP stack, no `192.168.100.10` address, and no SSH server. "
        "Do **not** claim PYNQ IP communication or SSH works until Linux boots and is tested."
    )
    rb.terminal(
        "=== ip -br link / addr ===\n"
        "enp1s0           UP   10.240.158.21/23 fe80::c27c:666c:ee41:1549/64 <UP,LOWER_UP>\n"
        "enx00e04c0f51a8  UP   192.168.100.1/24 fe80::7c16:718e:200c:154c/64 <UP,LOWER_UP>\n\n"
        "=== ip route ===\n"
        "default via 10.240.158.2 dev enp1s0 proto static metric 100\n"
        "10.240.158.0/23 dev enp1s0 proto kernel scope link src 10.240.158.21 metric 100\n"
        "192.168.100.0/24 dev enx00e04c0f51a8 proto kernel scope link src 192.168.100.1 metric 101\n\n"
        "=== Route lookup & forwarding check ===\n"
        "ip route get 8.8.8.8        -> via 10.240.158.2 dev enp1s0 src 10.240.158.21\n"
        "ip route get 192.168.100.10 -> dev enx00e04c0f51a8 src 192.168.100.1\n"
        "sysctl net.ipv4.ip_forward  -> 0\n\n"
        "=== Rollback command ===\n"
        "sudo nmcli connection delete fpga-nexus-boards",
        caption="Actual live activation, route isolation verification, and rollback command",
        font_size=6.0,
    )

    rb.h1("Commands Executed & Errors Encountered", "05")
    rb.table(
        ["Command", "Purpose & Outcome"],
        [
            ["`lsusb` / `lsusb -t`", "Identified `0bda:8153` RTL8153, `r8152` driver, and `480M` speed on Bus 001 Port 014."],
            ["`ip -br link`, `ip -br addr`, `ip route`", "Confirmed `enx00e04c0f51a8` (`NO-CARRIER`), `enp1s0` untouched (`10.240.158.21/23`), default route unchanged."],
            ["`sudo dmesg | tail -40`", "**Error:** `sudo: a password is required`; unprivileged `dmesg` failed (`Operation not permitted` due to `kernel.dmesg_restrict`). Worked around via `lsusb -t`, `ethtool -i`, and `/sys`. Run interactively with `sudo` if kernel log lines are desired."],
            ["`/usr/sbin/ethtool enx00e04c0f51a8`", "Read link modes and `Link detected: no`. Emitted non-fatal `netlink error: Operation not permitted` for privileged WoL/message-level query."],
            ["`/usr/sbin/ethtool -i enx00e04c0f51a8`", "Confirmed `driver: r8152`, `firmware-version: rtl8153b-2 v2 04/27/23`, `bus-info: usb-0000:00:14.0-14`."],
            ["`nmcli device status` / `connection show`", "Confirmed `enp1s0`=`Profile 1`, `enx00e04c0f51a8`=`unavailable`, `Wired connection 1` inactive (untouched)."],
            ["`sysctl net.ipv4.ip_forward`", "Confirmed `net.ipv4.ip_forward = 0` (IP forwarding disabled)."],
        ],
        col_ratios=[0.36, 0.64],
        font_size=6.5,
    )

    rb.h1("Verified vs. Pending Work", "06")
    rb.table(
        ["Item", "Details", "Status"],
        [
            ["USB-Ethernet hardware detection", "Realtek RTL8153 (`0bda:8153`) detected cleanly as `enx00e04c0f51a8`.", "PASS"],
            ["Linux driver binding", "In-kernel `r8152` bound (`rtl8153b-2 v2 04/27/23`).", "PASS"],
            ["IIT network isolation", "`enp1s0`, `Profile 1`, `/etc/netplan/`, and `ip_forward=0` untouched.", "PASS"],
            ["USB 3.0 speed negotiation", "Verified **5000M (USB 3.20)** on `usb2-port4` (`2-4`); was `480M` on `1-14`.", "PASS"],
            ["Gateway NM profile (`fpga-nexus-boards`)", "Auto-activated (`192.168.100.1/24`, metric 101, `never-default yes`).", "PASS"],
            ["Physical Ethernet PHY link", "`LOWER_UP`, `Link detected: yes`, `1000Mb/s Full` (L1/L2 only; LEDs uninspected).", "PASS"],
            ["Route separation & `ip_forward`", "`8.8.8.8` -> `enp1s0`; `192.168.100.10` -> `enx00e04c0f51a8`; `ip_forward=0`.", "PASS"],
            ["PYNQ-Z2 microSD & Linux IP", "microSD not inserted; no OS or `192.168.100.10` IP on board yet.", "PENDING HW"],
            ["Real direct board SSH & firewall", "**NOT tested / NOT added**; `OpenSSHBoardSession` remains fail-closed.", "PENDING HW"],
        ],
        col_ratios=[0.30, 0.54, 0.16],
        status_col=2,
        font_size=6.8,
    )

    rb.p(
        "**Next steps:** (1) Visually confirm PYNQ-Z2 RJ45 link LEDs on the physical board. "
        "(2) Once the PYNQ-Z2 microSD card is ready, flash PYNQ Linux, switch JP4=`SD`, verify UART boot, "
        "and configure `192.168.100.10/24` on PYNQ `eth0`. "
        "(3) Apply host firewall rules, test `ping` + TCP/22, pin the Ed25519 host key, and implement/validate real SSH "
        "per `docs/M15_HARDWARE_INTEGRATION_CHECKLIST.md`."
    )

    rb.render(str(out))
    return out


if __name__ == "__main__":
    p = build_report()
    print(f"OK: {p} ({p.stat().st_size} bytes)")
