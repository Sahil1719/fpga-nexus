"""USB/FTDI and JTAG hardware detection with optional physical-path/serial selectors."""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import signal
import subprocess
from datetime import datetime, timezone
from typing import Dict, List, Optional

FTDI_VID = "0403"
FTDI_PID = "6010"
ALTERA_VID = "09fb"
USB_BLASTER2_UNINIT_PID = "6810"
USB_BLASTER2_INIT_PID = "6010"
USB_BLASTER2_PIDS = frozenset({USB_BLASTER2_UNINIT_PID, USB_BLASTER2_INIT_PID})
DE10_HPS_IDCODE = "0x4ba00477"
DE10_FPGA_IDCODE = "0x02d020dd"
SHARED_TUL_FACTORY_SERIAL = "1234-tul"
SAFE_QUARTUS_CABLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-\[\]: ()]{0,95}$")
DEFAULT_MPREMOTE_PATH = "/home/sahiln/opt/shrike/venv/bin/mpremote"
DEFAULT_ICEPROG_PATH = "/home/sahiln/opt/ecp5/bin/iceprog"

BUSDEV_RE = re.compile(r"^\d{1,3}:\d{1,3}$")
FTDI_SERIAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MISC_DEVICE_RE = re.compile(r"^0x[0-9a-fA-F]{1,8},\d{1,2},[A-Za-z0-9_-]{1,32}$")
SERIAL_PORT_RE = re.compile(r"^/dev/tty(?:ACM|USB)\d+$")
LSUSB_LINE_RE = re.compile(
    r"^Bus\s+(?P<bus>\d+)\s+Device\s+(?P<dev>\d+):\s+ID\s+(?P<vid>[0-9a-fA-F]{4}):(?P<pid>[0-9a-fA-F]{4})\s*(?P<desc>.*)$"
)


def validate_busdev_num(busdev_num: Optional[str]) -> Optional[str]:
    if busdev_num is None or not str(busdev_num).strip():
        return None
    val = str(busdev_num).strip()
    if not BUSDEV_RE.match(val):
        raise ValueError(f"Invalid busdev_num '{busdev_num}'; expected BBB:DDD")
    return val


def validate_ftdi_serial(ftdi_serial: Optional[str]) -> Optional[str]:
    if ftdi_serial is None or not str(ftdi_serial).strip():
        return None
    val = str(ftdi_serial).strip()
    if not FTDI_SERIAL_RE.match(val):
        raise ValueError(f"Invalid ftdi_serial '{ftdi_serial}'; disallowed characters")
    return val


def validate_misc_devices(misc_devices: Optional[tuple | list]) -> List[str]:
    if not misc_devices:
        return []
    out: List[str] = []
    for raw in misc_devices:
        val = str(raw).strip()
        if not MISC_DEVICE_RE.match(val):
            raise ValueError(f"Invalid misc_device spec '{raw}'; expected '0xIDCODE,IRLEN,name'")
        out.append(val)
    return out


def validate_serial_port(port: Optional[str]) -> Optional[str]:
    if port is None or not str(port).strip():
        return None
    val = str(port).strip()
    if not SERIAL_PORT_RE.match(val):
        raise ValueError(f"Invalid serial port '{port}'; expected /dev/ttyACMx or /dev/ttyUSBx")
    return val


