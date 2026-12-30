"""Gateway runtime configuration defaults for FPGA Nexus."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Tuple

from common.bitstream import DEFAULT_MAX_BITSTREAM_BYTES

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class GatewayConfig:
    """Filesystem paths, limits, and timeouts governing gateway operation."""

    repo_root: Path = REPO_ROOT
    data_dir: Path = REPO_ROOT / "data"
    jobs_dir: Path = REPO_ROOT / "data" / "jobs"
    locks_dir: Path = REPO_ROOT / "data" / "locks"
    logs_dir: Path = REPO_ROOT / "data" / "logs"
    db_path: Path = REPO_ROOT / "data" / "gateway.db"
    allowed_bitstream_dirs: Tuple[Path, ...] = field(
        default_factory=lambda: (
            REPO_ROOT / "projects",
            REPO_ROOT / "data" / "jobs",
        )
    )
    max_bitstream_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES
    programming_timeout_seconds: int = 120
    gateway_id: str = "gw-local-01"
    cleanup_job_artifacts: bool = True
    boards_config_path: Optional[Path] = None
    slots_config_path: Optional[Path] = None

    @classmethod
    def from_data_dir(
        cls,
        data_dir: Optional[str | Path] = None,
        *,
        boards_config_path: Optional[str | Path] = None,
        slots_config_path: Optional[str | Path] = None,
        gateway_id: str = "gw-local-01",
        include_projects_dir: bool = False,
    ) -> "GatewayConfig":
        """Build config rooted at ``data_dir`` (or ``FPGA_NEXUS_DATA_DIR``); defaults to repo ``data/``."""
        raw_dir = data_dir if data_dir is not None else os.environ.get("FPGA_NEXUS_DATA_DIR")
        raw_boards = (
            boards_config_path
            if boards_config_path is not None
            else os.environ.get("FPGA_NEXUS_BOARDS_CONFIG")
        )
        raw_slots = (
            slots_config_path
            if slots_config_path is not None
            else os.environ.get("FPGA_NEXUS_SLOTS_CONFIG")
        )
        b_cfg = Path(raw_boards) if raw_boards else None
        s_cfg = Path(raw_slots) if raw_slots else None
        if not raw_dir:
            return cls(gateway_id=gateway_id, boards_config_path=b_cfg, slots_config_path=s_cfg)
        d = Path(raw_dir)
        allowed: Tuple[Path, ...] = (REPO_ROOT / "projects", d / "jobs") if include_projects_dir else (d / "jobs",)
        return cls(
            repo_root=REPO_ROOT,
            data_dir=d,
            jobs_dir=d / "jobs",
            locks_dir=d / "locks",
            logs_dir=d / "logs",
            db_path=d / "gateway.db",
            allowed_bitstream_dirs=allowed,
            gateway_id=gateway_id,
            boards_config_path=b_cfg,
            slots_config_path=s_cfg,
        )

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
