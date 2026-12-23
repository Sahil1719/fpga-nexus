---
title: Security & Access Control
subtitle: Defense-in-Depth Across Auth, SQLite Storage, Bitstream Validation, Web Headers, and Process Execution
label: Document 10 · Security
doc_id: FNX-NA-10
version: 1.0
date: 2026-12-22
status: PARTIALLY COMPLETED (CA/WAN PENDING)
extra: Password Hash=scrypt (N=16384, r=8, p=1); Tokens=SHA-256 Digests Only; SQL Defense=100% ? Params + PRAGMAs; Subprocess=shell=False Only
summary: Summarizes every implemented security layer protecting FPGA Nexus users, central server database, web console, and physical lab hardware — plus honestly lists the remaining production security tasks (CA-issued TLS certs, secrets management, automated bitstream cleanup, pen-test).
highlights: SQLi Hardening|66/66 Suite PASS|PASS; Rate Limiters|429 + Retry-After|PASS; Gateway Shell|ZERO Exposure|PASS; CA TLS Certs|Pending Deploy|NOT STARTED
---

# Why Security Matters Even for a "Small Lab Board"

If an attacker breaks into the website or gateway, they do not just break an LED blinker — they could use the lab's HP 280 Pro G4 PC as a foothold inside the IIT Dharwad campus network! That is why **dropping PYNQ Linux/SSH actually made the system much safer** (removing an entire Linux OS, OpenSSH daemon, and network attack surface per board), while keeping strong layered defenses on the server and gateway.

# Implemented Defense Layers

| Layer | Security Control | Verified Implementation |
|---|---|---|
| Passwords | Salted `hashlib.scrypt` (`N=16384, r=8, p=1, dklen=32`) | `common/security.py`, constant-time `hmac.compare_digest` |
| Tokens | High-entropy random tokens; **only SHA-256 digests stored** | `sessions.token_hash`, `gateways.token_hash` |
| Brute-Force Defense | Sliding-window rate limiters (`429` + `Retry-After`) | `server/app.py` (login IP, login IP+user, register IP) |
| SQL Injection Defense | 100% parameterized `?` queries + strict PRAGMAs | `trusted_schema=OFF`, `secure_delete=ON`, `busy_timeout=5000`, `foreign_keys=ON` |
| Input Allowlists | Strict ASCII usernames, ID regex, 64-hex SHA-256, no `\x00` | `server/db.py`, `server/app.py`, rejects bool TTL & bad `limit` |
| File Upload Safety | `.bit` allowlist, size cap, staging `.uploading.bit`, atomic replace | `common/bitstream.py`, `server/app.py` (rejects before disk write on bad auth/project) |
| Path Traversal Guard | `resolve().relative_to(allowed_dir)` + `..`/`\`/`\x00` check | `_serve_static()` in `server/app.py` & `validate_bitstream_file()` |
| Web Hardening | Strict CSP (`default-src 'self'`), `X-Frame-Options: DENY`, `nosniff`, `no-referrer`, COOP, Permissions-Policy | Zero `innerHTML`, zero `eval`, zero inline JS, `sessionStorage` only |
| Process Isolation | Fixed executable argv list, **`shell=False`**, timeout kill | `gateway/services/programmer.py` |
| Hardware Isolation | Allowlisted boards only, non-root `plugdev` udev access | `common/boards.py`, `/lib/udev/rules.d/99-openfpgaloader.rules` |
| Cross-User Isolation | Reservation owner checks on submit/release/job read/project CRUD | Audited in `audit_log` (control chars stripped) |
| Transport Security | TLS 1.2+ (`https://`, `wss://`), single-thread SSL outbox | `server/app.py`, `gateway/services/remote_client.py` |

# Threat Model: How Malicious Requests Are Stopped

- **Malicious SQLi string in login (`' OR 1=1 --`):** Fails `SAFE_ASCII_USERNAME_RE` and parameterized query → HTTP `401` (or `400` on register/headers/audit `limit`).
- **Fake `.exe` renamed to `.bit`:** Fails Xilinx header magic, tagged fields `a..e`, part match, and sync word `0xAA995566` → temp file unlinked, HTTP `400`.
- **Cross-user board hijack:** Bob tries to upload to or release Alice's reserved `pynq_z2` → HTTP `403 not_reservation_owner`, logged as `denied` in `audit_log`.
- **Command injection in filename (`foo; rm -rf /.bit`):** `Path(raw_filename).name` strips path, `openFPGALoader` invoked via argv list with `shell=False` — never parsed by a shell!
- **Static file leak (`/static/../data/server/tls/server.key`):** Blocked by traversal check + `relative_to(web_dir)` → HTTP `400`/`403`.
- **Key file permissions:** `data/server/tls/server.key` is enforced `0600` (`-rw-------`).

> **SECURITY:** Remaining Production Gaps Before Campus/WAN Exposure | (1) Replace self-signed dev TLS certificate with CA-issued certificates (e.g., Let's Encrypt or IIT internal CA). (2) Run `server.main` and `gateway.agent` as unprivileged `systemd` services behind a reverse proxy if exposed externally. (3) Add automated retention cleanup for old `.bit` files inside `data/server/bitstreams/`. (4) Retire deprecated SSH/terminal routes (`/api/v1/sessions*`, `/ws/terminal`) to shrink attack surface even further. (5) Rotate gateway tokens periodically.
