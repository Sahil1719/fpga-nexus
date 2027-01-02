"""Milestone 6 (hardened): Outbound authenticated gateway-to-server remote client.

Security & reliability architecture:
- Initiates OUTBOUND ``wss://`` control connection + ``https://`` bitstream download.
- Requires NO open inbound ports on the gateway PC.
- Authenticates using a Bearer gateway token.
- Verifies downloaded bitstream byte size and SHA-256 before enqueueing in GatewayJobManager.
- Strict per-board FIFO pipeline: intake thread downloads & enqueues in arrival order,
  and a single per-board executor thread runs jobs sequentially so one physical FPGA
  never receives simultaneous programming requests.
- Non-hardware/user validation errors and ``board_busy`` NEVER poison board state to ``fault``.
- Supports typed ``job_assign``, ``job_cancel``, and ``board_scan`` messages ONLY —
  zero shell execution capability.
- Cleans up staged ``data/jobs/{job_id}.bit`` artifacts after completion (configurable).
- Single-thread SSL socket ownership via ``_outbox`` queue + exponential backoff reconnect.
"""

from __future__ import annotations

import hashlib
import os
import queue
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Mapping, Optional, Set
from urllib.parse import urlparse

from common.baselines import GoldenBaselineSpec, load_baseline_registry
from common.jobs import JobType, build_idempotency_key
from common.security import is_loopback_host, redact_secret
from common.ws import WebSocketError, connect_ws
from gateway.config import GatewayConfig
from gateway.services.board_manager import BoardManager, BoardStateError
from gateway.services.cleanup import (
    CleanupDispatcher,
    CleanupRequest,
    CleanupStatus,
    CleanupTrigger,
)
from gateway.services.job_manager import (
    GatewayJobManager,
    JobManagerError,
    JobNotFoundError,
    JobValidationError,
)
from gateway.services.programmer import NON_FAULT_ERROR_CODES

PROTOCOL_VERSION = 2
MAX_CONTINUITY_ENTRIES = 256
SAFE_JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
SAFE_BOARD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
SAFE_BOOT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
SAFE_DOWNLOAD_PATH_RE = re.compile(r"^/api/v1/gateway/jobs/[A-Za-z0-9][A-Za-z0-9_-]{0,63}/bitstream$")


def _validate_raw_boot_id(raw: object) -> str:
    if (
        not isinstance(raw, str)
        or not raw
        or raw != raw.strip()
        or CTRL_CHARS_RE.search(raw)
        or not SAFE_BOOT_ID_RE.match(raw)
    ):
        raise ValueError("Invalid gateway_boot_id format")
    return raw


def _valid_raw_str(raw: object, max_len: int = 256) -> bool:
    return (
        isinstance(raw, str)
        and bool(raw)
        and len(raw) <= max_len
        and raw == raw.strip()
        and not CTRL_CHARS_RE.search(raw)
    )


def _http_base_from_ws(ws_url: str) -> str:
    parsed = urlparse(ws_url)
    scheme = "https" if parsed.scheme == "wss" else "http"
    return f"{scheme}://{parsed.netloc}"


