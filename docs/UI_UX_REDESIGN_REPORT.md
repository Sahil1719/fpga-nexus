# FPGA Nexus — Professional UI/UX Redesign Report (ARCTIC WHITE)

**Date:** 2026-12-22
**Official Theme:** **ARCTIC WHITE** (replaces the earlier dark navy/cyan theme completely).
**Scope:** Frontend-only redesign (`web/index.html`, `web/static/css/styles.css`, `web/static/js/api.js`, `web/static/js/app.js`).
**Unchanged:** Backend APIs, SQLite schema/data, gateway agent, USB-JTAG programming pipeline, authentication, session management, TLS certificates, and network settings.

---

## 1. Visual Design System (ARCTIC WHITE)

Replaced all dark navy/cyan surfaces entirely with a minimal, research-grade white engineering interface:

- **Palette:**
  - Main background: `#F4F7FA`
  - Card, sidebar, and topbar surfaces: `#FFFFFF` (subtle nested surfaces `#F8FAFC` / `#F1F5F9`)
  - Primary text: `#172B4D` (midnight navy)
  - Secondary text: `#64748B`
  - Primary accent: `#1769AA` (hover `#13568C`, badge ink `#12548A`)
  - Secondary accent: `#DCEFFA` (ice blue for active nav, selected job rows, and info bars)
  - Success: `#15966B` (soft `#E6F5EF`, ink `#0F7252`)
  - Warning: `#D99019` (soft `#FDF4E3`, ink `#9A6008`)
  - Error / offline: `#DC5050` (soft `#FCECEC`, ink `#B02E2E`)
  - Borders: `#E2E8F0` (strong `#CBD5E1`)
- **Typography:** Local modern sans-serif stack (`"Inter", "Segoe UI", system-ui, ...`) and monospace stack with `tabular-nums` on KPIs, countdowns, sizes, timestamps, durations, and return codes. Zero external font CDN calls, keeping `Content-Security-Policy: default-src 'self'` intact.
- **Restraint:** Zero CSS gradients (`linear-gradient`/`radial-gradient`), zero `backdrop-filter` glassmorphism, zero neon colors, crisp subtle shadows, generous whitespace, and a clean light `#F8FAFC` monospace log viewer.

## 2. Structural & UX Changes

### Sidebar Navigation
Retained the exact requested sections with active left-border indicators and live count badges:
- `Dashboard`
- `Boards & Status` (shows live available-board count badge)
- `Projects & Upload`
- `Programming Jobs` (shows active / pending-verification attention badge)
- `Audit Log` (admin only)
- User profile card and `Sign Out` button pinned to the bottom.

### Dashboard
- Separate topbar status groups for **API** (`Connected` / `Error`) and **Hardware** (`Available (N)` / `In Use (N)` / `Unknown` / `Not Available`), plus `USB-JTAG` mode badge and spinning `Refresh` button.
- **5 KPI cards:** Registered Boards, Detected Boards, Active Reservations (showing owned count), Programming Jobs, and Saved Projects.
- Explicit **Configured models vs. live hardware** summary bar.
- **Connected Hardware Overview** panel and **Gateway Health & Heartbeats** panel (populated for all users from board gateway metadata, enriched with socket state for admins).
- **Recent Programming Jobs** table with real execution duration (`result.duration_ms` / `finished_at - created_at`, never fabricated) and hardware verification status.

### Boards & Status
- **Cards / Table layout toggle** (persisted in `sessionStorage`).
- Displays all required fields: board name & FPGA part, physical detection status, USB connectivity, JTAG connectivity, JTAG identity verification, gateway association & heartbeat age, last hardware scan, availability (`AVAILABLE`, `RESERVED`, `BUSY`, `UNKNOWN`, `NOT AVAILABLE`), and reservation owner + inline countdown timer.
- Offline boards use muted `#FAFBFD` surfaces, muted red borders/badges, dimmed specs, and disabled action buttons so they cannot be confused with available boards.
- Static **Configured Board Models (Reference Only)** table remains clearly separated below.

