"""USB/FTDI and JTAG hardware detection with optional physical-path/serial selectors."""

from __future__ import annotations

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
SHARED_TUL_FACTORY_SERIAL = "1234-tul"

BUSDEV_RE = re.compile(r"^\d{1,3}:\d{1,3}$")
FTDI_SERIAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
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
) -> Dict[str, object]:
    sel_busdev = validate_busdev_num(busdev_num)
    sel_serial = validate_ftdi_serial(ftdi_serial)

    executable = shutil.which("openFPGALoader")
    if not executable:
        return {
            "detected": False,
            "error": "openFPGALoader not found",
        }

    cmd = [executable, "--detect"]
    if sel_busdev:
        cmd.extend(["--busdev-num", sel_busdev])
    elif sel_serial:
        cmd.extend(["--ftdi-serial", sel_serial])

    result = run_command(cmd)
    output = (result["stdout"] + "\n" + result["stderr"]).replace("\x00", "")

    model = re.search(r"model\s+(xc[0-9a-z]+)", output, re.I)
    family = re.search(r"family\s+([a-zA-Z0-9_-]+)", output, re.I)
    manufacturer = re.search(
        r"manufacturer\s+([a-zA-Z0-9_-]+)", output, re.I
    )

    detected = bool(model) and result["returncode"] == 0

    return {
        "detected": detected,
        "manufacturer": manufacturer.group(1) if manufacturer else None,
        "family": family.group(1) if family else None,
        "fpga_model": model.group(1) if model else None,
        "selector": {
            "busdev_num": sel_busdev,
            "ftdi_serial": sel_serial,
        }
        if (sel_busdev or sel_serial)
        else None,
        "raw_output": output.strip(),
        "error": result["stderr"].strip() if not detected else None,
    }


def scan_hardware(
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
    usb_path: Optional[str] = None,
) -> Dict[str, object]:
    usb = detect_usb(busdev_num=busdev_num, ftdi_serial=ftdi_serial, usb_path=usb_path)
    jtag_busdev = busdev_num
    # If caller pinned by physical usb_path, resolve its current BBB:DDD for openFPGALoader.
    if usb_path and not jtag_busdev and usb.get("detected"):
        devs = usb.get("devices") or []
        if isinstance(devs, list) and len(devs) == 1 and isinstance(devs[0], dict):
            jtag_busdev = devs[0].get("busdev_num")  # type: ignore[assignment]

    jtag = detect_jtag(busdev_num=jtag_busdev, ftdi_serial=None if jtag_busdev else ftdi_serial)

    warnings: List[str] = []
    devs = usb.get("devices") if isinstance(usb.get("devices"), list) else []
    if any(isinstance(d, dict) and d.get("shared_factory_serial") for d in devs):
        warnings.append(
            f"FTDI serial '{SHARED_TUL_FACTORY_SERIAL}' is a shared factory default; "
            "pin multi-board setups by physical USB path (usb_path / --busdev-num)."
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
