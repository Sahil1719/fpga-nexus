# FPGA Nexus — Milestone 15 Hardware Integration Checklist (Direct PYNQ-Z2 SSH)

_Status: **IN PROGRESS (USB 3.0 `5000M` + Live `1000Mb/s Full` Link + `192.168.100.1/24` Active; PYNQ-Z2 microSD Still Missing)** — Do **not** mark PYNQ IP connectivity or SSH PASS until Linux boots and is physically tested._
_Gateway: HP 280 Pro G4 SFF · Ubuntu 24.04.5 LTS · Kernel `7.0.0-44-generic`_
_Target Board: Digilent / TUL PYNQ-Z2 (`xc7z020clg400-1`)_
_Last Updated: 2026-12-21_

## 0. Prerequisites Status
- [x] **Dedicated Ethernet interface** for the Ubuntu gateway PC — **Acquired & Verified at USB 3.0 `5000M` (2026-12-21):**
  - USB ID: `0bda:8153` (`Realtek Semiconductor Corp. RTL8153 Gigabit Ethernet Adapter`, `product=USB 10/100/1000 LAN`, `serial=DF1300E04C0F51A8`, `bcdDevice=31fd`, `firmware-version=rtl8153b-2 v2 04/27/23`)
  - Linux interface: `enx00e04c0f51a8` (MAC `00:e0:4c:0f:51:a8`)
  - Kernel driver: `r8152` (`/sys/bus/usb/drivers/r8152`, version `7.0.0-44-generic`)
  - **Initial port test (`1-14`):** `480M` (`bcdUSB 2.10`, `peer=none`, `bMaxPower=140mA`) — physically USB 2.0-only port.
  - **After moving to `usb2-port4` (`2-4`, paired with `usb1-port8`):** **`5000M` (`version=3.20`, `Bus 002 Device 002`, `bus-info=usb-0000:00:14.0-4`, `bMaxPower=184mA`) — USB 3.0 SuperSpeed VERIFIED via `lsusb -t` and sysfs.**
- [ ] **microSD card (16 GB+ recommended, Class 10 / U1+)** flashed with a compatible PYNQ-Z2 Linux image — **NOT YET AVAILABLE**.
- [x] Cat5e/Cat6 Ethernet patch cable connected between `enx00e04c0f51a8` and PYNQ-Z2 RJ45 — **Verified `LOWER_UP`, `Link detected: yes`, `1000Mb/s Full` (2026-12-21; Layer 1/2 PHY link only — no Linux OS yet).**
- [ ] USB micro-B cable (JTAG/UART power & `openFPGALoader` programming, verified in M3–M9).
- [ ] Optional 12 V / 2 A–3 A external barrel supply (recommended when running Linux + Ethernet + PL designs simultaneously; set JP5 jumper accordingly).

---

## 0A. Verified Gateway USB-Ethernet Inspection (2026-12-21)