class GatewayRemoteClient:
    """Persistent outbound WSS agent bridging the central server to local gateway services."""

    def __init__(
        self,
        *,
        server_ws_url: str,
        gateway_id: str,
        gateway_token: str,
        board_manager: BoardManager,
        job_manager: GatewayJobManager,
        config: Optional[GatewayConfig] = None,
        ca_cert: Optional[Path] = None,
        heartbeat_interval: float = 10.0,
        reconnect_initial: float = 0.2,
        reconnect_max: float = 15.0,
        allow_insecure_ws: bool = False,
        cleanup_dispatcher: Optional[CleanupDispatcher] = None,
        baseline_registry: Optional[Mapping[str, GoldenBaselineSpec]] = None,
        gateway_boot_id: Optional[str] = None,
    ) -> None:
        parsed_ws = urlparse(server_ws_url)
        if parsed_ws.scheme == "ws" and not is_loopback_host(parsed_ws.hostname or "") and not allow_insecure_ws:
            raise ValueError(
                f"Refusing insecure ws:// connection to non-loopback host '{parsed_ws.hostname}'. "
                "Use wss:// with a trusted CA certificate."
            )
        self.server_ws_url = server_ws_url
        self.http_base = _http_base_from_ws(server_ws_url)
        self.gateway_id = gateway_id
        self.gateway_token = gateway_token
        self.board_manager = board_manager
        self.job_manager = job_manager
        self.config = config or GatewayConfig()
        self.config.ensure_dirs()
        self.heartbeat_interval = heartbeat_interval
        self.reconnect_initial = reconnect_initial
        self.reconnect_max = reconnect_max
        # Ephemeral per-process boot ID: survives central-server restarts, changes on gateway restart.
        self.gateway_boot_id = (
            _validate_raw_boot_id(gateway_boot_id)
            if gateway_boot_id is not None
            else uuid.uuid4().hex
        )
        self.gateway_started_at = datetime.now(timezone.utc).isoformat()
        self.register_ack_timeout = 10.0
        self.cleanup_dispatcher = cleanup_dispatcher if cleanup_dispatcher is not None else CleanupDispatcher()
        self.baseline_registry = baseline_registry if baseline_registry is not None else load_baseline_registry()
        self._job_meta_map: Dict[str, Dict[str, Optional[str]]] = {}
        self._state_lock = threading.Lock()
        self._registered = False
        self._recovery_mode = True
        self._post_recovery_scan_pending = False

        self.ssl_context: Optional[ssl.SSLContext] = None
        if server_ws_url.startswith("wss://") or ca_cert is not None:
            ctx = ssl.create_default_context(cafile=str(ca_cert) if ca_cert else None)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            self.ssl_context = ctx

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._outbox: "queue.Queue[Dict[str, object]]" = queue.Queue(maxsize=512)
        self.connected_event = threading.Event()
        self.connection_count = 0

        # Per-board FIFO intake & execution coordination (zero simultaneous programming per board)
        self._pipeline_lock = threading.Lock()
        self._intake_queues: Dict[str, "queue.Queue[Optional[Dict[str, object]]]"] = {}
        self._intake_threads: Dict[str, threading.Thread] = {}
        self._exec_wake: Dict[str, threading.Event] = {}
        self._exec_threads: Dict[str, threading.Thread] = {}
        self._cancelled_jobs: Set[str] = set()
        self._active_prog_boards: Set[str] = set()
        self._job_board_map: Dict[str, str] = {}
        self._scan_lock = threading.Lock()

    def _enqueue(self, msg: Dict[str, object]) -> None:
        try:
            self._outbox.put_nowait(msg)
        except queue.Full:
            # Drop oldest message only under severe flooding so gateway never OOMs.
            try:
                self._outbox.get_nowait()
                self._outbox.put_nowait(msg)
            except (queue.Empty, queue.Full):
                pass

    def _drain_outbox(self, ws) -> None:
        while True:
            try:
                outbound = self._outbox.get_nowait()
            except queue.Empty:
                break
            ws.send_json(outbound)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name=f"gw-remote-{self.gateway_id}", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        with self._pipeline_lock:
            intake_qs = list(self._intake_queues.values())
            exec_evs = list(self._exec_wake.values())
            worker_threads = list(self._intake_threads.values()) + list(self._exec_threads.values())
        for q in intake_qs:
            q.put(None)
        for ev in exec_evs:
            ev.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        for t in worker_threads:
            t.join(timeout=min(timeout, 2.0))
        with self._pipeline_lock:
            self._intake_queues.clear()
            self._intake_threads.clear()
            self._exec_wake.clear()
            self._exec_threads.clear()
        self.connected_event.clear()

    def _ext_for_board(self, board_id: str) -> str:
        get_inst = getattr(self.board_manager, "get_instance", None)
        inst = get_inst(board_id) if callable(get_inst) else None
        if inst is not None and getattr(inst, "profile", None) is not None:
            exts = getattr(inst.profile, "allowed_extensions", None) or (".bit",)
            return str(exts[0]).lower()
        return ".bin" if str(board_id or "").lower().startswith("vicharak_shrike") else ".bit"

    def _artifact_path(self, job_id: str, ext: str = ".bit") -> Path:
        safe_ext = ext if ext in (".bit", ".bin") else ".bit"
        return self.config.jobs_dir / f"{job_id}{safe_ext}"

    def _cleanup_artifact(self, job_id: str, *, force: bool = False) -> None:
        if not force and not self.config.cleanup_job_artifacts:
            return
        if not SAFE_JOB_ID_RE.match(job_id):
            return
        for suffix in (".bit", ".bit.part", ".bin", ".bin.part"):
            p = self.config.jobs_dir / f"{job_id}{suffix}"
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    def _download_bitstream(self, job_id: str, download_path: str, expected_sha256: str, *, ext: str = ".bit") -> Path:
        if not SAFE_JOB_ID_RE.match(job_id):
            raise ValueError("Invalid job_id format")
        if not SAFE_DOWNLOAD_PATH_RE.match(download_path):
            raise ValueError("Disallowed bitstream download path")

        safe_ext = ext if ext in (".bit", ".bin") else ".bit"
        url = f"{self.http_base}{download_path}"
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {self.gateway_token}"},
            method="GET",
        )
        final_path = self._artifact_path(job_id, safe_ext)
        tmp_path = self.config.jobs_dir / f"{job_id}{safe_ext}.part"
        digest = hashlib.sha256()
        total = 0

        try:
            with urllib.request.urlopen(req, context=self.ssl_context, timeout=60) as resp:
                with tmp_path.open("wb") as fh:
                    while True:
                        with self._pipeline_lock:
                            if job_id in self._cancelled_jobs:
                                raise RuntimeError("job_cancelled")
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > self.config.max_bitstream_bytes:
                            raise ValueError("Downloaded bitstream exceeds maximum size limit")
                        digest.update(chunk)
                        fh.write(chunk)
            computed = digest.hexdigest()
            if computed.lower() != expected_sha256.strip().lower():
                raise ValueError(
                    f"SHA-256 mismatch on download: expected {expected_sha256}, got {computed}"
                )
            os.replace(tmp_path, final_path)
            return final_path
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def _ensure_board_pipeline(self, board_id: str) -> None:
        with self._pipeline_lock:
            if board_id not in self._intake_queues:
                iq: "queue.Queue[Optional[Dict[str, object]]]" = queue.Queue(maxsize=64)
                self._intake_queues[board_id] = iq
                it = threading.Thread(
                    target=self._intake_loop,
                    args=(board_id, iq),
                    name=f"gw-intake-{board_id}",
                    daemon=True,
                )
                self._intake_threads[board_id] = it
                it.start()
            if board_id not in self._exec_wake:
                ev = threading.Event()
                self._exec_wake[board_id] = ev
                et = threading.Thread(
                    target=self._exec_loop,
                    args=(board_id, ev),
                    name=f"gw-exec-{board_id}",
                    daemon=True,
                )
                self._exec_threads[board_id] = et
                et.start()

    def _emit_failed_result(
        self,
        job_id: str,
        board_id: str,
        error_code: str,
        error_message: str,
        *,
        status: str = "failed",
        job_type: str = "program",
        idempotency_key: Optional[str] = None,
        cleanup_cycle_id: Optional[str] = None,
    ) -> None:
        result: Dict[str, object] = {
            "job_id": job_id,
            "board_id": board_id,
            "job_type": job_type,
            "status": status,
            "hardware_test_status": "not_run",
            "error": {"code": error_code, "message": error_message},
        }
        if idempotency_key:
            result["idempotency_key"] = idempotency_key
        if cleanup_cycle_id:
            result["cleanup_cycle_id"] = cleanup_cycle_id
        self._enqueue(
            {
                "type": "job_result",
                "job_id": job_id,
                "board_id": board_id,
                "job_type": job_type,
                "idempotency_key": idempotency_key,
                "cleanup_cycle_id": cleanup_cycle_id,
                "result": result,
            }
        )

    def _emit_job_ack(
        self,
        *,
        job_id: str,
        idempotency_key: str,
        board_id: str,
        cleanup_cycle_id: Optional[str] = None,
        duplicate: bool = False,
    ) -> None:
        msg: Dict[str, object] = {
            "type": "job_ack",
            "job_id": job_id,
            "idempotency_key": idempotency_key,
            "board_id": board_id,
            "gateway_boot_id": self.gateway_boot_id,
            "accepted": True,
            "duplicate": bool(duplicate),
        }
        if cleanup_cycle_id:
            msg["cleanup_cycle_id"] = cleanup_cycle_id
        self._enqueue(msg)

    def _is_locally_cancelled(self, job_id: str) -> bool:
        try:
            row = self.job_manager.get_job(job_id)
        except JobNotFoundError:
            return False
        return str(row.get("status") or "") == "cancelled"

    def _intake_job(self, msg: Dict[str, object]) -> None:
        job_id = str(msg.get("job_id") or "").strip()
        board_id = str(msg.get("board_id") or "").strip()
        sha256 = str(msg.get("sha256") or "").strip()
        download_path = str(msg.get("download_path") or "").strip()
        idem_key = str(msg.get("idempotency_key") or "").strip() or (
            build_idempotency_key(JobType.PROGRAM.value, board_id, job_id=job_id)
            if (job_id and board_id)
            else ""
        )

        if not SAFE_JOB_ID_RE.match(job_id) or not SAFE_BOARD_ID_RE.match(board_id):
            self._emit_failed_result(job_id or "invalid", board_id or "invalid", "invalid_assign", "Malformed job_assign IDs")
            return

        with self._pipeline_lock:
            if job_id in self._cancelled_jobs:
                self._cancelled_jobs.discard(job_id)
                self._cleanup_artifact(job_id, force=True)
                self._emit_failed_result(job_id, board_id, "cancelled", "Job cancelled before download", status="cancelled", idempotency_key=idem_key)
                return
        # If _handle_job_cancel already transitioned the durable acknowledged row to cancelled, stop silently.
        if self._is_locally_cancelled(job_id):
            self._cleanup_artifact(job_id, force=True)
            return

        try:
            self._enqueue({
                "type": "job_update",
                "job_id": job_id,
                "board_id": board_id,
                "job_type": JobType.PROGRAM.value,
                "idempotency_key": idem_key,
                "status": "validating",
                "note": "Downloading and verifying bitstream",
            })
            bit_path = self._download_bitstream(job_id, download_path, sha256, ext=self._ext_for_board(board_id))

            with self._pipeline_lock:
                if job_id in self._cancelled_jobs:
                    self._cancelled_jobs.discard(job_id)
                    self._cleanup_artifact(job_id, force=True)
                    self._emit_failed_result(job_id, board_id, "cancelled", "Job cancelled before execution", status="cancelled", idempotency_key=idem_key)
                    return
            if self._is_locally_cancelled(job_id):
                self._cleanup_artifact(job_id, force=True)
                return

            meta: Dict[str, object] = {}
            get_inst = getattr(self.board_manager, "get_instance", None)
            inst = get_inst(board_id) if callable(get_inst) else None
            if inst is None:
                inv = getattr(self.board_manager, "inventory", None)
                if isinstance(inv, dict):
                    inst = inv.get(board_id)
            if inst is not None:
                if getattr(inst, "usb_path", None):
                    meta["usb_path"] = str(inst.usb_path)
                if getattr(inst, "ftdi_serial", None):
                    meta["ftdi_serial"] = str(inst.ftdi_serial)
            for k in ("busdev_num", "ftdi_serial", "usb_path"):
                if msg.get(k):
                    meta[k] = str(msg[k])

            # Enqueue in FIFO store FIRST — NEVER mark board busy before enqueueing!
            self.job_manager.submit_job(
                board_id,
                str(bit_path),
                job_id=job_id,
                expected_sha256=sha256,
                requested_by="remote-server",
                metadata=meta,
                validate_immediately=True,
                record_rejected=True,
                idempotency_key=idem_key,
                gateway_boot_id=self.gateway_boot_id,
            )
        except JobValidationError as exc:
            self._cleanup_artifact(job_id, force=True)
            if exc.code == "duplicate_job_id" and self._is_locally_cancelled(job_id):
                return
            if self.job_manager.fail_acknowledged_job(job_id, error_code=exc.code, error_message=exc.message, status="failed"):
                self._emit_failed_result(job_id, board_id, exc.code, exc.message, idempotency_key=idem_key)
                return
            # Do NOT poison board_manager operational_status on user validation errors!
            self._emit_failed_result(job_id, board_id, exc.code, exc.message, idempotency_key=idem_key)
            return
        except Exception as exc:
            self._cleanup_artifact(job_id, force=True)
            if str(exc) == "job_cancelled":
                with self._pipeline_lock:
                    self._cancelled_jobs.discard(job_id)
                self._emit_failed_result(job_id, board_id, "cancelled", "Job cancelled during download", status="cancelled", idempotency_key=idem_key)
            else:
                msg_err = redact_secret(str(exc), self.gateway_token)
                self.job_manager.fail_acknowledged_job(job_id, error_code="gateway_transfer_error", error_message=msg_err, status="interrupted")
                self._emit_failed_result(
                    job_id,
                    board_id,
                    "gateway_transfer_error",
                    msg_err,
                    status="interrupted",
                    idempotency_key=idem_key,
                )
            return

        # Signal single per-board FIFO executor thread.
        with self._pipeline_lock:
            ev = self._exec_wake.get(board_id)
        if ev is not None:
            ev.set()

    def _is_registered(self) -> bool:
        with self._state_lock:
            return self._registered

    def _is_in_recovery(self) -> bool:
        with self._state_lock:
            return self._recovery_mode

    def _is_passive_for_board(self, board_id: str) -> bool:
        """Keep all boards passive during recovery; keep MDP-01 passive permanently."""
        if self._is_in_recovery():
            return True
        bid_l = str(board_id or "").strip().lower()
        if bid_l == "mdp-01":
            return True
        get_inst = getattr(self.board_manager, "get_instance", None)
        inst = get_inst(board_id) if callable(get_inst) else None
        if inst is not None and getattr(getattr(inst, "profile", None), "transport", None) == "usb_spi":
            if not getattr(inst, "enabled", True) or not getattr(inst, "programming_enabled", True):
                return True
        return False

    def _collect_bounded_continuity(self) -> Dict[str, Dict[str, object]]:
        get_cont = getattr(self.board_manager, "get_continuity_snapshot", None)
        if not callable(get_cont):
            return {}
        try:
            raw = get_cont()
        except Exception:
            return {}
        if not isinstance(raw, dict):
            return {}
        out: Dict[str, Dict[str, object]] = {}
        for bid, snap in sorted(raw.items())[:MAX_CONTINUITY_ENTRIES]:
            if _valid_raw_str(bid, 64) and isinstance(snap, dict):
                out[bid] = dict(snap)
        return out

    def _validate_registered_response(self, msg: object) -> Optional[bool]:
        """Strictly validate ``registered`` response; return ``server_reconciling`` or ``None``."""
        if not isinstance(msg, dict) or msg.get("type") != "registered":
            return None
        if msg.get("ok") is not True:
            return None
        pv = msg.get("protocol_version")
        if not isinstance(pv, int) or isinstance(pv, bool) or pv != PROTOCOL_VERSION:
            return None
        if msg.get("gateway_id") != self.gateway_id:
            return None
        got_boot = msg.get("gateway_boot_id")
        if not isinstance(got_boot, str) or got_boot != self.gateway_boot_id:
            return None
        srv_rec = msg.get("server_reconciling")
        if not isinstance(srv_rec, bool):
            return None
        return srv_rec

    def _apply_board_reconcile_results(self, raw_results: object) -> None:
        if not isinstance(raw_results, dict):
            return
        for bid, entry in raw_results.items():
            if not _valid_raw_str(bid, 64):
                continue
            outcome = entry.get("outcome") if isinstance(entry, dict) else entry
            if outcome == "preserved_clean":
                continue
            try:
                self.board_manager.mark_board_dirty_local(
                    bid,
                    mirror_boot_id=self.gateway_boot_id,
                    reason="server_reconcile_not_preserved",
                )
            except Exception:
                # Never overwrite a locally locked/busy board or tear down WS loop.
                pass

    def _handle_job_result_ack(self, msg: Dict[str, object]) -> bool:
        """Validate ``job_result_ack`` strictly against stored job metadata (no legacy fallback)."""
        ack_jid = msg.get("job_id")
        ack_key = msg.get("idempotency_key")
        ack_status = msg.get("status")
        raw_cyc = msg.get("cleanup_cycle_id")
        if not _valid_raw_str(ack_jid, 64) or not SAFE_JOB_ID_RE.match(ack_jid):
            return False
        if not _valid_raw_str(ack_key, 256) or not _valid_raw_str(ack_status, 32):
            return False
        ack_cycle: Optional[str] = None
        if raw_cyc is not None:
            if not _valid_raw_str(raw_cyc, 128):
                return False
            ack_cycle = raw_cyc
        acked = self.job_manager.mark_result_acked(
            ack_jid,
            idempotency_key=ack_key,
            cleanup_cycle_id=ack_cycle,
            status=ack_status,
            require_match=True,
        )
        if not acked:
            return False
        if ack_status == "cleaned":
            try:
                jrow = self.job_manager.get_job(ack_jid)
            except JobNotFoundError:
                return False
            if (
                str(jrow.get("job_type") or "") == JobType.CLEANUP.value
                and jrow.get("cleanup_cycle_id")
                and jrow.get("gateway_boot_id")
            ):
                self.board_manager.confirm_clean_mirror_by_server(
                    str(jrow["board_id"]),
                    cleanup_job_id=ack_jid,
                    cleanup_cycle_id=str(jrow["cleanup_cycle_id"]),
                    gateway_boot_id=str(jrow["gateway_boot_id"]),
                    status="cleaned",
                )
        return True

    def _run_cleanup_job(self, job_row: Dict[str, object]) -> None:
        jid = str(job_row["job_id"])
        bid = str(job_row["board_id"])
        cid = str(job_row.get("cleanup_cycle_id") or "")
        ikey = str(job_row.get("idempotency_key") or "")
        meta = job_row.get("metadata") if isinstance(job_row.get("metadata"), dict) else {}
        baseline_id = str(meta.get("baseline_id") or "")
        spec = self.baseline_registry.get(baseline_id)
        if spec is None:
            result_dict: Dict[str, object] = {
                "job_id": jid,
                "board_id": bid,
                "job_type": JobType.CLEANUP.value,
                "idempotency_key": ikey,
                "cleanup_cycle_id": cid,
                "gateway_boot_id": self.gateway_boot_id,
                "status": CleanupStatus.QUARANTINED.value,
                "dirty_flag_cleared": False,
                "quarantine_required": True,
                "error": {"code": "baseline_not_found", "message": f"Unknown baseline '{baseline_id}'"},
            }
        else:
            # Never trust server-supplied candidate_devices; use read-only local USB discovery.
            get_local_devs = getattr(self.board_manager, "list_local_usb_devices", None)
            candidates = get_local_devs(bid, passive_only=True) if callable(get_local_devs) else []
            get_inst = getattr(self.board_manager, "get_instance", None)
            inst = get_inst(bid) if callable(get_inst) else None
            srv_ser = meta.get("ftdi_serial")
            srv_path = meta.get("usb_path")
            srv_busdev = meta.get("busdev_num")
            raw_local_ser = getattr(inst, "ftdi_serial", None) if inst is not None else None
            raw_local_path = getattr(inst, "usb_path", None) if inst is not None else None
            sel_err: Optional[str] = None
            if srv_ser is not None and not _valid_raw_str(srv_ser, 128):
                sel_err = "Malformed server ftdi_serial selector"
            elif srv_path is not None and not _valid_raw_str(srv_path, 256):
                sel_err = "Malformed server usb_path selector"
            elif srv_busdev is not None and not _valid_raw_str(srv_busdev, 32):
                sel_err = "Malformed server busdev_num selector"
            elif raw_local_ser is not None and not _valid_raw_str(raw_local_ser, 128):
                sel_err = "Malformed local pinned ftdi_serial selector"
            elif raw_local_path is not None and not _valid_raw_str(raw_local_path, 256):
                sel_err = "Malformed local pinned usb_path selector"
            if sel_err is not None:
                result_dict = {
                    "job_id": jid,
                    "board_id": bid,
                    "baseline_id": baseline_id,
                    "cleanup_strategy": spec.cleanup_strategy.value,
                    "job_type": JobType.CLEANUP.value,
                    "idempotency_key": ikey,
                    "cleanup_cycle_id": cid,
                    "gateway_boot_id": self.gateway_boot_id,
                    "status": CleanupStatus.QUARANTINED.value,
                    "dirty_flag_cleared": False,
                    "quarantine_required": True,
                    "verification": None,
                    "board_identity": {"ftdi_serial": None, "usb_path": None, "busdev_num": None},
                    "error": {"code": "invalid_usb_selector", "message": sel_err},
                }
            else:
                local_slot_serial: Optional[str] = raw_local_ser
                local_usb_path: Optional[str] = raw_local_path
                # Prefer valid selectors from the authenticated server; otherwise fall back to
                # locally pinned BoardInstance identity (FTDI serial primary, USB path fallback).
                if srv_ser is not None or srv_path is not None:
                    eff_serial: Optional[str] = srv_ser
                    eff_usb_path: Optional[str] = srv_path
                elif local_slot_serial is not None:
                    eff_serial = local_slot_serial
                    eff_usb_path = None
                elif local_usb_path is not None:
                    eff_serial = None
                    eff_usb_path = local_usb_path
                else:
                    eff_serial = None
                    eff_usb_path = None
                req = CleanupRequest(
                    board_id=bid,
                    baseline_id=baseline_id,
                    trigger=CleanupTrigger.USER_RELEASE,
                    job_id=jid,
                    requested_by="remote-server",
                    ftdi_serial=eff_serial,
                    usb_path=eff_usb_path,
                    busdev_num=srv_busdev,
                )

                def _before_cleanup_mutate(_resolved_dev: Mapping[str, object]) -> None:
                    self.board_manager.mark_board_dirty_local(
                        bid,
                        job_id=jid,
                        cleanup_state="cleaning",
                        cleanup_cycle_id=cid,
                        mirror_boot_id=self.gateway_boot_id,
                        reason="pre_cleanup_mutation",
                    )
                    self.job_manager.update_cleanup_job_status(jid, "cleaning", "Running cleanup adapter")
                    self._enqueue({
                        "type": "job_update",
                        "job_id": jid,
                        "board_id": bid,
                        "job_type": JobType.CLEANUP.value,
                        "idempotency_key": ikey,
                        "cleanup_cycle_id": cid,
                        "status": "cleaning",
                        "note": "Running cleanup adapter",
                    })

                cres = self.cleanup_dispatcher.dispatch(
                    req,
                    spec,
                    candidate_devices=candidates,
                    slot_ftdi_serial=local_slot_serial,
                    before_mutate_callback=_before_cleanup_mutate,
                )
                result_dict = cres.to_dict()
                result_dict["job_type"] = JobType.CLEANUP.value
                result_dict["idempotency_key"] = ikey
                result_dict["cleanup_cycle_id"] = cid
                result_dict["gateway_boot_id"] = self.gateway_boot_id
        if str(result_dict.get("status") or "").strip().lower() == CleanupStatus.CLEANED.value:
            self.job_manager.update_cleanup_job_status(jid, "verifying_clean", "Verifying cleanup evidence")
            self._enqueue({
                "type": "job_update",
                "job_id": jid,
                "board_id": bid,
                "job_type": JobType.CLEANUP.value,
                "idempotency_key": ikey,
                "cleanup_cycle_id": cid,
                "status": "verifying_clean",
                "note": "Verifying cleanup evidence",
            })
        saved = self.job_manager.record_cleanup_result(
            jid,
            result_dict,
            expected_idempotency_key=ikey,
            expected_board_id=bid,
            expected_cleanup_cycle_id=cid,
            expected_gateway_boot_id=self.gateway_boot_id,
            require_metadata=True,
        )
        out_res = dict(saved.get("result") or result_dict)
        saved_status = str(saved.get("status") or out_res.get("status") or "failed").strip().lower()
        ver = out_res.get("verification") if isinstance(out_res.get("verification"), dict) else None
        if saved_status == CleanupStatus.CLEANED.value and isinstance(ver, dict) and ver.get("verified") is True:
            ident = out_res.get("board_identity") if isinstance(out_res.get("board_identity"), dict) else {}
            try:
                self.board_manager.record_verified_clean_mirror(
                    bid,
                    cleanup_job_id=jid,
                    cleanup_cycle_id=cid,
                    gateway_boot_id=self.gateway_boot_id,
                    ftdi_serial=ident.get("ftdi_serial"),
                    usb_path=ident.get("usb_path"),
                    verified=True,
                    cleaned_at=str(saved.get("finished_at")) if saved.get("finished_at") else None,
                )
            except Exception as exc:
                out_res["status"] = CleanupStatus.FAILED.value
                out_res["dirty_flag_cleared"] = False
                out_res["quarantine_required"] = True
                out_res["error"] = {"code": getattr(exc, "code", "mirror_write_failed"), "message": str(exc)[:300]}
        elif saved_status == CleanupStatus.QUARANTINED.value or out_res.get("quarantine_required") is True:
            if (out_res.get("error") or {}).get("code") != "dirty_state_persist_failed":
                try:
                    self.board_manager.mark_board_dirty_local(
                        bid,
                        job_id=jid,
                        cleanup_state="quarantined",
                        cleanup_cycle_id=cid,
                        mirror_boot_id=self.gateway_boot_id,
                        reason="cleanup_quarantined",
                    )
                except Exception:
                    pass
        self._enqueue({
            "type": "job_result",
            "job_id": jid,
            "board_id": bid,
            "job_type": JobType.CLEANUP.value,
            "idempotency_key": ikey,
            "cleanup_cycle_id": cid,
            "result": out_res,
        })
        with self._pipeline_lock:
            self._job_board_map.pop(jid, None)
            self._job_meta_map.pop(jid, None)

    def _intake_loop(self, board_id: str, iq: "queue.Queue[Optional[Dict[str, object]]]") -> None:
        while not self._stop.is_set():
            try:
                msg = iq.get(timeout=0.5)
            except queue.Empty:
                continue
            if msg is None:
                break
            if str(msg.get("type") or "") == "cleanup_assign" or str(msg.get("job_type") or "") == JobType.CLEANUP.value:
                with self._pipeline_lock:
                    ev = self._exec_wake.get(board_id)
                if ev is not None:
                    ev.set()
            else:
                self._intake_job(msg)

    def _run_one_queued(self, board_id: str) -> bool:
        """Pop and run the oldest queued program or acknowledged cleanup job for ``board_id`` serially."""
        def on_status(jid: str, st: str, note: str) -> None:
            if st in ("validating", "programming"):
                with self._pipeline_lock:
                    jmeta = self._job_meta_map.get(jid, {})
                self._enqueue({
                    "type": "job_update",
                    "job_id": jid,
                    "board_id": board_id,
                    "job_type": JobType.PROGRAM.value,
                    "idempotency_key": jmeta.get("idempotency_key"),
                    "status": st,
                    "note": note,
                })

        final_job = None
        started_jid: Optional[str] = None
        result: Dict[str, object] = {
            "board_id": board_id,
            "status": "failed",
            "hardware_test_status": "not_run",
            "error": {"code": "no_result", "message": "Job produced no result"},
        }
        marked_started = False
        try:
            with self.job_manager._db_lock:
                row = self.job_manager._conn.execute(
                    """
                    SELECT job_id, job_type FROM jobs
                    WHERE board_id = ?
                      AND ((job_type = 'program' AND status = 'queued')
                        OR (job_type = 'cleanup' AND status = 'acknowledged'))
                    ORDER BY rowid ASC LIMIT 1
                    """,
                    (board_id,),
                ).fetchone()
            if row is None:
                return False
            if str(row["job_type"] or JobType.PROGRAM.value) == JobType.CLEANUP.value:
                cleanup_row = self.job_manager.get_job(str(row["job_id"]))
                self._run_cleanup_job(cleanup_row)
                return True
            started_jid = str(row["job_id"])
            result["job_id"] = started_jid
            try:
                self.board_manager.mark_programming_started(board_id, started_jid)
                marked_started = True
                with self._pipeline_lock:
                    self._active_prog_boards.add(board_id)
            except Exception as exc:
                result["error"] = {"code": "board_busy", "message": str(exc)}
                return False

            def _before_program_mutate() -> None:
                self.board_manager.mark_board_dirty_local(
                    board_id,
                    job_id=started_jid,
                    cleanup_state="unknown_dirty",
                    mirror_boot_id=self.gateway_boot_id,
                    reason="pre_program_mutation",
                )

            final_job = self.job_manager.process_next(
                board_id,
                on_status_update=on_status,
                before_mutate_callback=_before_program_mutate,
            )
            if final_job is None:
                # Cancelled right between peek and claim — release busy flag cleanly (no fault).
                result = {
                    "job_id": started_jid,
                    "board_id": board_id,
                    "status": "cancelled",
                    "hardware_test_status": "not_run",
                    "error": {"code": "cancelled", "message": "Job cancelled before execution"},
                }
                return True
            actual_jid = str(final_job["job_id"])
            started_jid = actual_jid
            if isinstance(final_job.get("result"), dict):
                result = dict(final_job["result"])  # type: ignore[arg-type]
            else:
                result = {
                    "job_id": actual_jid,
                    "board_id": board_id,
                    "status": str(final_job.get("status") or "failed"),
                    "hardware_test_status": str(final_job.get("hardware_test_status") or "not_run"),
                    "error": {"code": "no_result", "message": "Job produced no detailed result"},
                }
        except Exception as exc:
            result = {
                "job_id": started_jid or "unknown",
                "board_id": board_id,
                "status": "failed",
                "hardware_test_status": "not_run",
                "error": {"code": "gateway_execution_error", "message": str(exc)},
            }
        finally:
            if marked_started:
                with self._pipeline_lock:
                    self._active_prog_boards.discard(board_id)
            if marked_started and started_jid:
                ok = result.get("status") == "programmed"
                err = result.get("error") if isinstance(result.get("error"), dict) else None
                err_code = str(err.get("code") or "") if err else ""
                is_fault = (not ok) and (err_code not in NON_FAULT_ERROR_CODES)
                try:
                    self.board_manager.mark_programming_finished(
                        board_id,
                        started_jid,
                        succeeded=ok,
                        fault=is_fault,
                        error_code=err_code if is_fault else None,
                        error_message=str(err.get("message") or "") if (is_fault and err) else None,
                    )
                except Exception:
                    pass
                try:
                    self._enqueue({"type": "board_status", "board": self.board_manager.get_board_status(board_id)})
                except Exception:
                    pass
            if started_jid:
                self._cleanup_artifact(started_jid)
                with self._pipeline_lock:
                    jmeta = self._job_meta_map.pop(started_jid, {})
                    self._job_board_map.pop(started_jid, None)
                if result.get("status") != "cancelled":
                    result.setdefault("board_id", board_id)
                    result.setdefault("job_type", JobType.PROGRAM.value)
                    if jmeta.get("idempotency_key"):
                        result.setdefault("idempotency_key", jmeta["idempotency_key"])
                    self._enqueue({
                        "type": "job_result",
                        "job_id": started_jid,
                        "board_id": board_id,
                        "job_type": JobType.PROGRAM.value,
                        "idempotency_key": jmeta.get("idempotency_key"),
                        "result": result,
                    })
        return True

    def _exec_loop(self, board_id: str, wake: threading.Event) -> None:
        while not self._stop.is_set():
            if not self._is_registered() or self._is_in_recovery():
                wake.wait(timeout=0.2)
                wake.clear()
                continue
            ran = self._run_one_queued(board_id)
            if not ran:
                wake.wait(timeout=0.5)
                wake.clear()

    def _handle_job_assign(self, msg: Dict[str, object]) -> None:
        job_id = str(msg.get("job_id") or "").strip()
        board_id = str(msg.get("board_id") or "").strip()
        if not SAFE_BOARD_ID_RE.match(board_id) or not SAFE_JOB_ID_RE.match(job_id):
            self._emit_failed_result(job_id or "invalid", board_id or "invalid", "invalid_assign", "Malformed job_assign")
            return
        idem_key = str(msg.get("idempotency_key") or "").strip() or build_idempotency_key(
            JobType.PROGRAM.value, board_id, job_id=job_id
        )
        if not self._is_registered() or self._is_in_recovery():
            self._enqueue({
                "type": "job_ack",
                "job_id": job_id,
                "idempotency_key": idem_key,
                "board_id": board_id,
                "gateway_boot_id": self.gateway_boot_id,
                "accepted": False,
                "duplicate": False,
                "error": {"code": "server_reconciling", "message": "Refusing job execution during recovery"},
            })
            return
        # Durable SQLite ACK & dedup BEFORE queueing intake/execution.
        try:
            ack = self.job_manager.record_remote_ack(
                job_id=job_id,
                idempotency_key=idem_key,
                board_id=board_id,
                job_type=JobType.PROGRAM.value,
                gateway_boot_id=self.gateway_boot_id,
                requested_by="remote-server",
                expected_sha256=str(msg.get("sha256") or "") or None,
            )
        except JobValidationError as exc:
            # Never emit accepted=True / duplicate=True on conflict or validation rejection.
            self._enqueue({
                "type": "job_ack",
                "job_id": job_id,
                "idempotency_key": idem_key,
                "board_id": board_id,
                "gateway_boot_id": self.gateway_boot_id,
                "accepted": False,
                "duplicate": False,
                "error": {"code": exc.code, "message": exc.message},
            })
            return
        self._emit_job_ack(
            job_id=job_id,
            idempotency_key=idem_key,
            board_id=board_id,
            duplicate=bool(ack.get("duplicate")),
        )
        if ack.get("duplicate"):
            stored = ack.get("job") if isinstance(ack.get("job"), dict) else None
            if stored and str(stored.get("status")) in ("programmed", "failed", "cancelled", "interrupted") and not stored.get("result_acked"):
                res_obj = stored.get("result") if isinstance(stored.get("result"), dict) else {"job_id": job_id, "board_id": board_id, "status": stored.get("status")}
                self._enqueue({
                    "type": "job_result",
                    "job_id": job_id,
                    "board_id": board_id,
                    "job_type": JobType.PROGRAM.value,
                    "idempotency_key": idem_key,
                    "result": res_obj,
                })
            return
        try:
            self._ensure_board_pipeline(board_id)
            with self._pipeline_lock:
                self._job_board_map[job_id] = board_id
                self._job_meta_map[job_id] = {"idempotency_key": idem_key, "job_type": JobType.PROGRAM.value}
                iq = self._intake_queues[board_id]
            iq.put_nowait(msg)
        except Exception as exc:
            err_msg = f"Failed to enqueue job after ACK: {type(exc).__name__}: {exc}"
            self.job_manager.fail_acknowledged_job(
                job_id,
                error_code="intake_enqueue_failed",
                error_message=err_msg,
                status="interrupted",
            )
            with self._pipeline_lock:
                self._job_board_map.pop(job_id, None)
                self._job_meta_map.pop(job_id, None)
            self._emit_failed_result(
                job_id,
                board_id,
                "intake_enqueue_failed",
                err_msg,
                status="interrupted",
                idempotency_key=idem_key,
            )

    def _handle_cleanup_assign(self, msg: Dict[str, object]) -> None:
        job_id = str(msg.get("job_id") or "").strip()
        board_id = str(msg.get("board_id") or "").strip()
        idem_key = str(msg.get("idempotency_key") or "").strip()
        cycle_id = str(msg.get("cleanup_cycle_id") or "").strip()
        if not SAFE_BOARD_ID_RE.match(board_id) or not SAFE_JOB_ID_RE.match(job_id) or not idem_key or not cycle_id:
            self._emit_failed_result(
                job_id or "invalid",
                board_id or "invalid",
                "invalid_assign",
                "Malformed cleanup_assign (missing job_id, board_id, idempotency_key, or cleanup_cycle_id)",
                job_type=JobType.CLEANUP.value,
                idempotency_key=idem_key or None,
                cleanup_cycle_id=cycle_id or None,
            )
            return
        if not self._is_registered() or self._is_in_recovery():
            self._enqueue({
                "type": "job_ack",
                "job_id": job_id,
                "idempotency_key": idem_key,
                "board_id": board_id,
                "cleanup_cycle_id": cycle_id,
                "gateway_boot_id": self.gateway_boot_id,
                "accepted": False,
                "duplicate": False,
                "error": {"code": "server_reconciling", "message": "Refusing cleanup execution during recovery"},
            })
            return
        meta = {
            "baseline_id": str(msg.get("baseline_id") or ""),
            "cleanup_strategy": str(msg.get("cleanup_strategy") or ""),
            "ftdi_serial": msg.get("ftdi_serial"),
            "usb_path": msg.get("usb_path"),
            "busdev_num": msg.get("busdev_num"),
        }
        try:
            ack = self.job_manager.record_remote_ack(
                job_id=job_id,
                idempotency_key=idem_key,
                board_id=board_id,
                job_type=JobType.CLEANUP.value,
                cleanup_cycle_id=cycle_id,
                gateway_boot_id=self.gateway_boot_id,
                requested_by="remote-server",
                baseline_id=str(msg.get("baseline_id") or ""),
                metadata=meta,
            )
        except JobValidationError as exc:
            self._enqueue({
                "type": "job_ack",
                "job_id": job_id,
                "idempotency_key": idem_key,
                "board_id": board_id,
                "cleanup_cycle_id": cycle_id,
                "gateway_boot_id": self.gateway_boot_id,
                "accepted": False,
                "duplicate": False,
                "error": {"code": exc.code, "message": exc.message},
            })
            return
        self._emit_job_ack(
            job_id=job_id,
            idempotency_key=idem_key,
            board_id=board_id,
            cleanup_cycle_id=cycle_id,
            duplicate=bool(ack.get("duplicate")),
        )
        if ack.get("duplicate"):
            stored = ack.get("job") if isinstance(ack.get("job"), dict) else None
            if stored and str(stored.get("status")) in ("cleaned", "failed", "not_supported", "quarantined", "interrupted") and not stored.get("result_acked"):
                res_obj = stored.get("result") if isinstance(stored.get("result"), dict) else {"job_id": job_id, "board_id": board_id, "status": stored.get("status")}
                self._enqueue({
                    "type": "job_result",
                    "job_id": job_id,
                    "board_id": board_id,
                    "job_type": JobType.CLEANUP.value,
                    "idempotency_key": idem_key,
                    "cleanup_cycle_id": cycle_id,
                    "result": res_obj,
                })
            return
        try:
            self._ensure_board_pipeline(board_id)
            with self._pipeline_lock:
                self._job_board_map[job_id] = board_id
                self._job_meta_map[job_id] = {"idempotency_key": idem_key, "job_type": JobType.CLEANUP.value, "cleanup_cycle_id": cycle_id}
                ev = self._exec_wake[board_id]
            ev.set()
        except Exception as exc:
            err_msg = f"Failed to wake cleanup executor after ACK: {type(exc).__name__}: {exc}"
            self.job_manager.fail_acknowledged_job(
                job_id,
                error_code="intake_enqueue_failed",
                error_message=err_msg,
                status="interrupted",
            )
            with self._pipeline_lock:
                self._job_board_map.pop(job_id, None)
                self._job_meta_map.pop(job_id, None)
            self._emit_failed_result(
                job_id,
                board_id,
                "intake_enqueue_failed",
                err_msg,
                status="interrupted",
                job_type=JobType.CLEANUP.value,
                idempotency_key=idem_key,
                cleanup_cycle_id=cycle_id,
            )

    def _handle_job_cancel(self, msg: Dict[str, object]) -> None:
        job_id = str(msg.get("job_id") or "").strip()
        if not SAFE_JOB_ID_RE.match(job_id):
            return
        with self._pipeline_lock:
            self._cancelled_jobs.add(job_id)
            board_id = self._job_board_map.get(job_id)
        try:
            job = self.job_manager.cancel_job(job_id)
            with self._pipeline_lock:
                self._cancelled_jobs.discard(job_id)
                self._job_board_map.pop(job_id, None)
            self._cleanup_artifact(job_id, force=True)
            self._emit_failed_result(
                job_id,
                str(job.get("board_id") or board_id or ""),
                "cancelled",
                "Job cancelled before execution",
                status="cancelled",
                job_type=str(job.get("job_type") or JobType.PROGRAM.value),
                idempotency_key=str(job.get("idempotency_key") or "") or None,
                cleanup_cycle_id=str(job.get("cleanup_cycle_id") or "") or None,
            )
        except JobNotFoundError:
            # May still be downloading or waiting in intake queue; _cancelled_jobs handles it.
            return
        except JobManagerError:
            # Already validating/programming/finished — cannot safely abort mid-JTAG write.
            with self._pipeline_lock:
                self._cancelled_jobs.discard(job_id)

    def _handle_board_scan(self, msg: Dict[str, object]) -> None:
        board_id = str(msg.get("board_id") or "pynq_z2").strip()
        if not SAFE_BOARD_ID_RE.match(board_id):
            return
        if not self._scan_lock.acquire(blocking=False):
            return

        def _do_scan() -> None:
            try:
                passive = self._is_passive_for_board(board_id)
                if self._should_discover_usb():
                    self.board_manager.discover_usb_boards(passive_only=passive)
                status = self.board_manager.refresh_hardware(board_id, passive_only=passive)
                self._enqueue({"type": "board_status", "board": status})
                has_reg = getattr(self.board_manager, "has_slot_registry", None)
                get_unassigned = getattr(self.board_manager, "get_unassigned_devices", None)
                if callable(has_reg) and has_reg() and callable(get_unassigned):
                    self._enqueue({"type": "unassigned_devices", "devices": get_unassigned()})
            except Exception:
                pass
            finally:
                self._scan_lock.release()

        threading.Thread(target=_do_scan, name=f"gw-scan-{board_id}", daemon=True).start()

    def _should_discover_usb(self) -> bool:
        has_reg = getattr(self.board_manager, "has_slot_registry", None)
        return bool(
            getattr(self.board_manager, "dynamic_discovery_enabled", False)
            or (callable(has_reg) and has_reg())
        )

    def _refresh_and_collect_boards(self, *, passive_only: Optional[bool] = None) -> list:
        """Auto-discover USB-port boards (when unpinned) and re-probe idle boards."""
        global_passive = self._is_in_recovery() if passive_only is None else (passive_only is not False)
        if self._should_discover_usb():
            acquired = self._scan_lock.acquire(blocking=False)
            if acquired:
                try:
                    self.board_manager.discover_usb_boards(passive_only=global_passive)
                except Exception:
                    pass
                finally:
                    self._scan_lock.release()
        refreshed = []
        for b in self.board_manager.list_boards():
            bid = str(b.get("board_id") or "")
            with self._pipeline_lock:
                is_prog = bid in self._active_prog_boards
            if is_prog or b.get("programming_state") == "programming":
                refreshed.append(b)
                continue
            acquired = self._scan_lock.acquire(blocking=False)
            if not acquired:
                refreshed.append(b)
                continue
            try:
                b_passive = global_passive or self._is_passive_for_board(bid)
                refreshed.append(self.board_manager.refresh_hardware(bid, passive_only=b_passive))
            except Exception:
                refreshed.append(b)
            finally:
                self._scan_lock.release()
        return refreshed

    def _handle_slot_registry_sync(self, msg: Dict[str, object]) -> None:
        raw_slots = msg.get("slots")
        apply_fn = getattr(self.board_manager, "apply_slot_registry", None)
        if not callable(apply_fn) or not isinstance(raw_slots, list):
            self._enqueue({"type": "slot_registry_ack", "ok": False, "error": "Slot registry unsupported or malformed"})
            return
        try:
            res = apply_fn(raw_slots)
            boards = self._refresh_and_collect_boards(passive_only=self._is_in_recovery())
            for b in boards:
                self._enqueue({"type": "board_status", "board": b})
            get_unassigned = getattr(self.board_manager, "get_unassigned_devices", None)
            if callable(get_unassigned):
                self._enqueue({"type": "unassigned_devices", "devices": get_unassigned()})
            self._enqueue({"type": "slot_registry_ack", "ok": True, "slot_count": len(res.get("slots") or [])})
        except Exception as exc:
            self._enqueue({"type": "slot_registry_ack", "ok": False, "error": str(exc)[:300]})

    def _run_loop(self) -> None:
        backoff = self.reconnect_initial
        while not self._stop.is_set():
            ws = None
            with self._state_lock:
                self._registered = False
                self._recovery_mode = True
                self._post_recovery_scan_pending = False
            self.connected_event.clear()
            try:
                ws = connect_ws(
                    self.server_ws_url,
                    headers={"Authorization": f"Bearer {self.gateway_token}"},
                    ssl_context=self.ssl_context,
                    timeout=5.0,
                )

                # Every connection starts in passive-only recovery mode for all board families.
                boards = self._refresh_and_collect_boards(passive_only=True)
                board_continuity = self._collect_bounded_continuity()
                get_unassigned = getattr(self.board_manager, "get_unassigned_devices", None)
                last_unassigned = get_unassigned() if callable(get_unassigned) else []
                active_for_rec = [
                    {
                        "job_id": j["job_id"],
                        "board_id": j["board_id"],
                        "job_type": j.get("job_type", "program"),
                        "idempotency_key": j.get("idempotency_key"),
                        "cleanup_cycle_id": j.get("cleanup_cycle_id"),
                        "status": j["status"],
                        "gateway_boot_id": j.get("gateway_boot_id"),
                    }
                    for j in self.job_manager.list_active_jobs_for_reconcile()
                ]
                unacked_for_rec = [
                    {
                        "job_id": j["job_id"],
                        "board_id": j["board_id"],
                        "job_type": j.get("job_type", "program"),
                        "idempotency_key": j.get("idempotency_key"),
                        "cleanup_cycle_id": j.get("cleanup_cycle_id"),
                        "status": j["status"],
                        "result": j.get("result") or {"job_id": j["job_id"], "board_id": j["board_id"], "status": j["status"]},
                    }
                    for j in self.job_manager.list_unacked_results()
                ]
                recovered_for_rec = [
                    {
                        "job_id": j["job_id"],
                        "board_id": j["board_id"],
                        "job_type": j.get("job_type", "program"),
                        "idempotency_key": j.get("idempotency_key"),
                        "cleanup_cycle_id": j.get("cleanup_cycle_id"),
                        "status": j.get("status"),
                        "gateway_boot_id": j.get("gateway_boot_id"),
                        "error_code": j.get("error_code"),
                    }
                    for j in self.job_manager.list_recovered_interrupted_jobs()
                ]
                ws.send_json(
                    {
                        "type": "register",
                        "protocol_version": PROTOCOL_VERSION,
                        "gateway_id": self.gateway_id,
                        "gateway_boot_id": self.gateway_boot_id,
                        "gateway_started_at": self.gateway_started_at,
                        "capabilities": {
                            "build_location": "host_pc_only",
                            "modes": ["sram"],
                            "features": [
                                "fifo_per_board",
                                "job_cancel",
                                "board_scan",
                                "usb_selector",
                                "slot_registry",
                                "job_ack",
                                "idempotency",
                                "continuity_mirror",
                            ],
                        },
                        "boards": boards,
                        "board_continuity": board_continuity,
                        "unassigned_devices": last_unassigned,
                        "active_jobs": active_for_rec,
                        "unacked_results": unacked_for_rec,
                        "recovered_jobs": recovered_for_rec,
                    }
                )

                # Strict handshake gate: wait for valid 'registered' ACK before marking connected.
                srv_reconciling: Optional[bool] = None
                reg_msg: Optional[Dict[str, object]] = None
                reg_deadline = time.monotonic() + self.register_ack_timeout
                while not self._stop.is_set() and time.monotonic() < reg_deadline:
                    try:
                        cand = ws.recv_json(timeout=0.1)
                    except socket.timeout:
                        continue
                    if cand is None:
                        break
                    if isinstance(cand, dict) and cand.get("type") == "registered":
                        srv_reconciling = self._validate_registered_response(cand)
                        reg_msg = cand
                        break
                if srv_reconciling is None or reg_msg is None:
                    raise WebSocketError("Registration handshake rejected, malformed, or timed out")

                self._apply_board_reconcile_results(reg_msg.get("board_reconcile_results"))
                with self._state_lock:
                    self._registered = True
                    self._recovery_mode = srv_reconciling
                    self._post_recovery_scan_pending = not srv_reconciling
                self.connected_event.set()
                self.connection_count += 1
                backoff = self.reconnect_initial

                last_hb = time.monotonic()
                while not self._stop.is_set():
                    with self._state_lock:
                        run_post_rec = (
                            self._registered
                            and (not self._recovery_mode)
                            and self._post_recovery_scan_pending
                        )
                        if run_post_rec:
                            self._post_recovery_scan_pending = False
                    if run_post_rec:
                        for b in self._refresh_and_collect_boards(passive_only=False):
                            ws.send_json({"type": "board_status", "board": b})
                        if callable(get_unassigned):
                            cur_unassigned = get_unassigned()
                            if cur_unassigned != last_unassigned:
                                last_unassigned = cur_unassigned
                                ws.send_json({"type": "unassigned_devices", "devices": cur_unassigned})
                    self._drain_outbox(ws)
                    if time.monotonic() - last_hb >= self.heartbeat_interval:
                        ws.send_json({"type": "heartbeat"})
                        for b in self._refresh_and_collect_boards(passive_only=self._is_in_recovery()):
                            ws.send_json({"type": "board_status", "board": b})
                        if callable(get_unassigned):
                            cur_unassigned = get_unassigned()
                            if cur_unassigned != last_unassigned:
                                last_unassigned = cur_unassigned
                                ws.send_json({"type": "unassigned_devices", "devices": cur_unassigned})
                        last_hb = time.monotonic()

                    try:
                        msg = ws.recv_json(timeout=0.1)
                    except socket.timeout:
                        continue
                    if msg is None:
                        break
                    mtype = msg.get("type")
                    if mtype == "heartbeat_ack":
                        ack_rec = msg.get("server_reconciling")
                        if isinstance(ack_rec, bool):
                            with self._state_lock:
                                if ack_rec:
                                    self._recovery_mode = True
                                elif self._recovery_mode:
                                    self._recovery_mode = False
                                    self._post_recovery_scan_pending = True
                    elif mtype == "job_assign":
                        self._handle_job_assign(msg)
                    elif mtype == "cleanup_assign":
                        self._handle_cleanup_assign(msg)
                    elif mtype == "job_result_ack":
                        self._handle_job_result_ack(msg)
                    elif mtype == "job_cancel":
                        self._handle_job_cancel(msg)
                    elif mtype == "board_scan":
                        self._handle_board_scan(msg)
                    elif mtype == "slot_registry_sync":
                        self._handle_slot_registry_sync(msg)
            except (WebSocketError, OSError, urllib.error.URLError):
                self.connected_event.clear()
            finally:
                with self._state_lock:
                    self._registered = False
                    self._recovery_mode = True
                    self._post_recovery_scan_pending = False
                self.connected_event.clear()
                if ws is not None:
                    ws.close()

            if not self._stop.is_set():
                self._stop.wait(timeout=backoff)
                backoff = min(backoff * 2.0, self.reconnect_max)
