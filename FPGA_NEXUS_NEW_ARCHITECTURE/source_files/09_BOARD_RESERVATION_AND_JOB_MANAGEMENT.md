---
title: Board Reservation & Job Management
subtitle: Preventing Collisions Between Multiple Users With Reservations, Partial Unique Indexes, FIFO Queues, and 6-Axis State
label: Document 09 · Reservations & Jobs
doc_id: FNX-NA-09
version: 1.0
date: 2026-12-22
status: COMPLETED AND VERIFIED
extra: DB Engine=SQLite WAL (ACID); Active Reserve Guard=Partial UNIQUE Index; Queue Policy=Per-Board FIFO; Release Guard=Blocked if job active
summary: Explains how FPGA Nexus lets dozens of students share one physical PYNQ-Z2 safely without anyone overwriting someone else's design mid-test. Covers the 6-axis board state model, reservation state machine, job lifecycle, TTL expiry, and fault recovery.
highlights: Simultaneous Prog|Impossible (3 Locks)|PASS; Reservation TTL|1–86400 s|PASS; Release While Busy|Blocked (409)|PASS; Expiry Sweep|Auto Background|PASS
---

# The Shared Lab Room Analogy

Think of a physical PYNQ-Z2 like a single study room with one whiteboard. If two students barge in at the same time, one erases the other's equations mid-sentence. FPGA Nexus solves this with **three layers of protection**:

- **Layer 1 — Booking Desk (Central Server SQLite):** Only one student can hold an active reservation on `pynq_z2` at a time. A database-level **partial unique index** makes double-booking physically impossible even during two simultaneous clicks!
- **Layer 2 — Queue Ticket Counter (Gateway FIFO):** Within a reservation, programming jobs wait in strict first-in, first-out (`rowid ASC`) order per board.
- **Layer 3 — Door Deadbolt (`threading.Lock` + `fcntl.flock`):** Before invoking `openFPGALoader`, the gateway grabs both an in-process thread lock and an OS file lock. Even a local technician running the CLI cannot collide with a remote job!

# Six-Axis Board State Model (ADR-008)

USB cable detection alone never means a board is "free"! Both `BoardManager` and `CentralStore` track **six independent axes**:

| Axis | Possible Values | Why Kept Separate? |
|---|---|---|
| `hardware_detected` | `true` / `false` | USB VID:PID (`0403:6010`) **and** JTAG model (`xc7z020`) both matched. |
| `operational_status` | `operational`, `offline`, `fault` | Gateway disconnected or last hardware failure overrides detection. |
| `reservation_state` | `unreserved`, `reserved` | Tracks active owner, `created_at`, and `expires_at` TTL. |
| `programming_state` | `idle`, `programming` | Indicates `openFPGALoader` is actively running right now. |
| `error_state` | `null` or `{code, message}` | Preserves explicit fault reason for debugging and UI alerts. |
| `availability` (derived) | `busy` > `unavailable` > `reserved` > `available` | Single priority rule so UI and API always agree. |

# Board Reservation State Machine

[[DIAGRAM:08_board_reservation_state_machine|Figure 9.1 — Board availability and reservation state transitions protected by SQLite partial unique index.]]

```sql:server/db.py (partial unique index enforcing single owner)
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_reservation_per_board
    ON reservations(board_id) WHERE status = 'active';
```

- **Reserve:** Allowed only when `availability == 'available'`. Second user receives HTTP `409 already_reserved`.
- **Submit job:** Requires an active reservation owned by the caller (else `403 reservation_required` or `403 not_reservation_owner`).
- **Release:** Blocked while a job is `queued`, `dispatched`, `validating`, or `programming` (`409 board_busy`). Once idle, owner or admin can release cleanly.
- **Auto-expiry:** Background sweep (`_sweep_loop`) expires reservations past `expires_at`, freeing the board automatically if a student forgets to log out!

# Programming Job Lifecycle

[[DIAGRAM:09_programming_job_lifecycle|Figure 9.2 — Canonical programming job lifecycle (separate from hardware_test_status).]]

- **`queued`:** Stored in DB and awaiting dispatch (stays safely queued if gateway is temporarily offline!).
- **`dispatched`:** Server sent `job_assign` over WSS outbox to gateway.
- **`validating`:** Gateway is downloading `.bit`, re-hashing SHA-256, and verifying header/part.
- **`programming`:** Exclusive lock held; `openFPGALoader` is writing XC7Z020 SRAM.
- **`programmed`:** `openFPGALoader` exited `0`; `hardware_test_status` stays `requires_user_confirmation`.
- **`failed`:** Any validation, USB/JTAG, exit-code, or timeout error; lock always released in `finally`.
- **`cancelled`:** Permitted **only** while `queued` (cannot cancel mid-SRAM write or completed jobs).

# Note on Legacy SSH Auto-Termination Hooks

In the existing `server/db.py`, `release_board()` and `expire_reservations()` still call `terminate_board_ssh_sessions()` for backward compatibility with the deprecated SSH code. Those calls are harmless no-ops when no SSH sessions exist and will be removed cleanly when deprecated SSH tables are retired.
