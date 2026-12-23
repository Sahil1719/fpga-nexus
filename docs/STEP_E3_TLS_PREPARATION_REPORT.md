# FPGA Nexus — Stage E3-A Production TLS Preparation & Validation Report

**Date:** 2026-12-22  
**Status:** **PREPARATION & VALIDATION ONLY — NO PRODUCTION CERTIFICATES OR KEYS GENERATED, READ, OR DEPLOYED**  
**Preserved Baseline Tag:** `post-step-e1-e2` (`2992988`) — untouched.  
**Runtime Environment:** Python `3.12.3`, **`OpenSSL 3.0.13 30 Jan 2024`**, **`cryptography 41.0.7`**.

---

## 1. Current TLS Implementation Audit

| Component | Current Implementation | Verified Strengths | Gaps Found for Production E3-B |
|---|---|---|---|
| `server/main.py` | Refuses non-loopback plain HTTP (unless `--allow-insecure-http-dev`); calls `check_private_key_permissions(key_path)` & `inspect_cert_expiry(cert_path)` (`<30 d` warning); graceful `SIGTERM`/`SIGINT` | Strong fail-closed non-loopback HTTP policy; never reads key bytes in permission check | No `SIGHUP` reload yet; no automated pre-bind check for `fullchain` completeness |
| `server/app.py:126–130` | `ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)`, `minimum_version = TLSv1_2`, `load_cert_chain()`, sends `Strict-Transport-Security: max-age=31536000; includeSubDomains` when `tls_enabled` | Negotiates TLS 1.3/1.2 on OpenSSL 3; rejects TLS 1.1 | Wraps listening socket **once** at init (cannot hot-swap cert on `SIGHUP` without refactoring `get_request()`). Also caught minor `ResourceWarning`: if `load_cert_chain()` fails after `super().__init__()`, bound TCP socket stays open until GC — move `SSLContext` creation **before** `super().__init__()` in E3-B |
| `common/security.py` | `generate_self_signed_tls_cert()`, `check_private_key_permissions()`, `inspect_cert_expiry()`, `is_loopback_host()` | Safe dev cert generation (`0600`), public-only expiry inspection | Add SAN/EKU verification helper in E3-B if desired for pre-flight CLI `--verify-tls` |
| `gateway/services/remote_client.py:72–96` | Refuses non-loopback plain `ws://` (unless `allow_insecure_ws=True`); `ssl.create_default_context(cafile=...)`, `TLSv1_2` min (`CERT_REQUIRED` + `check_hostname=True` by default) | Full hostname & CA verification on both WSS control and HTTPS `.bit` download | None blocking |
| `common/ws.py:223–233` | Passes `server_hostname=host` to `ctx.wrap_socket()` | Proper SNI & SAN/IP verification under Python 3.12 / OpenSSL 3 | Minor IPv6 formatting note: `f"Host: {host}:{port}"` should bracket IPv6 literals (`[::1]:8443`) |
| `host/client.py:42–50` | `ssl.create_default_context(cafile=...)`, `TLSv1_2` min | Verifies CA & hostname properly | Does **not** yet refuse non-loopback plain `http://` (recommended small E3-B hardening parity) |
| Dev cert `data/server/tls/server.crt` (public metadata ONLY) | Self-signed `CN=127.0.0.1, O=FPGA Nexus Local Dev`, SAN `DNS:localhost, IP Address:127.0.0.1`, expires **`2027-01-18T12:52:09+00:00`** (`27.3` days left → `expiring_soon: True`) | Operational for local loopback dev; **private key `server.key` NOT read** | Rotate dev cert before Jan 18, 2027 if dev loopback continues |

## 2. Review of `docs/PRODUCTION_TLS_CA_PLAN.md`

- Institutional/IT CA (primary) + Offline Private Root CA (fallback) strategy matches all code capabilities.
- **One refinement needed before E3-B:** explicitly distinguish **`fullchain.crt`** (leaf cert **first**, then intermediate CA cert(s), excluding root) on the **server** vs. **`ca-bundle.crt`** (Root CA public cert only) on the **gateway & clients**. E3-A testing confirmed missing intermediates cause strict clients to fail verification.

## 3. Exact Certificate Requirements (Backend vs. Gateway)

| Host | Certificate Required | Private Key Required | Trust Store | Key Purpose |
|---|---|---|---|---|
| **Central Server** (`server/main.py`) | **`fullchain.crt`** = Leaf Server Cert + Intermediate CA(s) (`0644 root:root` or `0644 root:fpga-nexus`) | `server.key` (RSA 2048/4096 or ECDSA P-256, **`0600 fpga-nexus:fpga-nexus`** or **`0640 root:fpga-nexus`**) | System CA store (for outbound needs, none currently) | `BasicConstraints: CA:FALSE`, `KeyUsage: digitalSignature, keyEncipherment`, `EKU: serverAuth` |
| **Ubuntu Gateway** (`gateway/agent.py`) | None (authenticates via Bearer token over TLS; optional mTLS deferred) | None | **`ca-bundle.crt`** (`0644`) containing Institutional Root CA (or fallback Offline Root CA) — or system store if publicly/OS-trusted | Verifies server cert chain + hostname SAN |
| **Host Clients / Browsers** | None | None | OS/browser CA store (already trusts Institutional/public CA; import Root CA if fallback used) | Verifies HTTPS website & API |