### Adapter & Interface Summary
| Property | Verified Value |
|---|---|
| Gateway PC / OS / Kernel | HP 280 Pro G4 SFF / Ubuntu 24.04.5 LTS / `7.0.0-44-generic` |
| Existing IIT Interface (Untouched) | `enp1s0` — `UP`, `10.240.158.21/23`, MAC `84:a9:3e:87:7f:12`, NM profile `Profile 1` |
| Default Route (Untouched) | `default via 10.240.158.2 dev enp1s0 proto static metric 100` |
| New Adapter (`lsusb`) | `Bus 002 Device 002: ID 0bda:8153 Realtek Semiconductor Corp. RTL8153 Gigabit Ethernet Adapter` (initially `Bus 001 Device 031`) |
| xHCI Controller (`lspci -nn`) | `00:14.0 Intel Corporation 200 Series/Z370 Chipset Family USB 3.0 xHCI Controller [8086:a2af]` |
| Sysfs Path / Manufacturer / Product | `/sys/bus/usb/devices/2-4` / `Realtek` / `USB 10/100/1000 LAN` |
| Serial / `bcdDevice` / Power | `DF1300E04C0F51A8` / `31fd` / `184mA` (was `140mA` on USB 2.0 port `1-14`) |
| Negotiated USB Speed / Version | **`5000M` (USB 3.0 SuperSpeed)** / **`3.20`** on `usb2-port4` (`peer=usb1-port8`; was `480M` / `2.10` on `1-14`) |
| New Linux Interface | `enx00e04c0f51a8` (`UP`, `<BROADCAST,MULTICAST,UP,LOWER_UP>`, NM `connected` -> `fpga-nexus-boards`) |
| Driver / Firmware | `r8152` (`7.0.0-44-generic`) / `rtl8153b-2 v2 04/27/23` |
| Bus Info | `usb-0000:00:14.0-4` (was `usb-0000:00:14.0-14`) |
| Supported Ethernet Modes | `10baseT/Half,Full`, `100baseT/Half,Full`, `1000baseT/Half,Full` (auto-negotiation: Yes) |
| Advertised / Partner Modes | Local advertises `10/100 Half,Full`, `1000 Full`; Partner advertises `10/100 Half,Full`, `1000 Full` (Symmetric pause) |
| Current Link / Speed | **`Link detected: yes` / `Speed: 1000Mb/s` / `Duplex: Full`** (L1/L2 PHY only; no OS/IP on PYNQ yet) |
| Gateway Live IP / Route | **`192.168.100.1/24`** (`fe80::7c16:718e:200c:154c/64`), route `192.168.100.0/24 dev enx00e04c0f51a8 metric 101` |
| Route Separation Verified | `ip route get 8.8.8.8` -> `via 10.240.158.2 dev enp1s0`; `ip route get 192.168.100.10` -> `dev enx00e04c0f51a8` |
| `net.ipv4.ip_forward` | `0` (IP forwarding disabled) |
| Network Stack | `NetworkManager` `active`; `systemd-networkd` `inactive`; `/etc/netplan/01-network-manager-all.yaml` sets `renderer: NetworkManager` |
| Subnet Conflict Check (`192.168.100.0/24`) | **No conflict** with `10.240.158.0/23` or `127.0.0.0/8`; matches `SSHPolicy.allowed_cidrs` default |

### Commands Executed & Actual Notes / Errors
- `lsusb` — Confirmed `0bda:8153 Realtek Semiconductor Corp. RTL8153 Gigabit Ethernet Adapter` on `Bus 001 Device 031`.
- `lspci -nn` + sysfs `peer` inspection — Identified `Intel 200 Series/Z370 xHCI [8086:a2af]` with 4 hotplug USB 3.0 ports (`usb2-port1..4` ↔ `usb1-port3,1,10,8`); proved initial port `1-14` had `peer=none` (USB 2.0-only).
- `lsusb -t` (after moving adapter to `usb2-port4`) — Confirmed `Bus 002 Device 002`, `Driver=r8152`, **`5000M`**, sysfs `version=3.20`, `speed=5000`, `bMaxPower=184mA`. (Keyboard moved from `1-12` to `1-14` at `1.5M`.)
- `ip -br link`, `ip -br addr`, `ip route` — Confirmed `enx00e04c0f51a8` exists (`NO-CARRIER`), `enp1s0` remains `10.240.158.21/23`, and default route remains `via 10.240.158.2 dev enp1s0`.
- `sudo dmesg | tail -40` (non-interactive check) — **Error:** `sudo: a password is required` and unprivileged `dmesg` returned `Operation not permitted` (expected Ubuntu 24.04 `kernel.dmesg_restrict`). Kernel buffer was **not** read; USB/driver details were verified via `lsusb`, `lsusb -t`, `ethtool`, and `/sys`. User can run `sudo dmesg | tail -40` interactively in a terminal if boot/plug messages are needed.
- `/usr/sbin/ethtool enx00e04c0f51a8` — Returned full supported/advertised Ethernet link modes, auto-negotiation `on`, `Speed: Unknown!`, `Link detected: no`. Emitted one non-fatal privileged query error: `netlink error: Operation not permitted` (run with `sudo` interactively only if full WoL/netlink fields are required).
- `/usr/sbin/ethtool -i enx00e04c0f51a8` — Returned `driver: r8152`, `version: 7.0.0-44-generic`, `firmware-version: rtl8153b-2 v2 04/27/23`, `bus-info: usb-0000:00:14.0-14`.
- `nmcli device status` / `nmcli connection show` — Confirmed `enp1s0` uses `Profile 1`, `enx00e04c0f51a8` is `unavailable` (no link yet), and `Wired connection 1` is inactive (untouched).
- `sysctl net.ipv4.ip_forward` — Returned `0`.
- `cat /etc/netplan/01-network-manager-all.yaml` — Confirmed `renderer: NetworkManager`. (Second file `90-NM-4b606356-f848-49e3-81cb-ac6371a6bf6c.yaml` is `0600 root:root` and belongs to `enp1s0`; left untouched.)