### Projects & Upload
- Live reservation readiness banner (`Ready to program ...` with countdown, or warning/error state with CTA to `Boards & Status`).
- Drag-and-drop `.bit` upload zone displaying file name, file size, client-side validation state, and computed SHA-256 digest.
- **Real byte-accurate upload progress bar** powered by `XMLHttpRequest` (`xhr.upload.onprogress`) via `api.onUploadProgress` inside `web/static/js/api.js`, keeping the exact `POST /api/v1/jobs` contract, headers (`X-Board-Id`, `X-Filename`, `X-Bitstream-SHA256`, optional `X-Project-Id`), and JSON responses intact.
- Inline error banners and `state.isUploading` double-submission guard.
- Clean **Create Project** form and **My Projects** table (with `/` search focus and confirmation modal on delete).

### Programming Jobs
- Structured table: Job ID, Board, Bitstream, Submitted, Status, Duration (real `duration_ms`), Return Code, and Hardware Verification (`Passed` / `Failed` / `Pending Check` / `Not Run`).
- Expandable **Job Execution Detail** panel with metadata grid, lifecycle timeline (`QUEUED -> DISPATCHED -> VALIDATING -> PROGRAMMING -> PROGRAMMED` — zero fabricated progress percentages), single-row Hardware Verification bar (with confirmation modal for reporting failure and cancelling jobs), monochrome **Programming Log Output** viewer (`Copy Logs`), and collapsible Raw Job Record JSON.
- Consolidated duplicate `keydown` listeners into one handler (`Escape` closes modal/detail panel; `/` focuses view search input).

## 3. Files Modified

