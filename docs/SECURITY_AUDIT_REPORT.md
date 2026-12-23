# FPGA Nexus — Comprehensive Cybersecurity Audit Report

**Audit Date:** 2026-12-23  
**Baseline Commit / Tag:** `1be5640` (`pre-security-audit-baseline`)  
**Scope:** `server/`, `common/`, `gateway/`, `host/`, `web/`, `deploy/` (full manual source-code audit + static pattern scans + runtime file permission inspection).  
**Important Note:** No live institutional network attacks or destructive tests were executed. All findings distinguish confirmed vulnerabilities, potential risks, false positives, and items requiring institutional IT approval.

---

## 1. Architecture & Attack Surface Summary

- **Network listeners:** `server/main.py` (`ThreadingHTTPServer` + TLS 1.2+ wrapping via `ssl.SSLContext`) serving HTTPS REST APIs, static UI (`web/`), and authenticated WebSocket hub (`/ws/gateway`).
- **Gateway agent:** Outbound-only `wss://` + `https://` client (`gateway/services/remote_client.py`); no inbound ports required. Executes `openFPGALoader`, `lsusb`, and `udevadm` via fixed argument lists with `shell=False`.
- **Auth & RBAC:** `scrypt` password hashing (`N=16384, r=8, p=1`), SHA-256-hashed 256-bit bearer tokens (`secrets.token_urlsafe(32)`), server-enforced `_require_user()` / `_require_admin()` / `_require_gateway()`.
- **Storage:** SQLite WAL databases (`data/server/central.db`, `data/gateway.db`), ephemeral job staging (`data/server/bitstreams/`), permanent project library (`data/server/project_artifacts/`).
- **Third-party runtime dependencies:** Core server/gateway/host run on **pure Python 3.12 stdlib**; only optional `--dev-self-signed` cert generation and cert-expiry inspection import system `cryptography` (`41.0.7` on Ubuntu 24.04). No `requirements.txt` / lockfile or npm packages exist.

---

## 2. Backdoor & Malicious Code Investigation Results

| Category | Result | Evidence |
|---|---|---|
| Hardcoded credentials / API keys / tokens | **Clean (0 hits)** | Static scan across `server/`, `common/`, `gateway/`, `host/`, `web/`, `deploy/` and `git log --all --stat -- "*.key" "*.pem" "*.token" "*.env"` found zero committed secrets. |
| Default / hidden admin accounts | **Clean** | `POST /api/v1/auth/register` hardcodes `role="user"`. Only explicit CLI `--create-admin` creates an admin (earlier accidental `admin_username` was manually created via CLI, subsequently suspended and demoted by `sahil`). |
| `eval` / `exec` / `compile` / `__import__` | **False positives only** | All 14 regex hits were `re.compile(...)` definitions. |
| `shell=True` / `os.system` / `os.popen` | **Clean (0 hits)** | Only 1 docstring comment in `common/bitstream.py`. |
| `pickle` / `marshal` / `shelve` / `yaml.load` | **Clean (0 hits)** | Pure JSON serialization used throughout. |
| `innerHTML` / `outerHTML` / `document.write` / `new Function` | **Clean (0 hits)** | All DOM updates use `textContent`, `createElement`, and `createElementNS`. |
| Base64 obfuscation | **False positives only** | Only `scrypt` salt/digest decoding in `common/security.py`. |
| Subprocess execution | **Legitimate (audited)** | Fixed executable vectors (`openFPGALoader`, `lsusb`, `udevadm`, `gateway.agent`) with `shell=False` and `start_new_session=True` process-group termination. |
| Outbound network connections | **Legitimate (audited)** | Only `common/ws.py`, `gateway/services/remote_client.py`, and `host/client.py` targeting explicitly configured server URLs. |
| Wildcard CORS / auto-start cron | **Clean (0 hits)** | Same-origin only; zero cron/autostart modifications installed. |
| Legacy dormant `ssh_sessions` table | **Low / Dormant** | Retained read-only per Step D approval; zero active routes reference it. |

---

## 3. Confirmed Findings (Prioritized)

