# FPGA Nexus Deployment Templates

Configuration templates staged in `deploy/` are **not** automatically installed on the host. Review and obtain approval before copying files into system directories (`/etc/udev/rules.d/`, `/etc/systemd/system/`, etc.).

## Contents

- `udev/99-usb-blaster2.rules` — udev rules for Terasic DE10-Standard USB-Blaster II (`09fb:6810` uninitialized FX2, `09fb:6010` initialized) granting non-root access (`MODE="0666"`, `GROUP="plugdev"`, `TAG+="uaccess"`).
- [quartus-install.md](quartus-install.md) — Quartus Prime Stand-Alone Programmer (`24.1std.0 Build 1077`) **installed** in `~/opt/quartus/qprogrammer/` (`1.6G`, zero missing libs on Ubuntu 26.04.1 LTS); `quartus_pgm`, `jtagconfig`, and `blaster_6810.hex` verified (`intel_de10_standard.enabled=False` and `de10_standard_jtag_sram.programming_enabled=False` unchanged).
- `systemd/` — service unit templates (`fpga-nexus-server.service`, `fpga-nexus-gateway.service`) and [systemd/README.md](systemd/README.md).
- `env/gateway.env.example` — example gateway environment file.
- `boards.json.example` — example static board-instance mapping.

## Installing USB-Blaster II Udev Rules (Approval Required)

Confirm the gateway user belongs to `plugdev` (`id`), then install and reload:

```bash
sudo cp deploy/udev/99-usb-blaster2.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=09fb
```

Verify syntax offline before installing (if supported by your `udevadm` version):

```bash
udevadm verify deploy/udev/99-usb-blaster2.rules
```

After connecting a single DE10-Standard (`DE10-01`) with separate approval, verify permissions with:

```bash
udevadm test --action=add "$(udevadm info -q path -n /dev/bus/usb/<BUS>/<DEV>)"
```

## Rollback

```bash
sudo rm -f /etc/udev/rules.d/99-usb-blaster2.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=09fb
```

> **Note:** On multi-user hosts, consider tightening `MODE="0666"` to `MODE="0660"` once `plugdev` membership and `uaccess` ACLs are confirmed.