---

## 1. PYNQ-Z2 Linux Image Compatibility
- [ ] Download an official **TUL PYNQ-Z2** image (e.g., PYNQ v3.0.1 / v3.1 for `PYNQ-Z2`, Ubuntu 22.04 ARMv7l base) and verify SHA-256 checksum before flashing.
- [ ] Confirm kernel/rootfs supports:
  - `openssh-server` (OpenSSH 8.x/9.x)
  - `pynq` Python package / `/dev/xdevcfg` or FPGA manager overlay loader (note: JTAG volatile SRAM load still remains supported via `openFPGALoader`)
  - Static IP or DHCP client on `eth0`
  - Unprivileged user account (`xilinx`) with dedicated SSH key authentication (password login disabled once verified).
- [ ] Flash image cleanly using Balena Etcher or `dd` (`sync` before removing card).
- [ ] Record exact image filename, version, SHA-256, and kernel version (`uname -a`).

## 2. SD-Card Boot Configuration
- [ ] Confirm PYNQ-Z2 **JP4 boot jumper** is set to **`SD`** (not `QSPI` or `JTAG`).
  - _Note:_ Verify whether JTAG PL SRAM programming via `openFPGALoader -b pynq_z2` continues working cleanly with JP4=`SD` once booted.
- [ ] Confirm **JP5 power jumper** matches chosen power source (`USB` vs `REG`).
- [ ] Insert microSD card, power on board, and confirm boot completion:
  - `DONE` LED illuminates green once initial bitstream loads.
  - Serial UART (`115200 8N1` on FTDI port B `/dev/ttyUSBx`) shows Linux login prompt (verify before configuring headless Ethernet).
- [ ] Immediately change default PYNQ password (`xilinx`) and record new credential in a password manager — never commit to repo.

## 3. PYNQ Ethernet Configuration _(Blocked — No microSD Card Yet)_
- [ ] Connect PYNQ-Z2 RJ45 port to `enx00e04c0f51a8` (or isolated VLAN port).
- [ ] Check which network manager owns `eth0` on the flashed image (`netplan`, `NetworkManager`/`nmcli`, or `/etc/network/interfaces.d/`). Some PYNQ-Z2 releases use `ifupdown` rather than `netplan`.
- [ ] Assign static IP inside the isolated board subnet (`192.168.100.10/24`, matching `SSHPolicy.allowed_cidrs=('192.168.100.0/24',)` in `gateway/services/ssh_coordinator.py`), with **no default gateway** and **no campus LAN DNS** (board stays isolated from the internet unless explicitly approved).
- [ ] Example netplan config on PYNQ-Z2 (`/etc/netplan/60-fpga-nexus.yaml`, if `netplan` is used):
  ```yaml
  network:
    version: 2
    ethernets:
      eth0:
        dhcp4: false
        addresses: [192.168.100.10/24]
  ```
- [ ] Apply (`sudo netplan apply`, or equivalent `nmcli` / `ifreload`) and verify `ip -brief addr show eth0` shows `UP 192.168.100.10/24`.
- [ ] Confirm link speed & carrier (`ethtool eth0` -> `Link detected: yes`; `/usr/sbin/ethtool` is available on the gateway too).

## 4. Gateway Network Interface Configuration _(Active & Verified — `1000Mb/s Full`, `192.168.100.1/24` Live)_
- [x] USB-Ethernet adapter detected as `enx00e04c0f51a8` (`r8152`) and **moved to USB 3.0 port `usb2-port4` (`2-4`), verified at `5000M` (`version=3.20`)**.
- [x] Existing `enp1s0` (`10.240.158.21/23`) confirmed untouched and sole default route (`via 10.240.158.2 metric 100`).
- [x] Verified `net.ipv4.ip_forward = 0` and no subnet conflict with `192.168.100.0/24`.
- [x] **NetworkManager profile created interactively by user (2026-12-21):**
  ```bash
  sudo nmcli connection add type ethernet con-name fpga-nexus-boards \
    ifname enx00e04c0f51a8 \
    ipv4.method manual \
    ipv4.addresses 192.168.100.1/24 \
    ipv4.never-default yes \
    ipv4.ignore-auto-dns yes \
    ipv6.method link-local \
    connection.autoconnect yes
  ```
  - Created UUID: `bcd1fd62-00d2-4ac8-8f77-9a7c3cdaafa6`.
  - Ubuntu 24.04 NetworkManager backend persisted it as `/etc/netplan/90-NM-bcd1fd62-00d2-4ac8-8f77-9a7c3cdaafa6.yaml` (`0600`, 584 B); existing `01-network-manager-all.yaml` and `90-NM-4b606356-f848-49e3-81cb-ac6371a6bf6c.yaml` (`enp1s0`) remained untouched.
  - _Rollback:_ `sudo nmcli connection delete fpga-nexus-boards`
