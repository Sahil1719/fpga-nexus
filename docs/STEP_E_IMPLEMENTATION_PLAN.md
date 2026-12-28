# FPGA Nexus — Step E Implementation Plan (Gateway Production Hardening)

**Date:** 2026-12-22  
**Status:** **PLANNING ONLY — AWAITING EXPLICIT REVIEW & APPROVAL (NO IMPLEMENTATION STARTED)**  
**Baseline Checkpoint:** Git tag `post-step-d` (`ae24333`); prior tags `pre-step-d-baseline`, `post-step-c`, `pre-step-b-baseline`.  
**Test Baseline:** 69 / 69 automated tests PASS under `/usr/bin/python3` (`3.12.3`) + live post-Step-D TLS+WSS+PYNQ-Z2 E2E PASS (`5929.36 ms`, `rc=0`).

---

## Verified Environment & Constraints

- **OS / Init:** Ubuntu `24.04.5 LTS`, **`systemd 255` (`255.4-1ubuntu8.19`)** with AppArmor + Seccomp enabled; no `/etc/systemd/system/fpga-nexus*` units and no `fpga-nexus` system user exist yet.
- **USB Access:** `/lib/udev/rules.d/99-openfpgaloader.rules:14` grants `MODE="664", GROUP="plugdev", TAG+="uaccess"` for `0403:6010` (already verified non-root without `sudo`).
- **Existing Dev Cert (Public Metadata Only):** `data/server/tls/server.crt` is self-signed `O=FPGA Nexus Local Dev, CN=127.0.0.1`, SAN `DNS:localhost, IP Address:127.0.0.1`, expires **`Jan 18 12:52:09 2027 GMT`**. Private key `server.key` was **not** read.
- **Server Bitstreams Dir:** `data/server/bitstreams/` currently empty (`4.0K`; `data/` total `172K`).
- **Hard Restrictions Honored:** No NetworkManager/Ethernet changes (`enp1s0`, `fpga-nexus-boards`, `ip_forward=0` untouched), no historical data/PDF deletion, no changes to the working USB-JTAG flow, no token/key exposure, no unapproved CA/cert deployment.

---

## Component 1: `systemd` Service, Non-Root Account, Permissions & Lifecycle

### Current Implementation
- `gateway/agent.py:163–195` (`cmd_run_agent`) and `server/main.py` run **manually in the foreground** under the interactive user (`sahiln`).
- `GatewayConfig` (`gateway/config.py:18–23`) hardcodes `REPO_ROOT / "data"` for jobs, locks, logs, and `gateway.db`.
- `cmd_run_agent()` and `server/main.py` catch `KeyboardInterrupt` (`SIGINT`) only — **not `SIGTERM`**.
- `systemctl` has zero `fpga-nexus*` unit files; user `fpga-nexus` does not exist.

### Missing Functionality
- Dedicated unprivileged system account (`fpga-nexus`, `--system --no-create-home --shell /usr/sbin/nologin`, supplementary group `plugdev` — **never** `sudo` or `root`).
- `--data-dir` / `FPGA_NEXUS_DATA_DIR` support in `GatewayConfig` + `gateway/agent.py` so runtime state lives in `/var/lib/fpga-nexus/` while the application code stays read-only (`ProtectSystem=strict`).
- Clean `SIGTERM` + `SIGINT` shutdown handler (`threading.Event`) in both `gateway/agent.py` and `server/main.py` so SQLite WAL flushes cleanly during `systemctl stop` / `restart`.
- Hardened unit templates under `deploy/systemd/` (NOT installed until approved):
  - `fpga-nexus-gateway.service`: `User=fpga-nexus`, `Group=fpga-nexus`, `SupplementaryGroups=plugdev`, `ExecStart=/usr/bin/python3 -m gateway.agent run-agent ...`, `Restart=on-failure`, `RestartSec=5s`, `TimeoutStopSec=30s`, `NoNewPrivileges=true`, `ProtectSystem=strict`, `ProtectHome=true`, `PrivateTmp=true`, `ReadWritePaths=/var/lib/fpga-nexus`, `UMask=0027`, `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6`, `LockPersonality=true`, `MemoryMax=512M`, `CPUQuota=100%`, `EnvironmentFile=/etc/fpga-nexus/gateway.env` (`0640 root:fpga-nexus`).
  - Optional `fpga-nexus-server.service` template for the central server machine (`ReadWritePaths=/var/lib/fpga-nexus-server`, `LoadCredential=` or `0640` TLS key group-read, `Restart=on-failure`).