def find_mpremote_executable(preferred: Optional[str] = None) -> Optional[str]:
    for cand in (preferred, DEFAULT_MPREMOTE_PATH, shutil.which("mpremote")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def find_iceprog_executable(preferred: Optional[str] = None) -> Optional[str]:
    for cand in (preferred, DEFAULT_ICEPROG_PATH, shutil.which("iceprog")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def build_iceprog_device_arg(
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
) -> Optional[str]:
    """Return a validated ``iceprog -d`` device selector (prefers ``d:BBB/DDD``)."""
    safe_busdev = validate_busdev_num(busdev_num)
    if safe_busdev:
        bus, dev = safe_busdev.split(":", 1)
        return f"d:{int(bus):03d}/{int(dev):03d}"
    safe_serial = validate_ftdi_serial(ftdi_serial)
    if safe_serial:
        return f"s:0x{FTDI_VID}:0x{FTDI_PID}:{safe_serial}"
    return None


def normalize_jtag_idcode(raw: Optional[str]) -> Optional[str]:
    """Normalize hex JTAG IDCODE strings (e.g. '0x3727093' -> '0x03727093')."""
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if not s:
        return None
    if s.startswith("0x"):
        s = s[2:]
    try:
        return f"0x{int(s, 16):08x}"
    except ValueError:
        return None


USB_PATH_PORT_CHAIN_RE = re.compile(r"^pci-[0-9a-fA-F:.]+-usb-\d+:([0-9]+(?:\.[0-9]+)*)$")


def validate_quartus_cable(cable: Optional[str]) -> str:
    """Validate an explicit USB-Blaster II cable selector for ``quartus_pgm -c``."""
    if not isinstance(cable, str) or not cable.strip():
        raise ValueError("DE10-Standard requires an explicit Quartus cable selector")
    val = cable.strip()
    if any(ch in val for ch in ("\x00", "\n", "\r", ";", "&", "|", "$", "`")):
        raise ValueError(f"Disallowed characters in Quartus cable selector '{cable}'")
    if not SAFE_QUARTUS_CABLE_RE.match(val):
        raise ValueError(f"Invalid Quartus cable selector format '{cable}'")
    # Reject bare ambiguous cable names when multiple identical DE10 boards may exist.
    if val.lower() in ("de-soc", "usb-blasterii", "usb-blaster ii"):
        raise ValueError(
            f"Ambiguous cable selector '{val}'; include cable index or physical port (e.g. 'DE-SoC [1-8.1]' or '2')"
        )
    return val


def derive_quartus_cable_selector(
    usb_dev: Optional[Dict[str, object]] = None,
    *,
    explicit_cable: Optional[str] = None,
    usb_path: Optional[str] = None,
    busdev_num: Optional[str] = None,
) -> str:
    """Derive a deterministic, non-ambiguous Quartus ``-c`` cable selector for USB-Blaster II.

    Prefers an explicitly validated ``explicit_cable`` (e.g. from operator/jtagconfig mapping).
    Otherwise translates Linux USB bus + sysfs ``usb_path`` (``pci-...-usb-0:5.1``) into
    ``DE-SoC [<bus>-<port_chain>]`` (e.g. ``DE-SoC [1-5.1]``). Fails closed when neither is
    unambiguously available; never returns bare ``DE-SoC`` or raw serials without mapping.
    """
    if explicit_cable is not None and str(explicit_cable).strip():
        return validate_quartus_cable(str(explicit_cable))
    eff_path = str((usb_dev or {}).get("usb_path") or usb_path or "").strip()
    raw_bus = (usb_dev or {}).get("bus")
    if (raw_bus is None or not str(raw_bus).strip()) and (busdev_num or (usb_dev or {}).get("busdev_num")):
        bd = validate_busdev_num(str(busdev_num or (usb_dev or {}).get("busdev_num")))
        raw_bus = bd.split(":", 1)[0] if bd else None
    if not eff_path or not raw_bus or not str(raw_bus).strip().isdigit():
        raise ValueError(
            "Cannot derive unambiguous Quartus USB-Blaster II cable selector; "
            "provide explicit cable selector or verified bus + usb_path"
        )
    m = USB_PATH_PORT_CHAIN_RE.match(eff_path)
    if not m:
        raise ValueError(f"Unsupported usb_path format '{eff_path}' for Quartus cable selector derivation")
    bus_int = int(str(raw_bus).strip())
    if bus_int <= 0 or bus_int > 999:
        raise ValueError(f"Invalid USB bus number '{raw_bus}' for Quartus cable selector")
    port_chain = m.group(1)
    return validate_quartus_cable(f"DE-SoC [{bus_int}-{port_chain}]")


def detect_usb_blaster2(
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
    usb_path: Optional[str] = None,
) -> Dict[str, object]:
    """Read-only lsusb/udev discovery for Altera/Intel USB-Blaster II (09fb:6810 / 09fb:6010)."""
    sel_busdev = validate_busdev_num(busdev_num)
    sel_serial = validate_ftdi_serial(ftdi_serial)
    sel_path = str(usb_path).strip() if usb_path else None
    if not shutil.which("lsusb"):
        return {"detected": False, "error": "lsusb is not installed", "devices": []}
    result = run_command(["lsusb"])
    devices: List[Dict[str, object]] = []
    for line in result["stdout"].splitlines():
        m = LSUSB_LINE_RE.match(line.strip())
        if not m:
            continue
        vid = m.group("vid").lower()
        pid = m.group("pid").lower()
        if vid != ALTERA_VID or pid not in USB_BLASTER2_PIDS:
            continue
        bus = m.group("bus").zfill(3)
        dev = m.group("dev").zfill(3)
        bd = f"{bus}:{dev}"
        udev_props = _read_udev_usb_props(bus, dev)
        serial_short = udev_props["ftdi_serial"]
        if sel_busdev and bd != sel_busdev:
            continue
        if sel_serial and (not serial_short or serial_short != sel_serial):
            continue
        if sel_path and (not udev_props["usb_path"] or udev_props["usb_path"] != sel_path):
            continue
        devices.append({
            "vendor_id": vid,
            "product_id": pid,
            "bus": bus,
            "device": dev,
            "busdev_num": bd,
            "usb_path": udev_props["usb_path"],
            "ftdi_serial": serial_short,
            "vendor_string": udev_props["vendor_string"],
            "model_string": udev_props["model_string"],
            "blaster_initialized": pid == USB_BLASTER2_INIT_PID,
            "description": line.strip(),
        })
    return {
        "detected": bool(devices),
        "devices": devices,
        "selector": {"busdev_num": sel_busdev, "ftdi_serial": sel_serial, "usb_path": sel_path}
        if (sel_busdev or sel_serial or sel_path)
        else None,
    }


def device_matches_profile(usb_dev: Dict[str, object], profile) -> bool:
    """Match a detected USB dict against ``profile`` without relying on VID:PID alone.

    PYNQ-Z2 and Lattice ECP5-5G Versa share FTDI VID:PID 0403:6010. When udev
    ``vendor_string`` / ``model_string`` are present, they must match the profile's
    patterns so boards can never cross-match. Profiles with ``require_usb_strings=True``
    reject unlabelled devices lacking USB identity strings.
    """
    if not isinstance(usb_dev, dict):
        return False
    prof_vid = str(getattr(profile, "usb_vid", "") or "").strip().lower()
    prof_pid = str(getattr(profile, "usb_pid", "") or "").strip().lower()
    if not prof_vid or not prof_pid:
        return False
    if str(usb_dev.get("vendor_id", "")).lower() != prof_vid:
        return False
    got_pid = str(usb_dev.get("product_id", "")).lower()
    if getattr(profile, "transport", "") == "usb_blaster2":
        if got_pid not in USB_BLASTER2_PIDS:
            return False
    elif got_pid != prof_pid:
        return False

    vendor_pat = getattr(profile, "usb_vendor_match", None)
    model_pat = getattr(profile, "usb_model_match", None)
    require_strings = bool(getattr(profile, "require_usb_strings", False))
    vendor_str = str(usb_dev.get("vendor_string") or "").strip()
    model_str = str(usb_dev.get("model_string") or "").strip()

    if vendor_pat:
        if vendor_str:
            if not re.search(vendor_pat, vendor_str):
                return False
        elif require_strings:
            return False
    if model_pat:
        if model_str:
            if not re.search(model_pat, model_str):
                return False
        elif require_strings:
            return False
    return True


def _parse_jtag_output(output: str) -> Dict[str, object]:
    """Parse ``openFPGALoader --detect`` output across Xilinx, Lattice, Intel, etc.

    Parses per ``index N:`` block so an ARM Cortex-A9 DAP IDCODE (e.g. Zynq
    index 0 ``0x4ba00477``) is never confused with the FPGA fabric TAP IDCODE
    (index 1 ``0x03727093``). Falls back to flat regexes for synthetic outputs.
    """
    blocks: List[Dict[str, object]] = []
    cur: Optional[Dict[str, object]] = None
    for raw_line in output.splitlines():
        line = raw_line.strip()
        m_idx = re.match(r"^index\s+(\d+)\s*:", line, re.I)
        if m_idx:
            cur = {"index": int(m_idx.group(1))}
            blocks.append(cur)
            continue
        if cur is None:
            continue
        m_id = re.match(r"^idcode\s+(0x[0-9a-fA-F]+)", line, re.I)
        if m_id:
            cur["idcode"] = normalize_jtag_idcode(m_id.group(1))
            continue
        m_mfr = re.match(r"^manufacturer\s+([A-Za-z0-9_.-]+)", line, re.I)
        if m_mfr:
            cur["manufacturer"] = m_mfr.group(1)
            continue
        m_fam = re.match(r"^family\s+([A-Za-z0-9_.-]+)", line, re.I)
        if m_fam:
            cur["family"] = m_fam.group(1)
            continue
        m_mod = re.match(r"^model\s+([A-Za-z0-9][A-Za-z0-9_.-]*)", line, re.I)
        if m_mod:
            cur["fpga_model"] = m_mod.group(1)
            continue
        m_ir = re.match(r"^irlength\s+(\d+)", line, re.I)
        if m_ir:
            cur["irlength"] = int(m_ir.group(1))
            continue
        m_type = re.match(r"^type\s+(.+)$", line, re.I)
        if m_type:
            cur["type"] = m_type.group(1).strip()

    fpga_blocks = [b for b in blocks if b.get("fpga_model")]
    if fpga_blocks:
        chosen = fpga_blocks[0]
        return {
            "manufacturer": chosen.get("manufacturer"),
            "family": chosen.get("family"),
            "fpga_model": chosen.get("fpga_model"),
            "idcode": chosen.get("idcode"),
            "irlength": chosen.get("irlength"),
            "jtag_chain": blocks,
        }

    # Flat fallback (handles terse/mocked outputs without 'index N:' headers).
    model = re.search(r"\bmodel\s+([A-Za-z0-9][A-Za-z0-9_.-]*)", output, re.I)
    family = re.search(r"\bfamily\s+([A-Za-z0-9_.-]+)", output, re.I)
    manufacturer = re.search(r"\bmanufacturer\s+([A-Za-z0-9_.-]+)", output, re.I)
    idcode = re.search(r"\bidcode\s+(0x[0-9a-fA-F]+)", output, re.I)
    irlength = re.search(r"\birlength\s+(\d+)", output, re.I)
    return {
        "manufacturer": manufacturer.group(1) if manufacturer else None,
        "family": family.group(1) if family else None,
        "fpga_model": model.group(1) if model else None,
        "idcode": normalize_jtag_idcode(idcode.group(1)) if idcode else None,
        "irlength": int(irlength.group(1)) if irlength else None,
        "jtag_chain": blocks,
    }


def run_command(command, timeout=20):
    proc = None
    try:
        proc = subprocess.Popen(
            list(command),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=False,
            start_new_session=True,
        )
        stdout, stderr = proc.communicate(timeout=timeout)
        return {
            "returncode": proc.returncode,
            "stdout": (stdout or "").replace("\x00", ""),
            "stderr": (stderr or "").replace("\x00", ""),
        }
    except subprocess.TimeoutExpired:
        stdout, stderr = "", ""
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                stdout, stderr = proc.communicate(timeout=2)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    stdout, stderr = proc.communicate(timeout=2)
                except Exception:
                    pass
            except Exception:
                pass
        return {
            "returncode": -1,
            "stdout": (stdout or "").replace("\x00", ""),
            "stderr": ((stderr or "") + "\nCommand timed out").strip().replace("\x00", ""),
        }
    except OSError as exc:
        return {
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
        }


def _read_udev_usb_props(bus: str, dev: str) -> Dict[str, Optional[str]]:
    """Read non-privileged USB path and FTDI serial metadata via ``udevadm info``."""
    props: Dict[str, Optional[str]] = {
        "usb_path": None,
        "ftdi_serial": None,
        "vendor_string": None,
        "model_string": None,
    }
    if not shutil.which("udevadm"):
        return props
    dev_node = f"/dev/bus/usb/{int(bus):03d}/{int(dev):03d}"
    if not os.path.exists(dev_node):
        return props
    res = run_command(["udevadm", "info", "-q", "property", "-n", dev_node], timeout=5)
    if res["returncode"] != 0:
        return props
    for line in res["stdout"].splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k == "ID_PATH":
            props["usb_path"] = v.strip() or None
        elif k == "ID_SERIAL_SHORT":
            props["ftdi_serial"] = v.strip() or None
        elif k == "ID_VENDOR":
            props["vendor_string"] = v.strip() or None
        elif k == "ID_MODEL":
            props["model_string"] = v.strip() or None
    return props


def detect_usb(
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
    usb_path: Optional[str] = None,
) -> Dict[str, object]:
    sel_busdev = validate_busdev_num(busdev_num)
    sel_serial = validate_ftdi_serial(ftdi_serial)
    sel_path = str(usb_path).strip() if usb_path else None

    if not shutil.which("lsusb"):
        return {
            "detected": False,
            "error": "lsusb is not installed",
            "devices": [],
        }

    result = run_command(["lsusb"])
    devices: List[Dict[str, object]] = []

    for line in result["stdout"].splitlines():
        m = LSUSB_LINE_RE.match(line.strip())
        if not m:
            if FTDI_VID + ":" + FTDI_PID in line.lower():
                devices.append({
                    "vendor_id": FTDI_VID,
                    "product_id": FTDI_PID,
                    "description": line.strip(),
                })
            continue
        vid = m.group("vid").lower()
        pid = m.group("pid").lower()
        if vid != FTDI_VID or pid != FTDI_PID:
            continue
        bus = m.group("bus").zfill(3)
        dev = m.group("dev").zfill(3)
        bd = f"{bus}:{dev}"
        udev_props = _read_udev_usb_props(bus, dev)
        serial_short = udev_props["ftdi_serial"]
        shared_serial = bool(serial_short and serial_short.lower() == SHARED_TUL_FACTORY_SERIAL)

        if sel_busdev and bd != sel_busdev:
            continue
        if sel_serial and (not serial_short or serial_short != sel_serial):
            continue
        if sel_path and (not udev_props["usb_path"] or udev_props["usb_path"] != sel_path):
            continue

        devices.append({
            "vendor_id": vid,
            "product_id": pid,
            "bus": bus,
            "device": dev,
            "busdev_num": bd,
            "usb_path": udev_props["usb_path"],
            "ftdi_serial": serial_short,
            "vendor_string": udev_props["vendor_string"],
            "model_string": udev_props["model_string"],
            "shared_factory_serial": shared_serial,
            "description": line.strip(),
        })

    return {
        "detected": bool(devices),
        "devices": devices,
        "selector": {
            "busdev_num": sel_busdev,
            "ftdi_serial": sel_serial,
            "usb_path": sel_path,
        }
        if (sel_busdev or sel_serial or sel_path)
        else None,
    }


def detect_jtag(
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
    misc_devices: Optional[tuple | list] = None,
) -> Dict[str, object]:
    sel_busdev = validate_busdev_num(busdev_num)
    sel_serial = validate_ftdi_serial(ftdi_serial)
    valid_misc = validate_misc_devices(misc_devices)

    executable = shutil.which("openFPGALoader")
    if not executable:
        return {
            "detected": False,
            "error": "openFPGALoader not found",
        }

    cmd = [executable, "--detect"]
    for spec in valid_misc:
        cmd.extend(["--misc-device", spec])
    if sel_busdev:
        cmd.extend(["--busdev-num", sel_busdev])
    elif sel_serial:
        cmd.extend(["--ftdi-serial", sel_serial])

    result = run_command(cmd)
    output = (result["stdout"] + "\n" + result["stderr"]).replace("\x00", "")
    parsed = _parse_jtag_output(output)
    detected = bool(parsed["fpga_model"]) and result["returncode"] == 0

    return {
        "detected": detected,
        "manufacturer": parsed["manufacturer"],
        "family": parsed["family"],
        "fpga_model": parsed["fpga_model"],
        "idcode": parsed["idcode"],
        "irlength": parsed["irlength"],
        "jtag_chain": parsed["jtag_chain"],
        "selector": {
            "busdev_num": sel_busdev,
            "ftdi_serial": sel_serial,
        }
        if (sel_busdev or sel_serial)
        else None,
        "raw_output": output.strip(),
        "error": result["stderr"].strip() if not detected else None,
    }


def detect_usb_serial(
    *,
    usb_vid: Optional[str] = None,
    usb_pid: Optional[str] = None,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
    usb_path: Optional[str] = None,
) -> Dict[str, object]:
    """Detect USB-CDC serial boards (e.g. RP2040 MicroPython on Vicharak Shrike-lite)."""
    sel_vid = str(usb_vid).strip().lower() if usb_vid else None
    sel_pid = str(usb_pid).strip().lower() if usb_pid else None
    sel_busdev = validate_busdev_num(busdev_num)
    sel_serial = validate_ftdi_serial(ftdi_serial)
    sel_path = str(usb_path).strip() if usb_path else None

    if not shutil.which("udevadm"):
        return {"detected": False, "error": "udevadm is not installed", "devices": []}

    devices: List[Dict[str, object]] = []
    for node in sorted(glob.glob("/dev/ttyACM*")):
        if not SERIAL_PORT_RE.match(node):
            continue
        res = run_command(["udevadm", "info", "-q", "property", "-n", node], timeout=5)
        if res["returncode"] != 0:
            continue
        props: Dict[str, str] = {}
        for line in res["stdout"].splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k] = v.strip()
        vid = (props.get("ID_VENDOR_ID") or "").lower()
        pid = (props.get("ID_MODEL_ID") or "").lower()
        if not vid or not pid:
            continue
        if sel_vid and vid != sel_vid:
            continue
        if sel_pid and pid != sel_pid:
            continue
        bus = (props.get("BUSNUM") or "").zfill(3) if props.get("BUSNUM") else ""
        dev = (props.get("DEVNUM") or "").zfill(3) if props.get("DEVNUM") else ""
        bd = f"{bus}:{dev}" if (bus and dev) else None
        raw_path = props.get("ID_PATH") or None
        # Strip trailing USB interface suffix (e.g. ':1.0') so ID_PATH matches parent USB device topology.
        if raw_path and re.search(r":\d+\.\d+$", raw_path):
            raw_path = re.sub(r":\d+\.\d+$", "", raw_path)
        ser = props.get("ID_SERIAL_SHORT") or None
        if sel_busdev and bd != sel_busdev:
            continue
        if sel_serial and ser != sel_serial:
            continue
        if sel_path and raw_path != sel_path:
            continue
        devices.append({
            "vendor_id": vid,
            "product_id": pid,
            "bus": bus or None,
            "device": dev or None,
            "busdev_num": bd,
            "usb_path": raw_path,
            "serial_port": node,
            "ftdi_serial": ser,
            "vendor_string": props.get("ID_VENDOR") or None,
            "model_string": props.get("ID_MODEL") or None,
            "shared_factory_serial": False,
            "transport": "usb_cdc",
            "description": f"{node} ({vid}:{pid} {props.get('ID_MODEL', '')})".strip(),
        })

    return {
        "detected": bool(devices),
        "devices": devices,
        "selector": {
            "busdev_num": sel_busdev,
            "ftdi_serial": sel_serial,
            "usb_path": sel_path,
        }
        if (sel_busdev or sel_serial or sel_path)
        else None,
    }


def probe_shrike_micropython(
    serial_port: str,
    *,
    expected_model: str = "SLG47910V",
    executable: Optional[str] = None,
    timeout: int = 6,
) -> Dict[str, object]:
    """Verify Shrike-lite MicroPython REPL responds and exposes the ``shrike`` loader module."""
    port = validate_serial_port(serial_port)
    exe = find_mpremote_executable(executable)
    if not exe:
        return {
            "detected": False,
            "manufacturer": None,
            "family": None,
            "fpga_model": None,
            "idcode": None,
            "serial_port": port,
            "error": "mpremote not found (expected ~/opt/shrike/venv/bin/mpremote)",
        }
    res = run_command(
        [exe, "connect", str(port), "exec", "import shrike; print('SHRIKE_OK')"],
        timeout=timeout,
    )
    output = (res["stdout"] + "\n" + res["stderr"]).replace("\x00", "").strip()
    ok = res["returncode"] == 0 and "SHRIKE_OK" in res["stdout"]
    return {
        "detected": ok,
        "manufacturer": "renesas" if ok else None,
        "family": "ForgeFPGA" if ok else None,
        "fpga_model": expected_model if ok else None,
        "idcode": None,
        "irlength": None,
        "jtag_chain": [],
        "serial_port": port,
        "raw_output": output,
        "error": None if ok else (output or "Shrike MicroPython probe failed"),
    }


def _has_passive_usb_identity(usb_dev: object) -> bool:
    """Require FTDI serial (primary) or usb_path (fallback); fail closed if both absent."""
    if not isinstance(usb_dev, dict):
        return False
    ser = str(usb_dev.get("ftdi_serial") or "").strip()
    upath = str(usb_dev.get("usb_path") or "").strip()
    return bool(ser or upath)


def _passive_scan_response(
    *,
    usb: Dict[str, object],
    target_devs: List[Dict[str, object]],
    label: str,
    transport_note: str,
    warnings: Optional[List[str]] = None,
) -> Dict[str, object]:
    """Build a fail-closed passive discovery response with zero active JTAG/CDC/SPI probing."""
    usb_err = str(usb.get("error") or "").strip() if not usb.get("detected") else ""
    if not usb.get("detected"):
        passive_ok = False
        err: Optional[str] = usb_err or f"No USB device matching '{label}' detected during passive scan"
    elif len(target_devs) > 1:
        passive_ok = False
        err = f"Ambiguous passive USB scan matched {len(target_devs)} devices for '{label}'"
    elif len(target_devs) == 0:
        passive_ok = False
        err = f"No USB device matching profile '{label}' detected during passive scan"
    elif not _has_passive_usb_identity(target_devs[0]):
        passive_ok = False
        err = f"Missing passive USB identity (no ftdi_serial or usb_path) for '{label}'"
    else:
        passive_ok = True
        err = None
    out: Dict[str, object] = {
        "application": "FPGA Nexus Gateway Agent",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "gateway_status": "online",
        "scan_mode": "passive",
        "passive_usb_verified": passive_ok,
        "usb": usb,
        "jtag": {
            "detected": False,
            "manufacturer": None,
            "family": None,
            "fpga_model": None,
            "idcode": None,
            "irlength": None,
            "jtag_chain": [],
            "raw_output": transport_note,
            "error": err,
        },
        "hardware_status": "not_ready",
    }
    if warnings:
        out["warnings"] = warnings
    return out


def scan_hardware(
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
    usb_path: Optional[str] = None,
    profile=None,
    passive_only: bool = False,
) -> Dict[str, object]:
    is_passive = passive_only is not False
    if profile is not None and getattr(profile, "transport", "usb_jtag") == "usb_cdc":
        usb = detect_usb_serial(
            usb_vid=getattr(profile, "usb_vid", None),
            usb_pid=getattr(profile, "usb_pid", None),
            busdev_num=busdev_num,
            ftdi_serial=ftdi_serial,
            usb_path=usb_path,
        )
        devs = usb.get("devices") if isinstance(usb.get("devices"), list) else []
        target_devs = [d for d in devs if device_matches_profile(d, profile)]
        if is_passive:
            return _passive_scan_response(
                usb=usb,
                target_devs=target_devs,
                label=str(getattr(profile, "board_id", "usb_cdc")),
                transport_note="Passive USB-CDC discovery only; mpremote probe skipped during recovery.",
            )
        if len(target_devs) == 1 and target_devs[0].get("serial_port"):
            jtag = probe_shrike_micropython(
                str(target_devs[0]["serial_port"]),
                expected_model=str(getattr(profile, "jtag_model", "SLG47910V")),
                executable=getattr(profile, "programmer_executable", None),
            )
        elif len(target_devs) > 1:
            jtag = {
                "detected": False,
                "manufacturer": None,
                "family": None,
                "fpga_model": None,
                "idcode": None,
                "raw_output": "",
                "error": f"Ambiguous USB-CDC scan matched {len(target_devs)} devices for '{profile.board_id}'",
            }
        else:
            jtag = {
                "detected": False,
                "manufacturer": None,
                "family": None,
                "fpga_model": None,
                "idcode": None,
                "raw_output": "",
                "error": f"No USB-CDC device matching profile '{profile.board_id}' detected",
            }
        return {
            "application": "FPGA Nexus Gateway Agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "gateway_status": "online",
            "usb": usb,
            "jtag": jtag,
            "hardware_status": "ready" if usb["detected"] and len(target_devs) == 1 and jtag["detected"] else "not_ready",
        }

    if profile is not None and getattr(profile, "transport", "usb_jtag") == "usb_blaster2":
        usb = detect_usb_blaster2(busdev_num=busdev_num, ftdi_serial=ftdi_serial, usb_path=usb_path)
        devs = usb.get("devices") if isinstance(usb.get("devices"), list) else []
        target_devs = [d for d in devs if device_matches_profile(d, profile)]
        if is_passive:
            return _passive_scan_response(
                usb=usb,
                target_devs=target_devs,
                label=str(getattr(profile, "board_id", "usb_blaster2")),
                transport_note="Passive USB-Blaster II discovery only; jtagconfig/quartus_pgm skipped during recovery.",
            )
        # Active USB-Blaster II JTAG probing remains disabled until physical DE10 validation.
        jtag = {
            "detected": False,
            "manufacturer": "altera",
            "family": getattr(profile, "family", "cyclonev"),
            "fpga_model": None,
            "idcode": None,
            "irlength": None,
            "jtag_chain": [],
            "raw_output": "",
            "error": (
                f"Ambiguous USB-Blaster II scan matched {len(target_devs)} devices; pin by usb_path or serial"
                if len(target_devs) > 1
                else "DE10-Standard active jtagconfig/quartus_pgm probing pending physical validation"
            ),
        }
        return {
            "application": "FPGA Nexus Gateway Agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "gateway_status": "online",
            "usb": usb,
            "jtag": jtag,
            "hardware_status": "not_ready",
        }

    if profile is not None and getattr(profile, "transport", "usb_jtag") == "usb_spi":
        usb = detect_usb(busdev_num=busdev_num, ftdi_serial=ftdi_serial, usb_path=usb_path)
        devs = usb.get("devices") if isinstance(usb.get("devices"), list) else []
        target_devs = [d for d in devs if device_matches_profile(d, profile)]
        if is_passive:
            return _passive_scan_response(
                usb=usb,
                target_devs=target_devs,
                label=str(getattr(profile, "board_id", "usb_spi")),
                transport_note="Passive USB-SPI discovery only; iceprog/SPI probing skipped during recovery.",
            )
        iceprog_bin = find_iceprog_executable(getattr(profile, "programmer_executable", None))
        if len(target_devs) == 1 and iceprog_bin:
            jtag = {
                "detected": True,
                "manufacturer": getattr(profile, "manufacturer", "lattice"),
                "family": getattr(profile, "family", "iCE40UP"),
                "fpga_model": str(getattr(profile, "jtag_model", "iCE40UP5K")),
                "idcode": None,
                "irlength": None,
                "jtag_chain": [],
                "raw_output": (
                    "USB FTDI Dual_RS232-HS matched and iceprog available; "
                    "iCE40 SPI CRAM mode has no JTAG IDCODE and idle scans do not detach ftdi_sio."
                ),
                "error": None,
            }
        elif len(target_devs) > 1:
            jtag = {
                "detected": False,
                "manufacturer": None,
                "family": None,
                "fpga_model": None,
                "idcode": None,
                "raw_output": "",
                "error": f"Ambiguous USB-SPI scan matched {len(target_devs)} devices for '{profile.board_id}'",
            }
        elif not iceprog_bin:
            jtag = {
                "detected": False,
                "manufacturer": None,
                "family": None,
                "fpga_model": None,
                "idcode": None,
                "raw_output": "",
                "error": "iceprog executable not found",
            }
        else:
            jtag = {
                "detected": False,
                "manufacturer": None,
                "family": None,
                "fpga_model": None,
                "idcode": None,
                "raw_output": "",
                "error": f"No USB-SPI device matching profile '{profile.board_id}' detected",
            }
        return {
            "application": "FPGA Nexus Gateway Agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "gateway_status": "online",
            "usb": usb,
            "jtag": jtag,
            "hardware_status": "ready" if usb["detected"] and len(target_devs) == 1 and jtag["detected"] else "not_ready",
        }

    usb = detect_usb(busdev_num=busdev_num, ftdi_serial=ftdi_serial, usb_path=usb_path)
    devs = usb.get("devices") if isinstance(usb.get("devices"), list) else []
    target_devs = (
        [d for d in devs if device_matches_profile(d, profile)]
        if profile is not None
        else devs
    )
    warnings: List[str] = []
    if any(isinstance(d, dict) and d.get("shared_factory_serial") for d in devs):
        warnings.append(
            f"FTDI serial '{SHARED_TUL_FACTORY_SERIAL}' is a shared factory default; "
            "pin multi-board setups by physical USB path (usb_path / --busdev-num)."
        )
    if is_passive:
        return _passive_scan_response(
            usb=usb,
            target_devs=target_devs,
            label=str(getattr(profile, "board_id", "usb_jtag")) if profile is not None else "usb_jtag",
            transport_note="Passive USB-JTAG discovery only; openFPGALoader --detect skipped during recovery.",
            warnings=warnings or None,
        )
    jtag_busdev = busdev_num
    skip_jtag_reason: Optional[str] = None
    # Never fall back to an unscoped openFPGALoader --detect when a selector missed,
    # a profile has no matching USB device, or multiple devices match ambiguously.
    if usb_path and not jtag_busdev:
        if len(target_devs) == 1 and isinstance(target_devs[0], dict) and target_devs[0].get("busdev_num"):
            jtag_busdev = str(target_devs[0]["busdev_num"])
        elif len(target_devs) > 1:
            skip_jtag_reason = f"Ambiguous USB selector '{usb_path}' matched {len(target_devs)} devices"
        else:
            skip_jtag_reason = f"USB device for usb_path '{usb_path}' not detected"
    elif profile is not None and not jtag_busdev and not ftdi_serial:
        if len(target_devs) == 1 and isinstance(target_devs[0], dict) and target_devs[0].get("busdev_num"):
            jtag_busdev = str(target_devs[0]["busdev_num"])
        elif len(target_devs) > 1:
            skip_jtag_reason = f"Ambiguous USB scan matched {len(target_devs)} devices for '{profile.board_id}'"
        else:
            skip_jtag_reason = f"No USB device matching profile '{profile.board_id}' detected"
    elif not jtag_busdev and not ftdi_serial and len(target_devs) > 1:
        skip_jtag_reason = f"Ambiguous USB scan matched {len(target_devs)} devices without unique selector"

    if skip_jtag_reason is not None:
        jtag = {
            "detected": False,
            "manufacturer": None,
            "family": None,
            "fpga_model": None,
            "selector": {"busdev_num": jtag_busdev, "ftdi_serial": ftdi_serial} if (jtag_busdev or ftdi_serial) else None,
            "raw_output": "",
            "error": skip_jtag_reason,
        }
    else:
        jtag = detect_jtag(
            busdev_num=jtag_busdev,
            ftdi_serial=None if jtag_busdev else ftdi_serial,
            misc_devices=getattr(profile, "jtag_misc_devices", ()) if profile is not None else (),
        )

    out: Dict[str, object] = {
        "application": "FPGA Nexus Gateway Agent",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "gateway_status": "online",
        "usb": usb,
        "jtag": jtag,
        "hardware_status": (
            "ready" if usb["detected"] and jtag["detected"]
            else "not_ready"
        ),
    }
    if warnings:
        out["warnings"] = warnings
    return out


if __name__ == "__main__":
    print(json.dumps(scan_hardware(), indent=4))