- [x] **Physical Ethernet link & auto-activation verified (2026-12-21, cable to powered PYNQ-Z2 in JTAG mode, no microSD):**
  - `ip -br link`: `enx00e04c0f51a8  UP  <BROADCAST,MULTICAST,UP,LOWER_UP>`.
  - `ethtool enx00e04c0f51a8`: `Link detected: yes`, `Speed: 1000Mb/s`, `Duplex: Full`, `Auto-negotiation: on`, partner advertises `10/100 Half,Full` + `1000 Full` (Symmetric pause). _(Non-fatal unprivileged `netlink error: Operation not permitted` emitted for WoL/message-level query.)_
  - NetworkManager **auto-activated** `fpga-nexus-boards` on `enx00e04c0f51a8` (manual `nmcli connection up` not needed).
  - `ip -br addr`: `enx00e04c0f51a8  UP  192.168.100.1/24 fe80::7c16:718e:200c:154c/64`.
  - `ip route get 8.8.8.8` -> `via 10.240.158.2 dev enp1s0 src 10.240.158.21`; `ip route get 192.168.100.10` -> `dev enx00e04c0f51a8 src 192.168.100.1`; `sysctl net.ipv4.ip_forward` -> `0`.
  - **Scope caveat:** Layer 1/2 PHY carrier only — PYNQ-Z2 RJ45 LEDs were not visually confirmed by software, and no OS/IP (`192.168.100.10`) or SSH exists on the board without the microSD card.
- [ ] Apply host firewall rules (`ufw` / `nftables`) when ready (not added yet):
  - Keep `net.ipv4.ip_forward=0` (no forwarding between `enx00e04c0f51a8` and `enp1s0`).
  - Allow gateway outbound TCP `22` to `192.168.100.0/24` only.
  - Deny board-initiated inbound connections to gateway SSH (`tcp/22`) and central server ports.

## 5. SSH Server Installation & Configuration (On PYNQ-Z2)
- [ ] Confirm OpenSSH is installed and enabled:
  ```bash
  sudo systemctl status ssh
  sudo systemctl enable --now ssh
  ```
- [ ] Create/use a dedicated non-root user for FPGA Nexus remote sessions (default in `common/boards.py` is `ssh_default_user='xilinx'`). If you pick a custom name (e.g., `nexus_lab`), update `AllowUsers`, `authorized_keys`, and `common/boards.py` / form input to match. **Do not allow `root` SSH login.**
- [ ] Verify `/etc/ssh/sshd_config` contains `Include /etc/ssh/sshd_config.d/*.conf` and watch for **first-match-wins** overrides in earlier drop-in files (e.g., `PasswordAuthentication yes` in a cloud-init file).
- [ ] Harden `/etc/ssh/sshd_config.d/99-fpga-nexus.conf` (ensure filename sorts before any conflicting drop-in, or edit `sshd_config` directly):
  ```text
  PermitRootLogin no
  PasswordAuthentication no
  KbdInteractiveAuthentication no
  PubkeyAuthentication yes
  AllowUsers xilinx
  AllowTcpForwarding no
  X11Forwarding no
  PermitTunnel no
  ClientAliveInterval 60
  ClientAliveCountMax 3
  ```
- [ ] Generate a dedicated ed25519 gateway-to-board keypair (stored outside web root with `0600` perms, e.g. `/etc/fpga-nexus/keys/pynq_z2_ed25519`), install **only** the public key in `~/.ssh/authorized_keys` (`0700` dir, `0600` file).
- [ ] Validate config (`sudo sshd -t`) and reload (`sudo systemctl reload ssh`).
- [ ] Verify effective active settings with `sudo sshd -T | grep -E 'permitrootlogin|passwordauthentication|allowusers|allowtcpforwarding|x11forwarding|permittunnel'`.