- Directory permissions spec:
  - Code tree (e.g., `/opt/fpga-nexus` or read-only checkout): `0755 root:root` (files `0644`).
  - `/etc/fpga-nexus/`: `0750 root:fpga-nexus` (config/token/env `0640 root:fpga-nexus` or `0600 fpga-nexus:fpga-nexus`).
  - `/var/lib/fpga-nexus/`: `0750 fpga-nexus:fpga-nexus` (`jobs/`, `locks/`, `logs/`, `gateway.db`).
  - Optional `udev` check ensuring `fpga-nexus` accesses `0403:6010` without `uaccess` (since non-login services rely on `GROUP="plugdev"`, `MODE="664"` — already present in `99-openfpgaloader.rules:14`!).

### Files to Modify / Create
- **Modify:** `gateway/config.py` (add `from_env_or_dir(data_dir)` helper), `gateway/agent.py` (`--data-dir`, `SIGTERM` handler).
- **Modify (minimal):** `server/main.py` (`SIGTERM` graceful shutdown).
- **Create (templates only, no auto-install):** `deploy/systemd/fpga-nexus-gateway.service`, `deploy/systemd/fpga-nexus-server.service`, `deploy/systemd/README.md`, `deploy/env/gateway.env.example`.
- **Create (tests):** `tests/test_step_e_runtime_config.py` (`--data-dir`, `SIGTERM` shutdown, unit-file static security lint checks).

### Security Risks & Mitigations
- *Risk:* Service failing to open `/dev/bus/usb/*` because non-login services do not receive `logind` `uaccess` ACLs. **Mitigation:** `SupplementaryGroups=plugdev` matches `GROUP="plugdev"` in `99-openfpgaloader.rules:14`; verify live with `sudo -u fpga-nexus openFPGALoader --detect`.
- *Risk:* Placing code under `/home/sahiln/` conflicts with `ProtectHome=true`. **Mitigation:** Deploy code to `/opt/fpga-nexus` in production (or document `ProtectHome=read-only` override for local testing).
- *Risk:* Active 6 s SRAM write interrupted by `systemctl stop`. **Mitigation:** `TimeoutStopSec=30s` + draining active executor before closing DB.
- *Risk:* Journal log spam/leakage. **Mitigation:** Never log bearer tokens or raw private keys; route structured JSONL audit logs cleanly.

### Dependencies
- User-run `sudo` approval for creating user `fpga-nexus`, `/etc/fpga-nexus`, `/var/lib/fpga-nexus`, and installing/enabling systemd units.
- Depends on **Component 2** (`--token-file` / env var) so unit `ExecStart` never contains `--token`.

### Testing Strategy
- Unit tests: `--data-dir` isolation, `SIGTERM` clean exit (code `0`, WAL closed), unit file lint (`User=fpga-nexus`, `NoNewPrivileges=true`, no `--token`).
- Integration (post-approval): `systemd-analyze verify`, `systemctl start/restart/stop`, `kill -9` auto-restart verification, reboot persistence, non-root `openFPGALoader --detect` under `fpga-nexus`.

### Rollback Strategy
- `sudo systemctl disable --now fpga-nexus-gateway` + remove `/etc/systemd/system/fpga-nexus-gateway.service` + `sudo systemctl daemon-reload` + `git revert`. Existing `data/` and interactive CLI remain untouched.

