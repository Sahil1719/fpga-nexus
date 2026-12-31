"""Canonical remote-job state machines, transitions, and idempotency contracts (M24 P2.1).

Single source of truth shared by ``server/db.py``, ``server/app.py``,
``gateway/services/job_manager.py``, and ``gateway/services/remote_client.py``.

No hardware operations or database I/O live in this module.
"""

from __future__ import annotations

from enum import Enum
from typing import Dict, FrozenSet, Optional

DEFAULT_DISPATCH_ACK_TIMEOUT_SECONDS = 15
DEFAULT_MOCK_CLEANUP_TIMEOUT_SECONDS = 30


class JobType(str, Enum):
    """Canonical remote job types."""

    PROGRAM = "program"
    CLEANUP = "cleanup"


class ProgramJobStatus(str, Enum):
    """Explicit lifecycle states for ``job_type='program'``."""

    QUEUED = "queued"
    DISPATCHED = "dispatched"
    ACKNOWLEDGED = "acknowledged"
    VALIDATING = "validating"
    PROGRAMMING = "programming"
    PROGRAMMED = "programmed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class CleanupJobStatus(str, Enum):
    """Explicit lifecycle states for ``job_type='cleanup'``."""

    QUEUED = "queued"
    DISPATCHED = "dispatched"
    ACKNOWLEDGED = "acknowledged"
    CLEANING = "cleaning"
    VERIFYING_CLEAN = "verifying_clean"
    CLEANED = "cleaned"
    FAILED = "failed"
    NOT_SUPPORTED = "not_supported"
    QUARANTINED = "quarantined"
    INTERRUPTED = "interrupted"


# Forward-only legal transitions (terminal states map to empty sets).
PROGRAM_JOB_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    ProgramJobStatus.QUEUED.value: frozenset({
        ProgramJobStatus.DISPATCHED.value,
        ProgramJobStatus.CANCELLED.value,
        ProgramJobStatus.INTERRUPTED.value,
    }),
    ProgramJobStatus.DISPATCHED.value: frozenset({
        ProgramJobStatus.ACKNOWLEDGED.value,
        ProgramJobStatus.CANCELLED.value,
        ProgramJobStatus.INTERRUPTED.value,
        ProgramJobStatus.FAILED.value,
    }),
    ProgramJobStatus.ACKNOWLEDGED.value: frozenset({
        ProgramJobStatus.VALIDATING.value,
        ProgramJobStatus.CANCELLED.value,
        ProgramJobStatus.INTERRUPTED.value,
        ProgramJobStatus.FAILED.value,
    }),
    ProgramJobStatus.VALIDATING.value: frozenset({
        ProgramJobStatus.PROGRAMMING.value,
        ProgramJobStatus.FAILED.value,
        ProgramJobStatus.INTERRUPTED.value,
    }),
    ProgramJobStatus.PROGRAMMING.value: frozenset({
        ProgramJobStatus.PROGRAMMED.value,
        ProgramJobStatus.FAILED.value,
        ProgramJobStatus.INTERRUPTED.value,
    }),
    ProgramJobStatus.PROGRAMMED.value: frozenset(),
    ProgramJobStatus.FAILED.value: frozenset(),
    ProgramJobStatus.CANCELLED.value: frozenset(),
    ProgramJobStatus.INTERRUPTED.value: frozenset(),
}

CLEANUP_JOB_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    CleanupJobStatus.QUEUED.value: frozenset({
        CleanupJobStatus.DISPATCHED.value,
        CleanupJobStatus.FAILED.value,
        CleanupJobStatus.NOT_SUPPORTED.value,
        CleanupJobStatus.QUARANTINED.value,
        CleanupJobStatus.INTERRUPTED.value,
    }),
    CleanupJobStatus.DISPATCHED.value: frozenset({
        CleanupJobStatus.ACKNOWLEDGED.value,
        CleanupJobStatus.FAILED.value,
        CleanupJobStatus.NOT_SUPPORTED.value,
        CleanupJobStatus.QUARANTINED.value,
        CleanupJobStatus.INTERRUPTED.value,
    }),
    CleanupJobStatus.ACKNOWLEDGED.value: frozenset({
        CleanupJobStatus.CLEANING.value,
        CleanupJobStatus.FAILED.value,
        CleanupJobStatus.NOT_SUPPORTED.value,
        CleanupJobStatus.QUARANTINED.value,
        CleanupJobStatus.INTERRUPTED.value,
    }),
    CleanupJobStatus.CLEANING.value: frozenset({
        CleanupJobStatus.VERIFYING_CLEAN.value,
        CleanupJobStatus.FAILED.value,
        CleanupJobStatus.NOT_SUPPORTED.value,
        CleanupJobStatus.QUARANTINED.value,
        CleanupJobStatus.INTERRUPTED.value,
    }),
    CleanupJobStatus.VERIFYING_CLEAN.value: frozenset({
        CleanupJobStatus.CLEANED.value,
        CleanupJobStatus.FAILED.value,
        CleanupJobStatus.QUARANTINED.value,
        CleanupJobStatus.INTERRUPTED.value,
    }),
    CleanupJobStatus.CLEANED.value: frozenset(),
    CleanupJobStatus.FAILED.value: frozenset(),
    CleanupJobStatus.NOT_SUPPORTED.value: frozenset(),
    CleanupJobStatus.QUARANTINED.value: frozenset(),
    CleanupJobStatus.INTERRUPTED.value: frozenset(),
}