| ID | Severity | Status | Component | Summary |
|---|---|---|---|---|
| **SEC-02** | **High** | **Fixed** | `server/app.py`, `server/db.py` | Gateway WS `job_result` handler did not allowlist `status` or `hardware_test_status`, and `update_job_from_gateway()` allowed terminal-to-terminal overwrites (e.g., overwriting a `cancelled` or `programmed` job). |
| **SEC-03** | **High** | **Fixed** | `server/app.py`, `gateway/services/remote_client.py` | `GET /api/v1/gateway/jobs/{id}/bitstream` lacked `bitstreams_dir` containment, symlink rejection, and security/no-store headers. Gateway `_download_bitstream()` used a prefix check instead of a strict regex, risking query/traversal coercion of `Authorization: Bearer <gateway_token>`. |
| **SEC-05** | **High** | **Fixed** | `server/db.py`, `server/app.py` | `upsert_board_status()` allowed any authenticated gateway to overwrite `boards.gateway_id` on conflict (cross-gateway board hijacking of an online gateway's board). WS handshake lacked `Sec-WebSocket-Version` and 16-byte base64 `Sec-WebSocket-Key` checks. |
| **SEC-01** | **Medium** | **Fixed** | `common/security.py` | `verify_password()` accepted unbounded `scrypt` `n`, `r`, `p` parameters from stored hash strings (CPU/RAM DoS risk if DB tampered). `generate_self_signed_tls_cert()` wrote private key with default umask before `chmod(0o600)`. |
| **SEC-04** | **Medium** | **Fixed** | `server/app.py`, `server/db.py`, `gateway/services/remote_client.py` | `SlidingWindowLimiter` had unbounded dict growth; upload/job endpoints lacked per-user rate limits; projects lacked per-project artifact count/size quotas; WS outboxes/intake queues were unbounded; `board_scan` could spawn unbounded threads; HTTP handler lacked `timeout = 30`. |
| **SEC-06** | **Medium** | **Fixed** | `server/db.py`, `server/app.py` | Non-existent username logins skipped `scrypt` (timing side-channel for username enumeration). Legacy `_handle_job_submit()` accepted `/` and `\` in `X-Filename` before stripping basename. |
| **SEC-07** | **Low–Med** | **Fixed** | `server/app.py`, `server/db.py` | `do_DELETE()` lacked null-byte check; non-integer `?limit=` on admin endpoints could raise uncaught `ValueError`; JSON body reader did not reject mismatched `Content-Type`; `Server:` header leaked Python version; `_csv_safe()` missed leading whitespace before formula characters (`"  =CMD()"`). |
| **SEC-08** | **Medium** | **Partially Fixed** | `data/`, Git tracking | Local SQLite DBs (`central.db`, `gateway.db`) and bitstream directories were `0644`/`0775` (world-readable). Code now enforces `0600` (DB) and `0700` (artifact dirs) on startup. **Remaining:** `data/gateway.db`, `data/server/central.db`, `data/logs/programming.log`, and `data/server/tls/server.crt` remain tracked in Git history (private keys/tokens are NOT tracked). |
| **SEC-09** | **Medium** | **Pending IT** | `data/server/tls/lan_dev.crt` | Self-signed LAN dev certificate expires `2027-01-21`. Requires Institutional/IT CA-issued certificate (or approved offline Private Root CA) for production. |
| **SEC-10** | **Low** | **Pending IT / Ops** | Host environment | No `requirements.txt`/lockfile exists; offline security linters (`bandit`, `semgrep`, `pip-audit`, `ruff`) are not installed; system `cryptography 41.0.7` / `urllib3 2.0.7` / `requests 2.31.0` are Ubuntu 24.04 distro-managed packages. |
| **SEC-11** | **Low** | **Architectural Note** | `web/static/js/api.js` | Bearer tokens live in `sessionStorage` rather than `HttpOnly; Secure; SameSite=Strict` cookies (trade-off: eliminates CSRF; mitigated against XSS by strict CSP `script-src 'self'` and zero `innerHTML`). |

---

## 4. Recommended Production Security Measures (Institutional IT / Ops)

1. Provision CA-issued TLS certificates (with confirmed FQDN/SAN IP) and rotate before expiry using `SIGHUP` reload.
2. Deploy under dedicated `fpga-nexus` non-root account using the hardened templates in `deploy/systemd/` (`LoadCredential=gateway_token`, `UMask=0027`, `ProtectSystem=strict`, `--strict-security`).
3. Untrack historical runtime artifacts (`data/*.db`, `data/logs/programming.log`) from Git in a planned maintenance commit while preserving backups.
4. Place a reverse proxy / WAF (e.g., nginx/Caddy) in front of port `8443` with connection limits, HTTP/2 hardening, and centralized log shipping if exposing beyond the lab LAN.
5. Schedule regular offline/CI scans (`bandit`, `pip-audit`, `semgrep`) and keep Ubuntu unattended security upgrades enabled.
6. Rotate `data/gateway.token` if any lab host changes ownership or personnel depart.