---

## Component 2: Secure Gateway Token Management

### Current Implementation
- `server/db.py` hashes gateway tokens with SHA-256 (`hash_token()`); raw tokens are never stored in DB.
- **Gap:** `gateway/agent.py:255` requires `--token <VALUE>` on the command line — **exposing the secret in `ps -ef` and `/proc/<pid>/cmdline`**.
- `server/main.py:28–33` prints provisioned tokens directly to stdout (risky if invoked inside automated logs/journals).
- `gateway/services/remote_client.py` keeps `self.gateway_token` in memory (good) and uses constant-time checks on server side via SHA-256 hash lookup.

### Missing Functionality
- Secret resolution precedence in `gateway/agent.py:run-agent`:
  1. `--token-file <PATH>` (rejects world-readable/group-writable permissions `mode & 0o077 != 0`, strips trailing newline, rejects empty/whitespace/oversized `>4096 B` files).
  2. Environment variable `FPGA_NEXUS_GATEWAY_TOKEN` (populated via `systemd` `EnvironmentFile=/etc/fpga-nexus/gateway.env` `0640` or `LoadCredential=gateway_token:/etc/fpga-nexus/gateway.token`).
  3. Interactive fallback prompt via `getpass.getpass()` only if `sys.stdin.isatty()`.
  4. Deprecate `--token` with a loud stderr warning (or reject `--token` when `--strict-security` is set; keep backward compatibility only for manual dev tests if desired, **never** in systemd units).
- In `server/main.py`: add `--token-out <PATH>` (writes with `os.open(..., O_WRONLY | O_CREAT | O_EXCL, 0o600)` so provisioned tokens never hit terminal history or journald logs!).
- **Zero-downtime token rotation procedure** (documented in `deploy/`): optional secondary token column or brief overlap, or re-provision + `systemctl reload/restart` during maintenance window; add `--revoke-gateway <ID>` admin CLI helper.
- Ensure exception messages, `audit_log`, `programming.log`, and `print()` statements never echo the raw token.

### Files to Modify / Create
- **Modify:** `gateway/agent.py` (add `--token-file`, env-var loader, permission check, `--token` deprecation warning).
- **Modify:** `server/main.py` (add `--token-out` `0600` exclusive write + optional `--revoke-gateway`).
- **Create:** `deploy/env/gateway.token.example` (placeholder instructions only — NO real secret!).
- **Create (tests):** `tests/test_step_e_token_management.py` (perm rejection `0644`, empty file, `--token-file` read, env-var precedence, `--token-out` `0600` mode + refuse overwrite, non-leak in logs).

### Security Risks & Mitigations
- *Risk:* `0644` token file readable by any local user. **Mitigation:** Refuse startup if `(st.st_mode & 0o007) != 0` or group-writable (`0o020`); accept `0600` (owned by `fpga-nexus`) or `0640` (`root:fpga-nexus`).
- *Risk:* Accidental commit of real token files. **Mitigation:** Add `/etc/fpga-nexus/` guidance + `.gitignore` rules for `*.token`, `*.env` (except `*.example`).
- *Risk:* Token passed in environment visible via `/proc/<pid>/environ` to same user/root. **Mitigation:** Prefer `systemd` `LoadCredential=gateway_token:...` (`$CREDENTIALS_DIRECTORY/gateway_token` read-only `0400` in tmpfs) or `--token-file` (`0600`).

### Dependencies
- Coordinates with Component 1 (`systemd` `LoadCredential=` / `EnvironmentFile=`).
- Does **not** break existing Python constructor `GatewayRemoteClient(..., gateway_token=...)` used by tests.

### Testing Strategy
- Automated tests covering `0600` pass, `0644` fail, `0660` fail, missing file fail, env var pass, `--token-out` mode `0600` + overwrite refusal, and live WSS handshake with `--token-file`.

