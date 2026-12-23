# FPGA Nexus — Stage E3-B TLS Hardening Completion Report

**Date:** 2026-12-22  
**Status:** **COMPLETE — 94/94 TESTS PASS (NO PRODUCTION CERTIFICATES DEPLOYED; E4/E5 NOT STARTED)**  
**Preserved Baseline Tag:** `post-step-e1-e2` (`2992988`).

---

## 1. Approved Hardening Changes Implemented

| # | File | Change |
|---|---|---|
| 1 | `server/app.py` | Moved `SSLContext` creation and `load_cert_chain()` (`_build_ssl_context()`) **before** `super().__init__(server_address, NexusRequestHandler)` so corrupt/mismatched certs raise **before** binding any TCP socket (eliminates the `ResourceWarning` FD leak seen in E3-A). |
| 2 | `server/app.py` & `server/main.py` | Kept `self.socket` plain TCP and wrapped each accepted socket inside `process_request_thread()` using `self._ssl_ctx` under `self._ssl_lock`. Added atomic `reload_tls()` (validates `check_private_key_permissions()` + `load_cert_chain()` on a new `SSLContext` before swapping; retains prior working context on any error; logs `tls_reload` outcome to `audit_log`). Registered POSIX `SIGHUP` handler in `server/main.py` spawning a short reload thread. Existing long-lived `wss://` sockets stay completely uninterrupted. |
| 3 | `host/client.py` | Added `allow_insecure_http: bool = False` (and CLI `--allow-insecure-http-dev`); refuses plain `http://` targeting non-loopback hosts while keeping loopback `http://` and all `https://` operational. |
| 4 | `common/ws.py` | Added RFC 9110 `format_host_header(host, port)` bracketing bare IPv6 literals (`[::1]:8443`) and wired it into `connect_ws()`. |

*(No changes were made to `gateway/services/programmer.py`, `job_manager.py`, `board_manager.py`, `detector.py`, `deploy/systemd/`, `data/`, or NetworkManager/Ethernet settings. Optional note for E3 deployment later: adding `ExecReload=/bin/kill -HUP $MAINPID` to `fpga-nexus-server.service` integrates `systemctl reload` cleanly.)*

## 2. Deployment Planning Parameters (Pending IIT IT Confirmation)

- **Initial direct TLS listening port:** **`8443`**
- **Primary CA strategy:** **Institutional / IT CA**
- **Fallback CA strategy:** **Offline Private Root CA** (root key kept strictly offline)
- **Server FQDN:** **PENDING IIT IT CONFIRMATION** *(not invented)*
- **SAN IP(s):** **PENDING IIT IT CONFIRMATION** *(not invented)*
- **Dev cert reminder:** Existing local dev public cert `data/server/tls/server.crt` expires `2027-01-18T12:52:09+00:00` (`server.key` was **not** read).

## 3. Automated Test Results

Added [tests/test_step_e3b_tls_hardening.py](../tests/test_step_e3b_tls_hardening.py) (5 new tests using ephemeral temp certs only):
1. `test_failed_initial_sslcontext_binds_no_socket` — mismatched key raises `ssl.SSLError` with **zero `ResourceWarning`s**.
2. `test_reload_tls_atomic_rollback_and_existing_ws_continuity` — corrupt PEM, mismatched key, and `0644` key perms all return `False` and keep Cert A active; valid reload switches new connections to Cert B while an **existing** `wss://` socket opened on Cert A exchanges heartbeats uninterrupted.
3. `test_subprocess_sighup_triggers_reload` — real `server.main` subprocess atomically swaps from Cert A to Cert B upon receiving POSIX `SIGHUP` and exits `0` on `SIGTERM`.
4. `test_host_client_refuses_non_loopback_plain_http` — rejects `http://10.240.158.21:8443` and `http://fpga-nexus.example.invalid:8443`; allows `127.0.0.1`, `localhost`, `[::1]`, `https://`, and explicit `allow_insecure_http=True`.
5. `test_ipv6_host_header_formatting_and_upgrade_request` — verifies `format_host_header()` and confirms `connect_ws("ws://[::1]:8443/ws/gateway")` transmits `Host: [::1]:8443`.

**Full Suite:** `/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v`  
**Result:** **`Ran 94 tests in 103.172s — OK`** *(also confirmed the previous E3-A `ResourceWarning` is now gone).*

## 4. Restrictions & Preservation Verified

- Zero production certificates generated or deployed; zero private production keys read.
- Zero `sudo` commands, `systemd` installs/restarts, or NetworkManager/Ethernet/IP-forwarding edits (`enp1s0`, `net.ipv4.ip_forward = 0` untouched).
- `data/`, `docs/milestone-reports/`, and USB-JTAG pipeline unchanged.
- Waiting for review and IIT IT FQDN/SAN/CA confirmation before certificate deployment or Stages E4/E5.