PROGRAM_TERMINAL_STATUSES: FrozenSet[str] = frozenset({
    ProgramJobStatus.PROGRAMMED.value,
    ProgramJobStatus.FAILED.value,
    ProgramJobStatus.CANCELLED.value,
    ProgramJobStatus.INTERRUPTED.value,
})
PROGRAM_ACTIVE_STATUSES: FrozenSet[str] = frozenset({
    ProgramJobStatus.QUEUED.value,
    ProgramJobStatus.DISPATCHED.value,
    ProgramJobStatus.ACKNOWLEDGED.value,
    ProgramJobStatus.VALIDATING.value,
    ProgramJobStatus.PROGRAMMING.value,
})
PROGRAM_INFLIGHT_STATUSES: FrozenSet[str] = frozenset({
    ProgramJobStatus.DISPATCHED.value,
    ProgramJobStatus.ACKNOWLEDGED.value,
    ProgramJobStatus.VALIDATING.value,
    ProgramJobStatus.PROGRAMMING.value,
})
PROGRAM_CANCELLABLE_STATUSES: FrozenSet[str] = frozenset({
    ProgramJobStatus.QUEUED.value,
    ProgramJobStatus.DISPATCHED.value,
    ProgramJobStatus.ACKNOWLEDGED.value,
})

CLEANUP_TERMINAL_STATUSES: FrozenSet[str] = frozenset({
    CleanupJobStatus.CLEANED.value,
    CleanupJobStatus.FAILED.value,
    CleanupJobStatus.NOT_SUPPORTED.value,
    CleanupJobStatus.QUARANTINED.value,
    CleanupJobStatus.INTERRUPTED.value,
})
CLEANUP_ACTIVE_STATUSES: FrozenSet[str] = frozenset({
    CleanupJobStatus.QUEUED.value,
    CleanupJobStatus.DISPATCHED.value,
    CleanupJobStatus.ACKNOWLEDGED.value,
    CleanupJobStatus.CLEANING.value,
    CleanupJobStatus.VERIFYING_CLEAN.value,
})
CLEANUP_INFLIGHT_STATUSES: FrozenSet[str] = frozenset({
    CleanupJobStatus.DISPATCHED.value,
    CleanupJobStatus.ACKNOWLEDGED.value,
    CleanupJobStatus.CLEANING.value,
    CleanupJobStatus.VERIFYING_CLEAN.value,
})

ALL_ACTIVE_JOB_STATUSES: FrozenSet[str] = PROGRAM_ACTIVE_STATUSES | CLEANUP_ACTIVE_STATUSES
ALL_INFLIGHT_JOB_STATUSES: FrozenSet[str] = PROGRAM_INFLIGHT_STATUSES | CLEANUP_INFLIGHT_STATUSES
ALL_TERMINAL_JOB_STATUSES: FrozenSet[str] = PROGRAM_TERMINAL_STATUSES | CLEANUP_TERMINAL_STATUSES
ALL_JOB_STATUSES: FrozenSet[str] = ALL_ACTIVE_JOB_STATUSES | ALL_TERMINAL_JOB_STATUSES