### Rollback Strategy
- Revert CLI helper commit (`git revert`); keep existing `gateways.token_hash` DB schema untouched.

---

## Component 3: Production TLS Architecture (Separate-Machine CA Certificates)

### Current Implementation
- `common/security.py:80–130` generates **local self-signed certs** only (`valid_days=30`, CN/SAN `127.0.0.1` + `localhost`).
- `server/app.py:124–129` enforces `TLSv1_2` minimum (`ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)`), loads `--tls-cert` + `--tls-key`.
- `gateway/services/remote_client.py:72–76` enforces `TLSv1_2` minimum, verifies server cert against `--ca-cert` (or system CA store if `None`) with hostname verification enabled by `ssl.create_default_context()`.
- **Gaps:**
  - `server/main.py` allows launching plain `http://` if neither `--tls-cert` nor `--dev-self-signed` is passed!
  - `gateway/services/remote_client.py` allows plain `ws://` for remote non-loopback hostnames without failing closed!
  - No certificate expiry warning or SIGHUP/hot-reload check.
  - No deployment guide for **separate-machine CA-issued certificates** (e.g., IIT Dharwad institutional CA, internal private Root CA via OpenSSL/step-ca, or Let's Encrypt DNS-01/HTTP-01).
  - No HSTS header (`Strict-Transport-Security`) when TLS is active, and no `tls_cert`/`tls_key` startup permission check.

### Missing Functionality (Design Only — NO Certs Generated or Deployed Yet)
- **Target Topology (Separate Machines):**
  - Users (Browser) ──`HTTPS (TLS 1.2+/1.3)`──▶ Central Server (`fpga-nexus.<domain>:8443` or `:443` behind nginx/caddy optional reverse proxy)
  - Lab Gateway PC (HP 280 Pro G4) ──outbound `WSS` + `HTTPS`──▶ Central Server (verifies server cert against approved CA bundle in `/etc/fpga-nexus/ca.crt`, validates DNS/IP SAN!)
  - *(No inbound ports needed on the Gateway PC; zero TLS needed on USB-JTAG cable.)*
- **CA Option Matrix (Decision Required Before Deployment):**
  - *Option A (Recommended for campus LAN):* Institutional / IT-issued X.509 cert for server FQDN.
  - *Option B (Recommended if IT CA unavailable):* Offline private Root CA (root key kept **offline**, never on server!) signing a 365-day server leaf cert with exact `DNS:` / `IP:` SANs; Root CA public cert distributed to gateway `/etc/fpga-nexus/ca.crt` and users.
  - *Option C (Public domain):* ACME / Let's Encrypt automated renewal.
- **Code Hardening (once approved):**
  - Refuse plain `http://` bind on non-loopback IP in `server/main.py` unless explicit `--allow-insecure-http-dev` flag is set.
  - Refuse plain `ws://` target on non-loopback host in `GatewayRemoteClient.__init__()` unless explicit `allow_insecure_ws=True` is passed (dev tests).
  - Emit startup warning when server cert expires in `< 30` days (parse public cert via `cryptography.x509`; never touch/log private key).
  - Check `server.key` permissions (`0600` or `0640`, not world-readable) before starting server.
  - Add `Strict-Transport-Security: max-age=31536000; includeSubDomains` header when `tls_cert` is active on `NexusServer`.
  - Document `TLS 1.2+` (preferring `1.3`), strong cipher suites, firewall allowlist (only TCP `443`/`8443` inbound on server; outbound TCP `443`/`8443` on gateway), and optional future mTLS phase.

### Files to Modify / Create
- **Modify:** `server/main.py` (refuse non-loopback HTTP without explicit dev flag, key permission check, cert expiry warning).
- **Modify:** `server/app.py` (add HSTS header when TLS enabled; record `self.tls_enabled = bool(tls_cert and tls_key)`).
- **Modify:** `gateway/services/remote_client.py` (refuse non-loopback `ws://` without explicit dev flag).
- **Create:** `docs/PRODUCTION_TLS_CA_PLAN.md` (CA approval sheet, SAN template, CSR workflow, renewal checklist, zero private keys).
- **Create (tests):** `tests/test_step_e_tls_policy.py` (reject non-loopback `ws://`, reject expired/wrong-SAN cert, verify HSTS header on TLS, verify key permission warning/error).

### Security Risks & Mitigations
- *Risk:* Self-signed certs copied manually leading to MITM or expired outages (current dev cert expires **2027-01-18**). **Mitigation:** Require CA-signed cert + SAN match + expiry check warning (`<30 d`) + documented renewal runbook.
- *Risk:* Storing Root CA private key on the server PC. **Mitigation:** Keep Root CA key strictly offline; only the leaf `server.key` (`0600`) lives on the server.
- *Risk:* Gateway losing DNS/time sync causing spurious TLS errors. **Mitigation:** Ensure `systemd-timesyncd` NTP active on both machines; monitor certificate dates.

### Dependencies
- Requires **user/IT approval** on server FQDN/IP, chosen CA option (A/B/C), and separate server machine availability.

### Testing Strategy
- Unit tests with ephemeral temp private CA (`cryptography.x509`): valid CA leaf accepted, self-signed untrusted rejected, wrong-SAN hostname rejected, expired cert rejected, non-loopback `ws://` refused, HSTS header verified.
- Post-deployment check: `openssl s_client -connect <fqdn>:<port> -CAfile ca.crt -verify_hostname <fqdn>` + live gateway WSS connect from separate PC.

### Rollback Strategy
- Keep previous cert/key pair in timestamped `0700` backup dir during rotation; revert to prior `server.crt`/`server.key` + `systemctl restart` if new cert fails handshake.

---

## Component 4: Server-Side Bitstream Retention & Safe Artifact Lifecycle

### Current Implementation
- Gateway side already cleans up `data/jobs/{job_id}.bit` after completion (`cleanup_job_artifacts=True` in `gateway/config.py:33`, implemented in Step B).
- **Gap:** Central server `server/app.py:_handle_job_submit()` writes `{job_id}.bit` (~4 MB each for XC7Z020) into `data/server/bitstreams/`, and `NexusServer._sweep_loop()` **never deletes them**. Interrupted `.{job_id}.uploading.bit` temp files can also linger after hard crashes.

### Missing Functionality
- Configurable retention policy on `CentralStore` / `server/main.py`:
  - `--bitstream-retention-hours` (default `168` = 7 days for terminal jobs; `0` disables TTL deletion if lab wants indefinite archive)
  - `--bitstream-max-bytes` (default `2 GiB` LRU disk quota for terminal artifacts)
  - `--upload-temp-max-age-seconds` (default `3600` = 1 h for orphaned `*.uploading.bit` files)
- **Strict safety invariants:**
  1. **NEVER** delete a bitstream belonging to a job in `queued`, `dispatched`, `validating`, or `programming`.
  2. **NEVER** delete a file outside `self.bitstreams_dir` (verify `resolved.relative_to(bitstreams_dir)` + regular file + `.bit` suffix — anti-traversal!).
  3. **NEVER** delete `remote_jobs` DB row, `job_events`, `sha256`, `size_bytes`, `filename`, or `audit_log` — only unlink the binary file and set additive column `bitstream_purged_at` (ISO UTC timestamp) via safe `PRAGMA table_info(remote_jobs)` migration!
  4. When quota is exceeded, prune **oldest finished terminal jobs first** (`ORDER BY finished_at ASC`) while leaving active jobs untouched.
  5. Update `GET /api/v1/gateway/jobs/{id}/bitstream` to return **`410 Gone`** (`bitstream_expired`) if `bitstream_purged_at` is set or file was pruned.
  6. Hook `cleanup_expired_bitstreams()` into `NexusServer._sweep_loop()` (rate-limited, e.g., every 10 min rather than every 30 s) + expose safe disk usage stats (`bitstream_count`, `bitstream_bytes`) in admin `GET /api/v1/gateways` or `/health` (admin-gated).

### Files to Modify / Create
- **Modify:** `server/db.py` (additive `bitstream_purged_at` column via `PRAGMA table_info`, `cleanup_expired_bitstreams()`, `bitstream_storage_stats()`, audit event `bitstream_purged`).
- **Modify:** `server/app.py` (hook periodic cleanup in `_sweep_loop()`, return `410 Gone` for purged bitstreams, include `bitstream_purged_at` in `_job_dict()`).
- **Modify:** `server/main.py` (CLI flags `--bitstream-retention-hours`, `--bitstream-max-gib`).
- **Create (tests):** `tests/test_step_e_bitstream_retention.py` (active job protected, TTL purge removes file & keeps DB/SHA-256 metadata, quota LRU purge, stale `.uploading.bit` cleanup, symlink/outside-dir escape blocked, `410 Gone` download response).

### Security Risks & Mitigations
- *Risk:* Disk exhaustion DoS via repeated 4–64 MB uploads. **Mitigation:** Enforced disk quota cap (`--bitstream-max-bytes`) + per-job size cap (`64 MiB` existing) + rate limiting on uploads (optional future follow-up).
- *Risk:* Deleting an un-dispatched queued job's bitstream when gateway is offline > 7 days. **Mitigation:** Query filters strictly `WHERE status IN ('programmed', 'failed', 'cancelled') AND bitstream_purged_at IS NULL`.
- *Risk:* Symlink planted inside `bitstreams_dir`. **Mitigation:** Check `not p.is_symlink()` and `p.resolve().relative_to(root_res)` before `unlink()`.

### Dependencies
- None (pure Python stdlib + existing SQLite WAL DB and `_sweep_loop`).

### Testing Strategy
- Unit tests using `tempfile.TemporaryDirectory()` (never touching `data/server/bitstreams/`): active job preserved, expired terminal pruned, quota pruning order, orphan `.uploading.bit` pruned, outside-directory path rejected, `410 Gone` verified.

### Rollback Strategy
- Set `--bitstream-retention-hours 0` to disable purging immediately without code rollback; `bitstream_purged_at` column is nullable/additive so older binaries ignore it cleanly.

---

## Component 5: Persistent USB Physical-Path Identification (Multi-Board Shared `1234-tul`)

### Current Implementation
- Live hardware verified on 2026-12-22:
  - PYNQ-Z2 FTDI serial is **`ID_SERIAL_SHORT=1234-tul`** (`shared_factory_serial=True`) — shared across TUL boards!
  - `busdev_num` shifted from `001:035` to `001:036` across USB re-enumeration.
  - **`usb_path` (`pci-0000:00:14.0-usb-0:10`) stayed rock-solid!**
- `gateway/hardware/detector.py` and `gateway/services/programmer.py` already accept `usb_path` / `busdev_num` / `ftdi_serial` selectors (Step B).
- **Gaps:**
  - `common/boards.py` models board *types* (`pynq_z2`), not physical lab *instances* (`pynq_z2_slot1`, `pynq_z2_slot2`).
  - `BoardManager._sync_profiles()` (`gateway/services/board_manager.py:109`) only seeds `SUPPORTED_BOARDS` keys — no `--boards-config` JSON binding file!
  - `GatewayRemoteClient` and `cmd_run_agent()` do not pass per-board `usb_path` into `refresh_hardware()` or `submit_job()` metadata.
  - If **two** `0403:6010` devices sharing `1234-tul` are attached without pinned `usb_path`, current code picks `matching_devices[0]` instead of **failing closed** with `ambiguous_usb_device`!
  - `server/db.py` `upsert_board_status()` uses `board_id` as PK, which already supports multiple instance IDs (`pynq_z2_slot1`, `pynq_z2_slot2`) cleanly — only `common/boards.py` `get_board_profile()` lookup needs a `profile_id` indirection!

### Missing Functionality
- Optional gateway instance configuration file (`--boards-config /etc/fpga-nexus/boards.json`):
  ```json
  {
    "boards": [
      {
        "board_id": "pynq_z2",
        "profile_id": "pynq_z2",
        "display_name": "PYNQ-Z2 Lab Slot 1",
        "usb_path": "pci-0000:00:14.0-usb-0:10",
        "ftdi_serial": null
      }
    ]
  }
  ```
- Strict validation schema (`gateway/config.py` / new small `gateway/hardware/inventory.py` helper):
  - `board_id` matches `SAFE_BOARD_ID_RE`, unique across file.
  - `profile_id` exists and is enabled in `SUPPORTED_BOARDS`.
  - `usb_path` matches strict PCI/USB sysfs regex (`^pci-[0-9a-fA-F:.]+-usb-[0-9.:-]+$`) — zero injection!
  - Reject duplicate `usb_path` bindings across two `board_id` entries.
- **Ambiguity fail-closed guard:**
  - In `detector.py` / `board_manager.py` / `programmer.py`: if `len(matching_devices) > 1` and neither `usb_path`, `busdev_num`, nor unique `ftdi_serial` resolves to **exactly 1** device, return **`ambiguous_usb_device`** (`operational_status='offline'` / `'fault'` on scan, job rejected cleanly) rather than risking programming the wrong student's board!
- Propagate pinned `usb_path` automatically from instance inventory into:
  - `BoardManager.refresh_hardware(board_id)`
  - `GatewayRemoteClient._intake_job()` (`metadata["usb_path"]` so `FPGAProgrammer.program()` resolves current `busdev_num` under the board lock right before invoking `openFPGALoader --busdev-num <BBB:DDD>`!)
  - `usb_identity` reported to central server (`usb_path`, current `busdev_num`, `ftdi_serial`, `shared_factory_serial`).
- Optional CLI helper: `/usr/bin/python3 -m gateway.agent list-usb` printing connected `0403:6010` devices with their exact `usb_path`, `busdev_num`, and `shared_factory_serial` flag so lab admins copy-paste exact port paths into `boards.json`.
- Zero-change backward compatibility: when `--boards-config` is omitted, default single-board `pynq_z2` profile behaves identically to today (still failing closed if 2+ identical boards appear unpinned!).

### Files to Modify / Create
- **Create:** `gateway/hardware/inventory.py` (`BoardInstance`, `load_board_inventory()`, strict schema & duplicate check), `deploy/boards.json.example`.
- **Modify:** `gateway/config.py` (optional `boards_config_path`), `gateway/agent.py` (`--boards-config`, `list-usb` command).
- **Modify:** `gateway/hardware/detector.py` (surface exact ambiguity count; handle `usb_path` resolution strictly).
- **Modify:** `gateway/services/board_manager.py` (accept optional `board_inventory`, bind `profile_id` + `usb_path`, reject `ambiguous_usb_device`).
- **Modify:** `gateway/services/programmer.py` (accept optional `board_profile` / resolve `profile_id`, fail closed on `ambiguous_usb_device` when unpinned and `>1` matching devices).
- **Modify:** `gateway/services/remote_client.py` (inject pinned `usb_path` from inventory into `job_manager.submit_job()` metadata).
- **Modify (minimal):** `server/db.py` (`_board_view` checks optional `profile_id` fallback if instance `board_id != profile_id`, defaulting cleanly to `pynq_z2`!).
- **Create (tests):** `tests/test_step_e_usb_inventory.py` (valid 2-board `boards.json`, duplicate `usb_path` rejected, invalid regex rejected, two `1234-tul` boards unpinned → `ambiguous_usb_device`, two `1234-tul` boards pinned by `usb_path` → exact separate `--busdev-num` selection, re-enumeration `001:035 → 001:036` keeps same `usb_path` binding).

### Security Risks & Mitigations
- *Risk:* Flashing Student A's bitstream onto Student B's board after USB hub re-enumeration or reboot. **Mitigation:** `usb_path` resolved to current `busdev_num` *inside* `acquire_board_lock()` right before `openFPGALoader`; fail closed on ambiguity (`>1` matches).
- *Risk:* Moving a cable to a different hub port leaves `board_id` offline. **Mitigation:** Explicit `usb_path_not_found` error in `board_status` instead of silently grabbing another board; `gateway.agent list-usb` speeds diagnosis.

### Dependencies
- Zero hardware modifications required today for 1 board; a powered USB hub + physical port labeling are recommended when adding a 2nd PYNQ-Z2.

### Testing Strategy
- Automated mocked tests covering all multi-board ambiguity and re-enumeration cases.
- Live single-board test: verify `gateway.agent list-usb` reports `pci-0000:00:14.0-usb-0:10`, pin in temp `boards.json`, unplug/replug same port (new `busdev_num`), verify `board-status --refresh` and `nexus_blink.bit` SRAM load succeed automatically!

### Rollback Strategy
- Remove `--boards-config` flag (reverts to default single-board `pynq_z2` mode) and/or `git revert` Step E commits.

---

## Recommended Staged Execution Order (After Approval)

1. **Tag checkpoint:** `git tag pre-step-e-baseline`.
2. **Stage E1 (Pure-code, zero root needed):** Component 2 (`--token-file` / env / `--token-out`) + Component 4 (server bitstream retention + `410 Gone`) + Component 1 code-side (`--data-dir` + `SIGTERM` handlers) → full test suite PASS.
3. **Stage E2 (Pure-code, zero root needed):** Component 5 (`boards.json` inventory + `ambiguous_usb_device` fail-closed + `list-usb`) + Component 3 code-side policy (`ws://` guard, non-loopback HTTP guard, cert expiry warning, HSTS, `docs/PRODUCTION_TLS_CA_PLAN.md`) → full test suite PASS + live single-board re-enumeration check.
4. **Stage E3 (Requires explicit admin/IT approval & `sudo`):** Install `deploy/systemd/*.service`, create `fpga-nexus` user (`plugdev`), provision `/etc/fpga-nexus/`, deploy approved CA-issued TLS certificates on separate server machine, verify `systemd` restart/reboot resilience.
5. **Stage E4 (Documentation & Sign-off):** Update `docs/PROJECT_STATUS.md`, `docs/ARCHITECTURE_DECISIONS.md` (ADR-019+), `FPGA_NEXUS_MAIN_ARCHITECTURE/` PDFs, and write `docs/STEP_E_COMPLETION_REPORT.md`.

## Decisions Needed Before Starting Implementation

1. **Approve Stage E1 & E2** (code-only, zero `sudo`, zero OS/network changes, zero production certs deployed)?
2. **CA Strategy (Component 3):** Which option do you want documented as primary for separate-machine deployment — **(A)** institutional/IT CA, **(B)** offline private Root CA, or **(C)** Let's Encrypt?
3. **Retention Defaults (Component 4):** Confirm defaults — `168 h` (7 days) TTL for terminal `.bit` files, `2 GiB` terminal disk cap, `1 h` temp `.uploading.bit` cleanup?
4. **Install Path (Component 1):** Keep `/opt/fpga-nexus` as the target production code location in the `systemd` unit templates?
5. **Board Naming (Component 5):** Keep single-board default `pynq_z2` with optional `boards.json` for `pynq_z2_slot1`, `pynq_z2_slot2`, etc.?