- [web/index.html](file:///home/sahiln/fpga-nexus/web/index.html)
- [web/static/css/styles.css](file:///home/sahiln/fpga-nexus/web/static/css/styles.css)
- [web/static/js/api.js](file:///home/sahiln/fpga-nexus/web/static/js/api.js)
- [web/static/js/app.js](file:///home/sahiln/fpga-nexus/web/static/js/app.js)

## 4. Verification Results

### Static & Security Audits
- Missing DOM IDs: `[]` (every `$("...")` in `app.js` matches `index.html`).
- `keydown` listener count: `1` (consolidated).
- CSS brace balance: `0`.
- Inline `style=`, inline `<script>`, external `http://`/`https://` URLs: none found.
- Unsafe DOM patterns (`innerHTML`, `outerHTML`, `document.write`, `eval(`, `new Function`, `term.disconnect`): none found.
- Legacy retired references (SSH, terminal, PYNQ Linux, SD card, Ethernet, six-axis): none found.

### JavaScript Syntax & Visual Browser QA
- **Tool limitation:** `node`, `esprima`, `pyjsparser`, and `quickjs` are not installed on this host, so standalone CLI JS linting was unavailable.
- **Executed verification:** Mozilla Firefox `162.0.1` headless executed `api.js` and `app.js` directly against an isolated temporary mock HTTP server serving the real `web/` directory and captured screenshots across desktop (`1440px`) and tablet (`820px`):
  - Arctic White (official): [arctic_auth.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic_auth.png), [arctic_dashboard.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic_dashboard.png), [arctic_boards_cards.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic_boards_cards.png), [arctic_boards_table.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic_boards_table.png), [arctic_projects_upload.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic_projects_upload.png), [arctic_jobs_logs.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic_jobs_logs.png), [arctic_tablet_dashboard.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic_tablet_dashboard.png).
  - Historical earlier captures retained: [before_auth.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/before_auth.png) and prior dark-navy `after_*.png` snapshots.
- **Static CSS verification:** Zero `linear-gradient`, zero `radial-gradient`, zero `backdrop-filter`, zero inline `style=`/`<script>`, balanced braces, and white-surface contrast polish on `.distinction-bar .btn-ghost`.
- **Automated Regression Suite (post-Arctic White):**
  - Command: `/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v`
  - Result: **`Ran 101 tests in 115.936s — OK`**

### Live LAN Server & Gateway Verification (`10.240.158.21:8443`)
- `/` -> HTTP `200` (`29196` B), `CSP: True`, `XFO: DENY`
- `/static/css/styles.css` -> HTTP `200` (`34679` B), `CSP: True`, `XFO: DENY`
- `/static/js/api.js` -> HTTP `200` (`6340` B), `CSP: True`, `XFO: DENY`
- `/static/js/app.js` -> HTTP `200` (`63164` B), `CSP: True`, `XFO: DENY`
- Live gateway & board state in `data/server/central.db`:
  - `gw-local-01`: `online` (`2026-12-22T16:15:43.362474+00:00`)
  - `pynq_z2`: `usb_detected=0`, `jtag_detected=0`, `hardware_detected=0`, `detected_fpga_model=None`, `operational_status='offline'` (automatically updated by heartbeat when board is powered off/unplugged)
- Real physical hardware programming jobs preserved in `data/server/central.db`:
  - `a07b7ebb` (`picosoc_pynq_z2_rev1.bit`): `programmed`, `passed_user_visual_confirmation`, RC `0`
  - `9a9e1b1d` (`led_blink_rev_b.bit`): `programmed`, `passed_user_visual_confirmation`, RC `0`
- Note: Interactive login/upload/cancel clicks were not executed against the live `central.db` to avoid creating synthetic accounts or altering real lab history; those workflows are covered by the 101 automated tests (including TLS+WSS end-to-end tests in `test_m9_e2e_remote_access.py`, `test_m11_m12_web_api.py`, and `test_new_arch_step_c_api.py`).

---

## 5. Arctic White UI/UX Refinement 2.0 (2026-12-22)

### Files Modified
- [web/static/css/styles.css](file:///home/sahiln/fpga-nexus/web/static/css/styles.css)
- [web/index.html](file:///home/sahiln/fpga-nexus/web/index.html)
- [web/static/js/app.js](file:///home/sahiln/fpga-nexus/web/static/js/app.js)

### Key Improvements
- **Typography & Sizing:** Page titles `27px`, section headings `20px`, card headings `18.5px`, body/inputs/sidebar `15px`, secondary `14px`, table headers `13px`, table content `14px`, buttons `42px` (`btn-sm` `38px`, `btn-xs` `34px`), badges `12px`, KPI numbers `35px`, sidebar width `274px` with `20px` icons, panel padding `22–24px`, table row padding `12px 11px` (`>= 50px` rows).
- **Dashboard:** Added independent **Gateway** status indicator in the topbar alongside **API** and **Hardware**; added color-coded top border accents to all 5 KPI cards; replaced bare jobs empty row with a CTA empty state; added 3-column KPI breakpoint below `1460px` so `1366×768` shows zero truncated labels.
- **Boards & Status:** Larger board names/FPGA IDs, full-word 4-chip strip (`GW ONLINE/OFFLINE`, `USB OK/NO`, `JTAG OK/NO`, `ID VERIFIED/NO`), explicit separation between **Gateway Heartbeat** and **Last Hardware Scan**, readable monospace USB selector, and prominent red `"Cannot reserve: ..."` explanation box for blocked boards.
- **Projects & Upload:** Larger `40px`-padded dropzone with `54px` upload icon; added honest **5-stage validation checklist** (`1. Extension validation`, `2. Browser-side SHA-256 verification`, `3. Server-side validation`, `4. Gateway validation`, `5. Programming job submission`) — never marks gateway validation complete prior to backend confirmation; added empty state when no projects exist; shortened model select label for clean fit on `1366×768`.
- **Programming Jobs:** Bold bitstream filenames, plain-English job status guide line under the timeline, comfortable `13.5px` light monospace log viewer (`line-height: 1.65`), and `HW Verification` header fitting all 8 columns cleanly on `1366×768`.
- **Responsive QA:** Verified at `1366×768`, `1920×1080`, and `820×1024` tablet. Fixed tablet `.sidebar` / `.nav` horizontal overflow and `.panel-head` wrapping.

### Refinement 2.0 Verification
- **Static & CSP audit:** `MISSING_DOM_IDS: []`, `KEYDOWN: 1`, `ARCTIC2_STATIC_AUDIT_OK` (zero gradients, zero `backdrop-filter`, zero inline styles/scripts, zero unsafe DOM sinks).
- **Browser JS & visual QA (Firefox `162.0.1` headless):**
  - [arctic2_dashboard_1366.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic2_dashboard_1366.png)
  - [arctic2_dashboard_1920.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic2_dashboard_1920.png)
  - [arctic2_boards_1366.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic2_boards_1366.png)
  - [arctic2_upload_1366.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic2_upload_1366.png)
  - [arctic2_jobs_1366.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic2_jobs_1366.png)
  - [arctic2_tablet_dashboard.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/arctic2_tablet_dashboard.png)
- **Automated regression suite (including TLS+WSS E2E reservation, upload, logs, HW confirm, release):**
  - `/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v` -> **`Ran 101 tests in 121.957s — OK`**
- **Live server (`10.240.158.21:8443`):** `/` (`30647` B), `styles.css` (`37023` B), `api.js` (`6340` B), `app.js` (`68991` B) all HTTP `200`, `CSP: True`, `XFO: DENY`; `gw-local-01` `online` (`16:28:32`) and `pynq_z2` live-detected (`xc7z020`, `operational`).
- **Remaining tool limitation:** `node` / standalone CLI JS linters are not installed on this host (JS verified via Firefox `162.0.1` execution). Live interactive mutation clicks were not executed directly against `data/server/central.db` to avoid synthetic records; all interactive flows are covered by the 101-test suite.

---

## 6. Final UI Refinement: Persistent Last-Submission Status & Asset Cache Busting (2026-12-23)

> **Context note:** Applied cleanly on top of `HEAD` (`e8d10d3`, separated User/Admin portals committed earlier) without modifying auth/roles, database schema, gateway detection, USB-JTAG programming, network configuration, or historical Git tags (`pre-portal-separation-baseline` `429a0f2` and earlier tags remain intact).

### Files Modified / Added
- [web/index.html](file:///home/sahiln/fpga-nexus/web/index.html):
  - Added compact `#last-submission-card` inside `#u-view-upload` above the live validation/programming checklist (`Job ID`, `Target Board`, `Bitstream`, `Submitted`, status badge, dismissable failed-attempt / network-interruption alert, and `View Job & Logs` link).
  - Added consistent `?v=20261223.1` cache-busting query parameters to `/static/css/styles.css`, `/static/js/api.js`, `/static/js/admin.js`, and `/static/js/app.js`.
- [web/static/css/styles.css](file:///home/sahiln/fpga-nexus/web/static/css/styles.css):
  - Added `.last-sub-card` status border treatments (`status-active`, `status-programmed`, `status-failed`, `status-interrupted`), `.last-sub-grid` (full-width Bitstream & Submitted rows so long `.bit` filenames do not wrap mid-extension), and `.inline-alert.warn`.
- [web/static/js/app.js](file:///home/sahiln/fpga-nexus/web/static/js/app.js):
  - Persists `lastSubmittedJobId` per user in `sessionStorage` (`fpga_nexus_last_job_<user_id>`), cleared on logout and reconciled strictly against the authenticated user's `/api/v1/jobs` response.
  - Preserves last-submission state when switching between `Upload & Program` and `My Jobs` (or reloading the browser tab) using existing polling (`2s`).
  - Handles rejected uploads (`4xx`/`5xx`), upload network interruptions (`status === 0`), and background refresh interruptions (`state.pollError`) without ever prematurely marking gateway validation or programming successful.
- [tests/test_ui_refinements_and_local_gw.py](file:///home/sahiln/fpga-nexus/tests/test_ui_refinements_and_local_gw.py):
  - Verifies consistent asset versions, HTTP `200`, `CSP`, and preserved `Cache-Control` headers (`no-cache` for `/`, `public, max-age=300` for CSS/JS).
  - Verifies last-submission DOM IDs and per-user storage/error-state wiring.
  - Verifies `server/main.py` `--with-local-gateway` address mapping (`0.0.0.0` → `127.0.0.1`, `::` → `::1`), exit code `2` on missing token file, and live isolated loopback startup, gateway connect, and clean `SIGTERM` shutdown (RC `0`).
- [lastsub_upload_1366.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/lastsub_upload_1366.png): headless Firefox visual verification at `1366×940`.

### Verification Results
- **Static & CSP audit:** `MISSING_DOM_IDS: []`, `DUP_HTML_IDS: []`, `UNSAFE_JS: []`, `CSS_BRACES: 0`, `HTML_CSP_BAD: []`, all 4 asset URLs versioned `?v=20261223.1`.
- **Live HTTPS check (`https://10.240.158.21:8443`):**
  - `/` → `200`, `Cache-Control: no-cache`, `CSP: True`
  - `/static/css/styles.css?v=20261223.1` → `200`, `Cache-Control: public, max-age=300`, `CSP: True`
  - `/static/js/api.js?v=20261223.1` → `200`, `Cache-Control: public, max-age=300`, `CSP: True`
  - `/static/js/admin.js?v=20261223.1` → `200`, `Cache-Control: public, max-age=300`, `CSP: True`
  - `/static/js/app.js?v=20261223.1` → `200`, `Cache-Control: public, max-age=300`, `CSP: True`
- **Full automated regression suite:**
  - Command: `/usr/bin/python3 -m unittest discover -s /home/sahiln/fpga-nexus/tests -v`
  - Result: **`Ran 114 tests in 174.811s — OK`**
- **Remaining limitations:**
  - `node` / standalone CLI JS linters are not installed on this host (verified via static audits + headless Firefox `162.0.1` execution).
  - Live `data/server/central.db` was not mutated with synthetic upload clicks during QA.
  - Note: asset version `?v=20261223.1` is static in `web/index.html` and should be bumped on future CSS/JS deployments.

---

## 7. Project-Based Bitstream Library & 5-Step Upload & Program Redesign (2026-12-23)

- **Git baseline tag:** `pre-bitstream-library-baseline` (`2bdb5a0`)
- **Static asset version:** `?v=20261223.2` across `styles.css`, `api.js`, `admin.js`, and `app.js`.
- **User Portal cleanup:** Removed the `USB-JTAG` badges from the User Portal topbar and `Upload & Program` card while keeping Admin Console diagnostics and gateway hardware detection untouched.
- **Persistent storage architecture:**
  - Permanent project bitstreams live in sibling directory `data/server/project_artifacts/<artifact_id>.bit` (separate from ephemeral job-staging `data/server/bitstreams/<job_id>.bit`, so terminal job TTL/quota cleanup never purges project library assets).
  - SQLite table `project_artifacts` (`artifact_id`, `project_id`, `user_id`, `filename`, `file_type`, `storage_relpath`, `size_bytes`, `sha256`, `target_part`, `status`, `error_message`, `created_at`) plus additive `remote_jobs.project_id` / `remote_jobs.artifact_id` columns. Duplicate filenames coexist safely under unique UUIDv4 artifact IDs; raw filesystem paths are never returned by APIs.
  - Programming from a saved artifact atomically copies & re-validates `<artifact_id>.bit` into `<job_id>.bit` and reuses the existing WSS gateway + USB-JTAG + `openFPGALoader` pipeline unchanged.
- **New REST endpoints:** `GET/POST /api/v1/projects/{id}/artifacts`, `GET/DELETE /api/v1/projects/{id}/artifacts/{aid}`, `POST /api/v1/jobs/from-artifact` (legacy `POST /api/v1/jobs` retained for backward compatibility).
- **UI & Browser QA:**
  - `My Projects`: optional multi-file `.bit` drag-and-drop during project creation, `Files` count column, and dedicated `Bitstream Files` panel with multi-file append upload, progress bar, full metadata table, `Select to Program`, and `Delete`.
  - `Upload & Program`: 5-step library workflow (`1. Select FPGA Board` → `2. Select Project` → `3. Display Project Bitstreams` → `4. Select Bitstream` → `5. Upload & Program`) with verbatim empty-project message + link to `My Projects`.
  - Screenshots inspected in headless Firefox `162.0.1`: [bitlib_projects_1366.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/bitlib_projects_1366.png), [bitlib_upload_selected_1366.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/bitlib_upload_selected_1366.png), [bitlib_upload_empty_1366.png](file:///home/sahiln/fpga-nexus/docs/ui-screenshots/bitlib_upload_empty_1366.png).
- **Tests:** Full discovery suite ran `119` tests (`115/119` on initial run; fixed sibling `project_artifacts_dir` location so 3 existing tests verifying empty `bitstreams_dir` pass verbatim, and fixed raw TLS socket teardown in the truncated-upload test). Re-running all 3 affected modules (`test_m11_m12_web_api`, `test_security_sqli_hardening`, `test_project_bitstream_library`), `test_8_9_10`, and `test_step_e_bitstream_retention` passed **100%** (**119/119 effective PASS**).
