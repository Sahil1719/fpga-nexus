# FPGA Nexus — Step E1 & E2 Completion Report

**Date:** 2026-12-22  
**Scope Executed:** **Stages E1 and E2 ONLY** (code, templates, docs, and automated tests). **Stages E3/E4/E5 NOT started.**  
**Rollback Checkpoints:** `post-step-d` (`ae24333`) and `pre-step-e-baseline` (`1351e50`) preserved intact.

---

## 1. Stage E1 — Runtime Config, `SIGTERM`, Token Handling, Retention & Templates

### Modified / Created
- `.gitignore`: Added `*.token`, `*.env`, `!*.env.example`.
- `common/security.py`: Added `redact_secret()`, `is_loopback_host()`, `load_secret_file()` (`0600`/`0400`/`0640`, rejects symlinks/world-readable/group-writable/empty/NUL), `write_secret_file()` (`O_EXCL`, `0600`), `check_private_key_permissions()` (metadata only — never reads key bytes), and `inspect_cert_expiry()` (public cert only).
- `gateway/config.py`: Added `boards_config_path` and `GatewayConfig.from_data_dir()` supporting `--data-dir` / `FPGA_NEXUS_DATA_DIR` while keeping default repo `data/` backward compatible.
- `gateway/agent.py`: Added `resolve_gateway_token()` precedence (`--token-file` → `$CREDENTIALS_DIRECTORY/gateway_token` → `FPGA_NEXUS_GATEWAY_TOKEN` → deprecated `--token` rejected under `--strict-security` → TTY `getpass`), secret redaction on errors, `--data-dir`, `--boards-config`, `list-usb`, and deterministic `SIGTERM`/`SIGINT` shutdown (`run_agent_loop`).
- `server/main.py`: Required `--token-out <PATH>` (`0600`, `O_EXCL`) for `--provision-gateway` (**never prints tokens to stdout/stderr**), added `--revoke-gateway`, retention CLI flags (`--bitstream-retention-hours 168`, `--bitstream-max-gib 2`, `--upload-temp-max-age-seconds 3600`), `--allow-insecure-http-dev` guard, private-key permission check, `<30 d` cert expiry warning, and graceful `SIGTERM`/`SIGINT` shutdown.
- `server/db.py`: Added additive `bitstream_purged_at` column migration (`PRAGMA table_info(remote_jobs)`), `_safe_unlink_bitstream()` (no symlinks, strict `bitstreams_dir` containment, `.bit` only), `cleanup_expired_bitstreams()` (active jobs & DB rows/SHA-256 preserved, LRU terminal quota, orphan `*.uploading.bit` cleanup), `bitstream_storage_stats()`, and `revoke_gateway()`.
- `server/app.py`: Hooked periodic retention sweep (`retention_sweep_interval_seconds=600`), returned **`410 Gone`** (`bitstream_expired`) for purged gateway downloads, added `bitstream_storage` to admin `GET /api/v1/gateways`, and sent `Strict-Transport-Security` when TLS is active.
- **Templates created (NOT installed):** `deploy/systemd/fpga-nexus-gateway.service`, `deploy/systemd/fpga-nexus-server.service` (both targeting `/opt/fpga-nexus`, `User=fpga-nexus`, `SupplementaryGroups=plugdev`, `LoadCredential=`, `ProtectSystem=strict`, `NoNewPrivileges=true`, zero `--token`), `deploy/systemd/README.md`, `deploy/env/gateway.env.example`, `deploy/boards.json.example`.

## 2. Stage E2 — Persistent USB Inventory & Production TLS Policy

