# FPGA Nexus — Production TLS & CA Deployment Plan (Separate Machines)

**Date:** 2026-12-22  
**Status:** **DESIGN DOCUMENT ONLY — NO PRODUCTION CERTIFICATES OR KEYS GENERATED OR DEPLOYED**

---

## Selected CA Strategy

1. **Primary (Preferred):** **Institutional / IT CA** (e.g., IIT Dharwad IT-issued X.509 server certificate matching the central server's DNS FQDN).
2. **Fallback:** **Offline Private Root CA** (if institutional issuance is unavailable). The Root CA private key stays **strictly offline** (encrypted USB/air-gapped host), never placed on the server or gateway PC.

---

## Target Separate-Machine Topology

```text
Student Browser ── HTTPS (TLS 1.2+/1.3, verified against CA) ──▶ Central Server (:443 or :8443)
Ubuntu Gateway  ── Outbound WSS + HTTPS (verifies CA + SAN) ──▶ Central Server (:443 or :8443)
Ubuntu Gateway  ── Non-root USB-JTAG (FT2232H Channel A)    ──▶ PYNQ-Z2 (no TLS, no IP, no SSH)
```

- **Server inbound firewall:** Allow only TCP `8443` (or `443`) from lab/campus subnet.
- **Gateway inbound firewall:** **Zero inbound ports required** (outbound `wss://` + `https://` only).
- **Time sync:** Keep `systemd-timesyncd` active on both machines so X.509 `notBefore`/`notAfter` checks never drift.

## Required Certificate Profile (Leaf Server Cert)

- Key: RSA 2048/4096 or ECDSA P-256 (`server.key`, mode `0600` or `0640 root:fpga-nexus` — **never committed or shared**).
- Extensions: `BasicConstraints: CA:FALSE`, `KeyUsage: digitalSignature, keyEncipherment`, `ExtendedKeyUsage: serverAuth`, `SubjectAlternativeName: DNS:<server-fqdn>[, IP:<server-ip>]`.
- Validity: `<= 397 days` (recommended 365 days; rotate at `< 30 days` remaining — `server/main.py` logs a warning automatically when `< 30` days remain).

## CSR Submission Workflow (Run Later in Stage E3 Only)

1. On the central server host (NOT in Git repo), generate key `0600` + CSR with exact FQDN/SAN.
2. Submit `.csr` (never `.key`!) to IT CA (or sign with offline private Root CA as fallback).
3. Install `server.crt` (`0644`) + `server.key` (`0600`/`0640`) under `/etc/fpga-nexus/tls/`.
4. Copy public CA bundle (`ca-bundle.crt`, `0644`) to gateway `/etc/fpga-nexus/tls/ca-bundle.crt` (and client trust store if using private Root CA fallback).
5. Verify before cutover:
   ```bash
   openssl s_client -connect <server-fqdn>:8443 -CAfile /etc/fpga-nexus/tls/ca-bundle.crt \
     -verify_hostname <server-fqdn> < /dev/null
   ```

## Enforcement Already Added in Code (Stage E2)

- `server/main.py` refuses plain `http://` bind on non-loopback hosts without `--allow-insecure-http-dev`.
- `server/main.py` validates `server.key` permissions (`0600`/`0640`, never reading key bytes) and warns if `server.crt` is expired or `< 30` days from expiry.
- `server/app.py` emits `Strict-Transport-Security: max-age=31536000; includeSubDomains` whenever TLS is enabled.
- `gateway/services/remote_client.py` refuses plain `ws://` targeting non-loopback hosts unless `allow_insecure_ws=True` (dev tests only).

## Rollback

Keep the previous `server.crt` / `server.key` pair inside a timestamped `0700` backup dir during rotation. If a new certificate fails handshake verification, restore the prior pair and run `sudo systemctl restart fpga-nexus-server`.