### SAN, Chain, Trust & Hostname Rules
- **SAN entries (mandatory — CN alone is ignored by modern browsers & OpenSSL 3):**
  - `DNS:<server-fqdn>` (primary, e.g., `fpga-nexus.<campus-domain>`)
  - Optional `DNS:<short-alias>` if used internally
  - Optional `IP:<static-server-ip>` **only** if clients/gateways connect by literal IP instead of FQDN
- **Chain order in `fullchain.crt`:** Leaf certificate first, intermediate CA certificate(s) next, **root CA omitted**.
- **Trust & Hostname Verification:** `ssl.CERT_REQUIRED`, `check_hostname=True`, SNI `server_hostname=<host>`, `minimum_version=TLSv1_2` (TLS 1.3 negotiated automatically on OpenSSL 3.0.13). **Zero** `CERT_NONE`, **zero** `--insecure` / `-k` flags in production.

## 4. CSR Generation Instructions (For Institutional CA — Run in E3-B Only)

> **Reminder:** Run on the dedicated central server host (outside the Git repository). Never send `server.key` to the CA — send **only** `server.csr`.

```bash
# Example config (adjust FQDN and optional IP before running in E3-B)
cat > /tmp/fpga-nexus-csr.cnf <<'EOF'
[req]
default_bits = 3072
prompt = no
default_md = sha256
distinguished_name = dn
req_extensions = req_ext

[dn]
O  = IIT Dharwad
OU = FPGA Nexus Lab
CN = fpga-nexus.example.edu

[req_ext]
basicConstraints = CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = @alt_names

[alt_names]
DNS.1 = fpga-nexus.example.edu
# IP.1 = 10.240.x.x   # Uncomment ONLY if connecting by static IP
EOF

# Generate private key (0600 immediately via umask) + CSR
(umask 077 && openssl genrsa -out /etc/fpga-nexus/tls/server.key 3072)
openssl req -new -key /etc/fpga-nexus/tls/server.key \
  -out /tmp/fpga-nexus.csr -config /tmp/fpga-nexus-csr.cnf

# Inspect CSR before submitting (verifies SANs; never prints private key)
openssl req -in /tmp/fpga-nexus.csr -noout -subject -extensions req_ext -ext subjectAltName
rm -f /tmp/fpga-nexus-csr.cnf
```

*(Fallback if institutional CA issuance is unavailable: sign `/tmp/fpga-nexus.csr` on an **air-gapped** offline Root CA host, keeping `root-ca.key` strictly off both server and gateway machines.)*

## 5. Secure Certificate Installation & Renewal Procedure (Stage E3-B / E3)

1. **Assemble chain:** `cat leaf.crt intermediate.crt > fullchain.crt` (verify order with `openssl crl2pkcs7 -nocrl -certfile fullchain.crt | openssl pkcs7 -print_certs -noout`).
2. **Verify locally before swap:**
   - `openssl verify -CAfile ca-bundle.crt -untrusted intermediate.crt leaf.crt`
   - `openssl x509 -in leaf.crt -noout -dates -ext subjectAltName,extendedKeyUsage`
   - Confirm leaf matches `server.key` modulus hash (without printing the key): compare `openssl x509 -noout -modulus -in leaf.crt | openssl sha256` and `openssl rsa -noout -modulus -in server.key | openssl sha256`.
3. **Permissions:** `/etc/fpga-nexus/tls/` (`0750 root:fpga-nexus`), `fullchain.crt` & `ca-bundle.crt` (`0644 root:root`), `server.key` (`0640 root:fpga-nexus` or `0600 fpga-nexus:fpga-nexus`).
4. **Backup & cutover:** Copy prior `fullchain.crt` + `server.key` into a timestamped `0700` backup dir → atomically `mv` new files into place → restart `fpga-nexus-server` → validate with:
   ```bash
   openssl s_client -connect <server-fqdn>:8443 -CAfile /etc/fpga-nexus/tls/ca-bundle.crt \
     -verify_hostname <server-fqdn> < /dev/null
   ```
5. **Renewal schedule:** Rotate at **`< 30` days remaining** (matching `server/main.py` automatic startup warning; add a weekly cron/systemd timer running `inspect_cert_expiry()` in E3-B/E4).

## 6. Graceful TLS Certificate Reload Assessment (Task 9)