## 6. SSH Host-Key Pinning
- [ ] On the PYNQ-Z2 console, record the Ed25519 host key fingerprint:
  ```bash
  ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
  ```
- [ ] Capture the exact host key entry into a dedicated pinned `known_hosts` file on the gateway (e.g., `/etc/fpga-nexus/known_hosts_boards`), **comparing the fingerprint against the physical UART console output** (never blind TOFU in production).
- [ ] Configure `OpenSSHBoardSession` (M15 implementation using system `/usr/bin/ssh` + stdlib `pty` with `shell=False` — note `paramiko` and `asyncssh` are **not** installed) with:
  - `-o StrictHostKeyChecking=yes`
  - `-o UserKnownHostsFile=/etc/fpga-nexus/known_hosts_boards`
  - `-o BatchMode=yes`
  - `-o IdentitiesOnly=yes`
  - `-o ForwardAgent=no`
  - `-o ClearAllForwardings=yes`
  - `-o PermitLocalCommand=no`
  - `-o ConnectTimeout=5`
  - `-o ServerAliveInterval=30`
  - `-o ServerAliveCountMax=3`
  - `-o EscapeChar=none`
  - `-p 22` and `--` before `<user>@<host>` (prevents option injection)
- [ ] Negative test: verify connection is **immediately rejected** if a mismatched host key is presented.

## 7. Board Connectivity Testing (Gateway -> PYNQ-Z2)
- [ ] `ping -c 4 -I enx00e04c0f51a8 192.168.100.10` (0% packet loss).
- [ ] `/usr/bin/nc -zv 192.168.100.10 22` (TCP/22 reachable from gateway).
- [ ] Confirm **negative isolation test**: PYNQ-Z2 cannot reach the campus LAN / gateway SSH / internet.
- [ ] Confirm **coexistence test**: while Linux & Ethernet are up, `/usr/bin/python3 -m gateway.agent board-status --refresh` still detects `0403:6010` + `xc7z020` cleanly and programming `nexus_blink.bit` over JTAG still succeeds without crashing Linux.

## 8. Real SSH Session Testing (End-to-End Through FPGA Nexus)
- [ ] **Architecture placement note:** Currently `server/app.py` instantiates `SSHCoordinator` inside `NexusServer` (single-machine mode). For **multi-machine M16**, relay terminal frames over `GatewayRemoteClient`'s outbound `wss://` channel so the central server never needs access to `192.168.100.0/24`.
- [ ] Add explicit config/CLI flags to `server/main.py` to pass `SSHPolicy(hardware_ssh_enabled=True, board_targets={"pynq_z2": "192.168.100.10"}, allowed_cidrs=("192.168.100.0/24",))`.
- [ ] Replace the fail-closed stub in `OpenSSHBoardSession` (`gateway/services/ssh_coordinator.py`) using parameterized `/usr/bin/ssh` + stdlib `pty` (`shell=False`, pinned `known_hosts`).
- [ ] Verify end-to-end from browser terminal (`https://<server>:8443/`):
  - [ ] Login -> reserve `pynq_z2` -> create `direct_ssh` session -> single-use WS ticket auth -> interactive prompt on real PYNQ-Z2.
  - [ ] Run safe verification commands (`whoami`, `hostname`, `uname -a`, `ip -brief addr`, `ls`).
  - [ ] Confirm terminal resize, Ctrl+C, `exit`, and clean session status transition to `terminated`.
  - [ ] Confirm releasing reservation immediately kills the active real SSH session on the board.
  - [ ] Confirm reservation expiry kills the active real SSH session on the board.
  - [ ] Confirm cross-user hijack, reused ticket, non-reserved board, and out-of-subnet IP (`127.0.0.1`, `169.254.169.254`, `10.x.x.x`) are all rejected.
  - [ ] Confirm **no gateway PC shell access** is possible via any message or escape sequence.
- [ ] Update `common/boards.py` `pynq_z2.ssh_status` from `"pending_hardware"` to `"online"` **only after** all checks above pass.
- [ ] Generate final Milestone 15 completion PDF report with captured live terminal evidence, `audit_log` rows, and updated Master Report.
