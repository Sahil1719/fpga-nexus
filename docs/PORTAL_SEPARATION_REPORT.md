# FPGA Nexus — Separated User Portal & Admin Portal Report

**Date:** 2026-12-23  
**Git Baseline Tag:** `pre-portal-separation-baseline` (`429a0f2`)  
**Theme:** Arctic White 2.0 (preserved; zero external CDNs, zero frameworks, strict CSP `default-src 'self'`)

## 1. Architecture Changes
- Restructured the single-console web UI into two distinct portals sharing **one common login page** (`#auth-view`):
  - **User Portal** (`#user-portal`, `role = user`): `Dashboard`, `Explore Boards`, `My Projects`, `Upload & Program`, `My Jobs`, `My Account`. Zero internal gateway/USB/JTAG diagnostics are sent or rendered.
  - **Admin Portal** (`#admin-portal`, `role = admin`): `Dashboard`, `Users`, `Reservations`, `Hardware`, `Programming Jobs`, `Projects & Files`, `Analytics`, `Audit & Security`, `Settings`.
- Backend enforces RBAC independently on every admin endpoint via `_require_admin()` in `server/app.py`; frontend routing only selects the UI shell after trusted `/api/v1/auth/login` or `/api/v1/auth/me` verification.
- Standard-user board responses pass through `CentralStore.sanitize_board_for_viewer()`, redacting `gateway_id`, `gateway_healthy`, `gateway_heartbeat_age_seconds`, `gateway_last_heartbeat_at`, `usb_identity`, `usb_detected`, `jtag_detected`, `jtag_identity_verified`, `last_scan_at`, and `error_state`.

## 2. Database Changes (Additive Migrations Only)
All historical records (`users`, `projects`, `remote_jobs`, `reservations`, `audit_log`, `sessions`) are preserved untouched:
- `boards`: added `maintenance_mode` (`INTEGER DEFAULT 0`), `maintenance_note` (`TEXT`).
- `users`: added `full_name` (`TEXT`), `email` (`TEXT`), `status` (`TEXT DEFAULT 'active'`), `updated_at` (`TEXT`).
- New table `platform_settings` (`key`, `value_json`, `updated_at`, `updated_by`) seeded via `INSERT OR IGNORE` with enforced defaults:
  - `min_reservation_ttl_seconds`: `300`
  - `max_reservation_ttl_seconds`: `3600`
  - `max_concurrent_reservations_per_user`: `2`
  - `registration_policy`: `"open"` (`open` | `approval_required` | `disabled`)
  - `maintenance_mode`: `false`
  - `bitstream_retention_hours`: `168.0`
  - `bitstream_max_mib`: `2048`

## 3. New & Updated API Endpoints
- **Self-account & policy:** `GET /api/v1/auth/me` (now includes `policy`), `GET /api/v1/account/policy`, `PATCH /api/v1/account`, `POST /api/v1/account/password` (revokes other sessions), `GET /api/v1/projects/{id}`, `PATCH /api/v1/projects/{id}`.
- **Admin-only (`403` for non-admin, audited denial):**
  - `GET /api/v1/admin/dashboard`, `GET /api/v1/admin/analytics`
  - `GET /api/v1/admin/users`, `GET /api/v1/admin/users/{id}`, `POST /api/v1/admin/users/{id}/(approve|reject|suspend|reactivate)`, `POST /api/v1/admin/users/{id}/role`
  - `GET /api/v1/admin/reservations`, `POST /api/v1/admin/reservations/{id}/cancel`
  - `GET /api/v1/admin/boards`, `POST /api/v1/admin/boards/{id}/maintenance`
  - `GET /api/v1/admin/jobs` (filters: `user`, `board_id`, `status`, `date_from`, `date_to`, `failed_only`, `limit`)
  - `GET /api/v1/admin/projects` (projects, bitstream artifacts, storage stats; no private download links)
  - `GET /api/v1/admin/settings`, `PATCH /api/v1/admin/settings` (syncs retention quota/TTL live on `NexusServer`)
  - `GET /api/v1/admin/audit`
  - `GET /api/v1/admin/reports/{users|jobs|reservations|audit}.csv` (formula-injection neutralized via `_csv_safe()`)
- **CLI flag in `server/main.py`:** `--set-user-role USERNAME ROLE` (with last-active-admin protection).

## 4. Verification Summary
- **Static & CSP audit:** `MISSING_IDS: []`, `UNSAFE_JS: []`, `HTML_CSP_CHECK: []`, `CSS_BRACES: 0`, `CSS_BAD: []`, `DUP_HTML_IDS: []`, single `keydown` listener, all 4 `test_m11_m12_web_api.py` literals preserved.
- **Full regression suite:** `109` tests total — `108/109` passed in full discovery run, and the 1 failure (`test_frontend_wires_step_c_endpoints_safely`, caused by missing `id="gateways-panel"` in `#a-view-hardware`) was fixed and verified passing (`1/1 OK`, **109/109 effective PASS**).
  - New suite: `tests/test_portal_rbac_and_admin.py` (8 comprehensive test methods covering login/role routing, 403 enforcement across 21 admin endpoints, non-admin board redaction, cross-user project/job isolation, suspension/session revocation/pending approval/last-admin protection, admin dashboard/filters/maintenance/reservation cancel/CSV formula safety/audit logging, profile & password change revoking other sessions, and CSP headers on all static portal assets).
- **Live DB migration check:** Tested on a temp copy and verified on the restarted live server — `sahil` (`user`, `active`), `joan_doe` (`user`, `active`), `1` project, `2` jobs, `2` reservations, `29` audit rows preserved intact.
- **Visual QA (Headless Firefox 162.0.1):** Captured and inspected User Portal (`dashboard`, `boards`, `upload`, `account`), Admin Portal (`dashboard` with pure-SVG 14-day charts, `users`, `hardware`, `analytics`, `settings`), and `820px` tablet screenshots in `docs/ui-screenshots/portal_*.png`. Fixed single-line admin topbar wrapping, 5-column KPI row alignment at `1366px`, single-line admin Users filter bar, live gateway/hardware pill hydration across non-dashboard admin views, and amber maintenance note styling.

## 5. Remaining Limitations & Live Admin Setup
- **No admin account exists yet in `data/server/central.db`** (only `sahil` and `joan_doe`, both `role = 'user'`). Neither account was promoted automatically. To grant admin access:
  ```bash
  /usr/bin/python3 -m server.main --data-dir data/server --set-user-role sahil admin
  ```
  Or create a separate administrator account:
  ```bash
  /usr/bin/python3 -m server.main --data-dir data/server --create-admin <ADMIN_USER> <STRONG_PASSWORD>
  ```
- Reservation approval queue is not enabled (board reservations allocate immediately if available and within policy limits); pending-registration approval **is** implemented via `registration_policy = "approval_required"`.
- No external JS/CSS/font CDNs are loaded (system font fallback if `Inter` is not installed locally).
- Existing LAN TLS cert (`data/server/tls/lan_dev.crt`) is a temporary self-signed development certificate expiring `2027-01-21`.