- **Current behavior:** `NexusServer.__init__()` calls `ctx.wrap_socket(self.socket, server_side=True)` **once** on the listening socket; changing files on disk has no effect until restart.
- **Can graceful reload be supported cleanly?** **YES**, in ~25 lines in `server/app.py` + `server/main.py`:
  1. Keep `self.socket` plain TCP and hold `self._ssl_ctx` under a lock.
  2. Build & validate the new `SSLContext` in `reload_tls(cert, key)` **before** swapping `self._ssl_ctx` atomically (so a bad/corrupt cert leaves the old valid context running!).
  3. Wrap each accepted socket inside `process_request_thread()` (avoiding head-of-line blocking on the accept loop) and trigger `reload_tls()` on `SIGHUP`.
  4. **Trade-off:** Existing long-lived gateway `wss://` sockets stay connected on the old TLS session until normal reconnect; new handshakes immediately get the new cert.
- **Recommendation:** Implement `SIGHUP` graceful reload in **E3-B** alongside moving `SSLContext` creation before `super().__init__()` (fixes the init socket leak). Until then, `systemctl restart fpga-nexus-server` works safely (<1 s outage, gateway auto-reconnects, `TimeoutStopSec=30s` protects inflight jobs).

## 7. Firewall & Network Requirements (Separate Machines)

| Link | Source → Destination | Protocol / Port | Firewall Rule |
|---|---|---|---|
| Web UI & REST API | Student / Lab PCs → Central Server | TCP `443` or `8443` (HTTPS) | **Allow inbound** on server only from approved campus/lab subnets |
| Gateway Control & `.bit` Fetch | Ubuntu Gateway → Central Server | TCP `443` or `8443` (outbound WSS + HTTPS) | **Allow outbound** on gateway; **allow inbound** on server |
| Gateway Inbound | Any host → Ubuntu Gateway | — | **DENY ALL inbound** (no SSH/HTTP/WSS listener on gateway!) |
| NTP Time Sync | Server & Gateway → Campus NTP | UDP `123` (outbound) | **Allow outbound** (`systemd-timesyncd` active) |
| USB-JTAG | Gateway PC ↔ PYNQ-Z2 | USB (`0403:6010`, non-network) | Physical USB cable only (`plugdev` rule `99-openfpgaloader.rules`) |

*(Existing host `enp1s0` and `net.ipv4.ip_forward = 0` require **no** modification for the gateway PC.)*

## 8. Isolated E3-A Automated Test Results (Temporary Ephemeral CAs Only)

Added [tests/test_step_e3a_tls_validation.py](../tests/test_step_e3a_tls_validation.py) (5 new tests — zero production certs/keys generated or touched):
- **`test_fullchain_accepted_and_missing_intermediate_rejected`:** Root → Intermediate → Leaf `fullchain.crt` **PASS** on HTTPS + WSS (`TLSv1.2`/`TLSv1.3` verified, HSTS verified); **untrusted CA rejected** (HTTPS & WSS); **TLS 1.1 rejected**; **missing intermediate rejected**.
- **`test_hostname_mismatch_rejected_https_and_wss`:** Leaf for `wrong-host.example.test` **rejected** via `127.0.0.1` on both HTTPS and WSS.
- **`test_expired_and_not_yet_valid_certs_rejected`:** `inspect_cert_expiry()` flags expired cert (`days_remaining < 0`); both expired and not-yet-valid certs **rejected** during handshake.
- **`test_corrupt_pem_and_mismatched_key_rejected`:** Corrupt PEM raises `ValueError`; mismatched RSA key raises `ssl.SSLError`. *(Also surfaced minor init `ResourceWarning` noted in Section 1 for E3-B fix.)*
- **`test_dev_self_signed_tls_still_operational_and_public_dev_cert_inspected`:** Ephemeral dev self-signed TLS serves `/health` `200`; public metadata of `data/server/tls/server.crt` parsed cleanly (`days_remaining: 27.3`, `expiring_soon: True`, `server.key` untouched).

**Full Suite Run:** `/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v` → **`Ran 89 tests in 97.841s — OK`** *(84 existing + 5 new E3-A tests).*

## 9. Remaining Decisions Before Stage E3-B / Deployment

1. **Server FQDN & static IP / DNS** for the CSR SAN entries (e.g., campus subdomain vs. internal lab DNS).
2. **Institutional IT CA submission details** (expected format, validity period, intermediate bundle delivery, contact timeline) — or decision to trigger Offline Private Root CA fallback.
3. **Listening port** (`8443` directly vs. `443` via reverse proxy / `AmbientCapabilities=CAP_NET_BIND_SERVICE`).
4. **Code-hardening approval for E3-B** before cert deployment:
   - Move `SSLContext` creation before `super().__init__()` (fixes failed-init socket leak).
   - Add atomic `SIGHUP` `SSLContext` reload (`get_request()` / `process_request_thread()`).
   - Add non-loopback plain `http://` refusal to `host/client.py` + bracket IPv6 `Host` header in `common/ws.py`.
5. **Dev cert refresh:** Decide whether to refresh local dev `data/server/tls/server.crt` before **`2027-01-18`**.