# Statuses the gateway is permitted to report (queued and dispatched are server-owned).
ALLOWED_GATEWAY_PROGRAM_STATUSES: FrozenSet[str] = frozenset({
    ProgramJobStatus.ACKNOWLEDGED.value,
    ProgramJobStatus.VALIDATING.value,
    ProgramJobStatus.PROGRAMMING.value,
    ProgramJobStatus.PROGRAMMED.value,
    ProgramJobStatus.FAILED.value,
    ProgramJobStatus.CANCELLED.value,
    ProgramJobStatus.INTERRUPTED.value,
})
ALLOWED_GATEWAY_CLEANUP_STATUSES: FrozenSet[str] = frozenset({
    CleanupJobStatus.ACKNOWLEDGED.value,
    CleanupJobStatus.CLEANING.value,
    CleanupJobStatus.VERIFYING_CLEAN.value,
    CleanupJobStatus.CLEANED.value,
    CleanupJobStatus.FAILED.value,
    CleanupJobStatus.NOT_SUPPORTED.value,
    CleanupJobStatus.QUARANTINED.value,
    CleanupJobStatus.INTERRUPTED.value,
})
ALLOWED_GATEWAY_JOB_STATUSES: FrozenSet[str] = (
    ALLOWED_GATEWAY_PROGRAM_STATUSES | ALLOWED_GATEWAY_CLEANUP_STATUSES
)


def normalize_job_type(raw: object) -> str:
    """Normalize and validate ``job_type`` (fail closed on unknown types)."""
    val = str(raw or "").strip().lower()
    if val == JobType.PROGRAM.value:
        return JobType.PROGRAM.value
    if val == JobType.CLEANUP.value:
        return JobType.CLEANUP.value
    raise ValueError(f"Unsupported job_type: {raw!r}")


def transition_table_for_job_type(job_type: object) -> Dict[str, FrozenSet[str]]:
    jt = normalize_job_type(job_type)
    return PROGRAM_JOB_TRANSITIONS if jt == JobType.PROGRAM.value else CLEANUP_JOB_TRANSITIONS


def is_valid_job_transition(job_type: object, current_status: object, target_status: object) -> bool:
    """Return True iff ``current_status -> target_status`` is legal for ``job_type``."""
    try:
        table = transition_table_for_job_type(job_type)
    except ValueError:
        return False
    cur = str(current_status or "").strip().lower()
    tgt = str(target_status or "").strip().lower()
    return tgt in table.get(cur, frozenset())


def validate_job_transition(job_type: object, current_status: object, target_status: object) -> str:
    """Validate and return normalized ``target_status``, else raise ``ValueError``."""
    jt = normalize_job_type(job_type)
    cur = str(current_status or "").strip().lower()
    tgt = str(target_status or "").strip().lower()
    table = transition_table_for_job_type(jt)
    if cur not in table:
        raise ValueError(f"Unknown current status '{cur}' for job_type '{jt}'")
    if tgt not in table[cur]:
        raise ValueError(f"Illegal {jt} job transition '{cur}' -> '{tgt}'")
    return tgt


def is_terminal_job_status(job_type: object, status: object) -> bool:
    jt = normalize_job_type(job_type)
    st = str(status or "").strip().lower()
    if jt == JobType.PROGRAM.value:
        return st in PROGRAM_TERMINAL_STATUSES
    return st in CLEANUP_TERMINAL_STATUSES


def is_allowed_gateway_status(job_type: object, status: object) -> bool:
    try:
        jt = normalize_job_type(job_type)
    except ValueError:
        return False
    st = str(status or "").strip().lower()
    if jt == JobType.PROGRAM.value:
        return st in ALLOWED_GATEWAY_PROGRAM_STATUSES
    return st in ALLOWED_GATEWAY_CLEANUP_STATUSES


def build_idempotency_key(
    job_type: object,
    board_id: str,
    *,
    job_id: Optional[str] = None,
    cleanup_cycle_id: Optional[str] = None,
) -> str:
    """Construct the canonical deterministic ``idempotency_key`` for a remote job."""
    jt = normalize_job_type(job_type)
    bid = str(board_id or "").strip().lower()
    if not bid:
        raise ValueError("board_id is required to build idempotency_key")
    if jt == JobType.PROGRAM.value:
        jid = str(job_id or "").strip()
        if not jid:
            raise ValueError("job_id is required to build program idempotency_key")
        return f"prog:{bid}:{jid}"
    cid = str(cleanup_cycle_id or "").strip()
    if not cid:
        raise ValueError("cleanup_cycle_id is required to build cleanup idempotency_key")
    return f"cleanup:{bid}:{cid}"
