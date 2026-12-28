---
title: Possible Failures & Troubleshooting
subtitle: Failure Handling Flowchart, Diagnostic Playbook, and Real Errors Solved in This Project
label: Document 16 · Troubleshooting
doc_id: FNX-NA-16
version: 1.0
date: 2026-12-22
status: OPERATIONS PLAYBOOK
extra: Real Lessons=6+ Historical Bugs Captured; Primary Log=data/logs/programming.log; DB=data/gateway.db + data/server/central.db
summary: A practical desk-side troubleshooting guide covering every realistic failure from USB cables and udev permissions to corrupt bitstreams, SHA-256 mismatches, lock contention, Python venv traps, SSLSocket races, and rate limits — grounded in real issues already solved in FPGA Nexus.
highlights: Failure Flowchart|10_failure_handling|COMPLETE; Real Bugs Logged|6+ Historical|PASS; Lock Release Rule|Always in finally|PASS; Zero Guesswork|Exact Commands|PASS
---

# Fail-Safe Failure Handling Flowchart

[[DIAGRAM:10_failure_handling_flowchart|Figure 16.1 — Every failure path rejects early, unlinks temporary files, releases hardware locks, and writes an audit record.]]

# Symptom -> Cause -> Diagnosis -> Fix Table

| Symptom / Error | Likely Cause | Diagnostic Command | Fix |
|---|---|---|---|
| `ModuleNotFoundError: No module named 'cryptography'` | Using `~/opt/openxc7/venv/bin/python3` instead of system Python | `which python3` | Run server, gateway, tests & PDFs with **`/usr/bin/python3`**. |
| `lsusb` shows no `0403:6010` | Unplugged cable, charge-only cable, or unpowered board | `lsusb`, check board power LED | Re-seat data micro-USB cable in `PROG/UART` (J14), check `JP5` jumper. |
| `openFPGALoader: error opening device` / permission denied | User not in `plugdev` group or stale session after group add | `id`, `ls -l /lib/udev/rules.d/99-openfpgaloader.rules` | `sudo usermod -aG plugdev $USER`, log out/in (rule already installed on gateway). |
| `brltty` grabs FTDI serial | Ubuntu Braille daemon watches `0403:6010` | `systemctl status brltty` | Stop/disable `brltty` only if it interferes with the board port. |
| `openFPGALoader --version` errors | Flag does not exist in Ubuntu `0.12.0-1` | `dpkg -l openfpgaloader` | Use `dpkg -l openfpgaloader` (expected `0.12.0-1`). |
| `invalid_extension` / `bad_magic` / `fpga_part_mismatch` | Wrong file or wrong chip (not `xc7z020clg400-1`) | `/usr/bin/python3 -m gateway.agent validate --board pynq_z2 --bitstream <f>` | Rebuild `.bit` on Host PC for `xc7z020clg400-1`. |
| `sha256_mismatch` | Corrupted upload or wrong `X-Bitstream-SHA256` | `sha256sum <file.bit>` | Re-upload over HTTPS; check disk space and network stability. |
| `reservation_required` / `not_reservation_owner` | Trying to upload without reserving or board held by someone else | Check `Boards & Status` tab or `GET /api/v1/boards` | Reserve an `available` board first or wait for TTL expiry/release. |
| `board_busy` (`409` or `BoardBusyError`) | Another job holds `threading.Lock` or `data/locks/pynq_z2.lock` | `/usr/bin/python3 -m gateway.agent jobs list` | Wait for active job to finish; locks auto-free on completion/failure. |
| `project_board_mismatch` (`400`) | Linked project targets a different board than upload target | Check `Projects & Upload` table | Select matching project or `None`. |
| `429 rate_limited` on login/register | >10 login attempts/min (IP+user) or >30/min (IP) | Check `Retry-After` response header | Wait until the 60 s sliding window clears. |
| Job stays `queued` forever | Gateway agent offline or disconnected | Check `gateway_status` on server / agent logs | Start `/usr/bin/python3 -m gateway.agent run-agent ...`; queued job auto-dispatches on reconnect! |
| `Web Crypto SHA-256 unavailable` in browser | Website opened over plain `http://` on a non-localhost IP | Check browser URL bar | Always serve the web console over **`https://`** (or `http://127.0.0.1` for dev). |
| `programmed` yet LED0 does not blink | Wrong pin constraint, clock issue, or bad logic (loader exited `0`) | Check `nexus_blink.xdc` (`H16`, `R14`) & board power | `openFPGALoader` does not read back SRAM; debug HDL/simulation on Host PC! |
| `sudo dmesg` fails non-interactively | Ubuntu `kernel.dmesg_restrict` requires interactive password | Use `lsusb -t` & `ethtool -i` instead | Run `sudo dmesg \| tail -40` interactively in your own terminal if needed. |

# Real Bugs Already Caught & Fixed in Project History

- **NUL bytes in `openFPGALoader` stdout (M3/M5):** Stripped `\x00` inside `programmer.py` and `detector.py` so JSON and SQLite stay clean.
- **`.tmp` upload rejected by `.bit` validator (M7):** Changed server staging filename to `.{job_id}.uploading.bit` before atomic `replace()`.
- **Concurrent `ssl.SSLSocket` read/write race (M9):** Caused a 30 s live E2E timeout; eliminated permanently by single-thread socket ownership with `queue.Queue` outboxes (ADR-010).
- **Flaky `LIMIT 1` session-hash test (M8 audit):** Scoped query to `WHERE user_id = ?` in `tests/test_m8_auth_reservation.py`.
- **`upload-project` dropdown disconnect (M12 fix):** Wired `X-Project-Id` across `api.js`, `app.js`, `server/app.py`, `server/db.py`, and `index.html`.
- **Audit `?limit=` `ValueError` & brute force (Post-M14 hardening):** Wrapped `limit` parsing (`400 invalid_limit`), enabled `trusted_schema=OFF` + `secure_delete=ON`, and added `429` sliding-window limiters.
- **Wrong USB port (`480M` vs `5000M`, historical M15a):** `usb1-port14` had `peer=none`; moving to `usb2-port4` proved `5000M` (`3.20`) — documented honestly and now retired along with PYNQ Ethernet.

# Quick Health-Check Commands

```terminal:One-shot diagnostics checklist
# Check server health (if running on :8443)
curl -k https://127.0.0.1:8443/health

# Check listening port
ss -tlnp | grep 8443 || echo "server not listening"

# Inspect last 5 structured programming log entries
tail -n 5 /home/sahiln/fpga-nexus/data/logs/programming.log

# Inspect local gateway job status
/usr/bin/python3 -m gateway.agent jobs list --limit 10
```