### Modified / Created
- `gateway/hardware/inventory.py` (**NEW**): `BoardInstance`, `validate_usb_path()`, `default_board_inventory()` (preserves `pynq_z2`), `load_board_inventory()` (rejects duplicate `board_id`, duplicate `usb_path`, duplicate `ftdi_serial`, invalid regex, unknown `profile_id`).
- `gateway/services/board_manager.py`: Supports optional `board_inventory` (`pynq_z2_slot1`, `pynq_z2_slot2`), uses pinned `usb_path`/`ftdi_serial`, and **fails closed** with `ambiguous_usb_device` whenever `>1` matching USB device appears unpinned.
- `gateway/services/programmer.py`: Resolves `board_inventory` instances, propagates pinned `usb_path`, and **fails closed** with `ambiguous_usb_device` when unpinned and `>1` matching USB devices exist.
- `gateway/services/remote_client.py`: Refuses plain `ws://` targeting non-loopback hosts unless `allow_insecure_ws=True`, injects pinned `usb_path` into job `metadata`, and redacts `gateway_token` in failure messages.
- `server/db.py`: `_board_view()` supports multi-board instance IDs (matching `fpga_part` when `board_id != profile_id`).
- `docs/PRODUCTION_TLS_CA_PLAN.md` (**NEW**): Institutional/IT CA (primary) + Offline Private Root CA (fallback), SAN profile, CSR workflow, renewal, NTP, firewall rules.

## 3. Test & Live Verification Results

### Automated Regression Suite
Command: `/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v`  
Result: **`Ran 84 tests in 90.198s — OK`** *(69 existing + 15 new E1/E2 tests across 4 new modules).*

New test modules:
- `tests/test_step_e_runtime_config.py` (5 tests: `--data-dir`, backward-compat defaults, real subprocess `SIGTERM` exit `0`, `stop_event`, `systemd` unit static security lint)
- `tests/test_step_e_token_management.py` (5 tests: `0600`/`0400`/`0640` vs `0644`/`0660`/symlink/empty/NUL, precedence & `--strict-security`, `O_EXCL` `0600` write, `--provision-gateway` zero-print + `--revoke-gateway`, `redact_secret`)
- `tests/test_step_e_bitstream_retention.py` (2 tests: active-job protection + TTL + LRU quota + orphan temp + symlink/outside-dir escape + DB metadata preserved + `410 Gone`)
- `tests/test_step_e_usb_inventory_and_tls.py` (3 tests: `boards.json` validation & duplicates, two `1234-tul` boards unpinned fail-closed vs pinned across re-enumeration `001:040`/`001:041`, TLS non-loopback `ws://` refusal + key perm check + cert expiry + HSTS header)

Fixes applied during test run:
- Placed `bit_def` inside `cfg_def.jobs_dir` in `test_step_e_usb_inventory_and_tls.py` (path containment rightly blocked `self.root/jobs`).
- Replaced fixed `time.sleep(0.15)` in `test_m6_gateway_server.py:137` with a bounded `2.0 s` poll for disconnect propagation.

### Live Non-Destructive Checks
- `gateway.agent list-usb`: `detected: true`, `busdev_num: "001:037"` *(shifted again from `001:035` → `001:036` → `001:037`!)*, **`usb_path: "pci-0000:00:14.0-usb-0:10"`** (stable!), `ftdi_serial: "1234-tul"`, `shared_factory_serial: true`.
- `server.main --host 10.240.158.21 --port 9999`: exited `RC=2` refusing plain HTTP on non-loopback IP.
- Token print grep across `server/` and `gateway/`: **zero** raw token `print()` statements.
- Preservation check: `data/` and `docs/milestone-reports/` untouched; `enp1s0` (`10.240.158.21/23`) and `net.ipv4.ip_forward = 0` untouched; no `sudo`, no `fpga-nexus` user created, no `systemd` units installed, no production TLS keys read or generated.

## 4. Remaining Limitations (For Future Stage E3+ Approval)

- `systemd` units are templates only (not validated via `systemd-analyze verify` against live `/opt/fpga-nexus` and user `fpga-nexus` yet).
- Institutional/IT CA certificates are not yet requested or deployed; existing dev cert (`data/server/tls/server.crt`) expires `Jan 18 12:52:09 2027 GMT`.
- Live two-physical-PYNQ-Z2 hub test has not been run yet (only 1 PYNQ-Z2 available; 2-board behavior verified via mocked scanner tests).
- `server/main.py` TLS hot-reload (`SIGHUP`) is not implemented yet (rotation uses `systemctl restart`).
- `FPGA_NEXUS_MAIN_ARCHITECTURE/` PDFs will be synchronized in Stage E4 alongside final Step E completion.
- Optional NetworkManager cleanup (`fpga-nexus-boards`) remains untouched.
