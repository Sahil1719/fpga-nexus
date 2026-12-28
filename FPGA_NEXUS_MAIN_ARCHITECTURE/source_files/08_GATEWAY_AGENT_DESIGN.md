---
title: Gateway Agent Design
subtitle: Modular Python Architecture Inside gateway/ — Hardware Detection, Queues, Locks, and Remote Client
label: Document 08 · Gateway Agent
doc_id: FNX-NA-08
version: 1.0
date: 2026-12-22
status: COMPLETED AND VERIFIED (CORE)
extra: Entrypoint=gateway/agent.py; Storage=data/gateway.db (SQLite WAL); Audit Log=data/logs/programming.log (JSONL); Deprecated Module=gateway/services/ssh_coordinator.py
summary: Inside the lightweight Python gateway agent running on the HP 280 Pro G4 SFF. Covers every module, CLI subcommand, locking pattern, crash-recovery step, and structured logging format — plus real Python excerpts from the repository.
highlights: Locking|Thread + flock|PASS; Subprocess Mode|shell=False + killpg|PASS; Job Persistence|SQLite WAL FIFO|PASS; USB Pinning|busdev + serial|IMPLEMENTED
---

# Meet the Modules Inside `gateway/`

Think of the gateway agent like a small post-office sorting room with four specialists who never step on each other's toes: a **receptionist** (`GatewayRemoteClient`), a **whiteboard keeper** (`BoardManager`), a **ticket queue manager** (`GatewayJobManager`), and a **certified technician** (`FPGAProgrammer`) assisted by a **scanner** (`detector.py`).

[[DIAGRAM:05_gateway_software_architecture|Figure 8.1 — Internal module layout of gateway/ (deprecated ssh_coordinator.py excluded from active flow).]]

# Module Responsibilities

| Module | File | Role | Status |
|---|---|---|---|
| CLI Entrypoint | `gateway/agent.py` | Subcommands: `scan`, `boards`, `validate`, `program`, `jobs`, `board-status`, `run-agent` | COMPLETED AND VERIFIED |
| Config | `gateway/config.py` | Paths (`data/jobs`, `locks`, `logs`, `gateway.db`), allowed dirs, `120 s` timeout | COMPLETED AND VERIFIED |
| Hardware Scanner | `gateway/hardware/detector.py` | Runs `lsusb` (`0403:6010`) + `openFPGALoader --detect`, strips `\x00` bytes | COMPLETED AND VERIFIED |
| Programmer | `gateway/services/programmer.py` | Board allowlist, `.bit` check, dual lock, `shell=False` execution, JSONL audit | COMPLETED AND VERIFIED |
| Job Manager | `gateway/services/job_manager.py` | SQLite WAL FIFO queue per board, lifecycle logs, cancel, crash recovery | COMPLETED AND VERIFIED |
| Board Manager | `gateway/services/board_manager.py` | 6-axis state DB (`hardware`, `ops`, `avail`, `reserve`, `prog`, `error`) | COMPLETED AND VERIFIED |
| Remote Client | `gateway/services/remote_client.py` | Outbound WSS + HTTPS `.bit` fetch, single-thread outbox, exponential reconnect | COMPLETED AND VERIFIED |
| SSH Coordinator | `gateway/services/ssh_coordinator.py` | Removed in Step D (tag `pre-step-d-baseline` keeps backup) | DEPRECATED |

# Real Code Excerpt: Dual Per-Board Locking

```python:gateway/services/programmer.py (dual lock excerpt)
@contextmanager
def acquire_board_lock(board_id: str, locks_dir: Path) -> Iterator[None]:
    """Acquire non-blocking in-process + cross-process exclusive lock."""
    locks_dir.mkdir(parents=True, exist_ok=True)
    proc_lock = _get_process_lock(board_id)
    if not proc_lock.acquire(blocking=False):
        raise BoardBusyError(f"Board '{board_id}' is currently locked by another job")
    lock_file = locks_dir / f"{board_id}.lock"
    fh = lock_file.open("a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()
        proc_lock.release()
```

Why **two** locks? `threading.Lock` stops two threads inside the **same** Python process from racing; `fcntl.flock(LOCK_EX | LOCK_NB)` stops two **separate** processes (for example, a manual CLI run colliding with `run-agent`) from touching the same JTAG cable simultaneously!

# Running the Gateway Agent CLI

```terminal:Common gateway.agent commands (use system /usr/bin/python3)
# Default hardware scan (USB + JTAG JSON banner)
/usr/bin/python3 -m gateway.agent scan

# List allowlisted board profiles
/usr/bin/python3 -m gateway.agent boards

# Validate a bitstream without touching hardware
/usr/bin/python3 -m gateway.agent validate \
  --board pynq_z2 \
  --bitstream projects/pynq_blink/nexus_blink.bit

# Inspect & refresh 6-axis board state
/usr/bin/python3 -m gateway.agent board-status --board pynq_z2 --refresh

# View local FIFO job history
/usr/bin/python3 -m gateway.agent jobs list --limit 20

# Connect outbound to central server over TLS WSS
/usr/bin/python3 -m gateway.agent run-agent \
  --server-ws wss://127.0.0.1:8443/ws/gateway \
  --gateway-id gw-hp280-01 \
  --token "<GATEWAY_BEARER_TOKEN>" \
  --ca-cert data/server/tls/server.crt
```

# Crash Recovery & NUL-Byte Sanitization

- **Startup recovery (`recover_interrupted_jobs()`):** If power fails mid-programming, jobs stuck in `validating` or `programming` are marked `failed` with an explicit error reason on agent startup instead of freezing forever.
- **NUL-byte sanitization:** Early M3/M5 live runs discovered `openFPGALoader` occasionally emits `\x00` bytes on stdout. Both `programmer.py` and `detector.py` strip `\x00` so JSON and SQLite records remain clean.
- **Structured audit log (`data/logs/programming.log`):** One JSON object per line recording `job_id`, `board_id`, `bitstream_sha256`, `duration_ms`, `return_code`, `status`, and UTC `timestamp`.
