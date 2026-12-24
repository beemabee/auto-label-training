"""Settings, all from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    mode: str  # mock | real
    data_dir: Path  # database, uploads, frames, snapshots, runs. Never committed.
    host: str
    port: int

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            mode=os.environ.get("ALT_MODE", "mock"),
            data_dir=Path(os.environ.get("ALT_DATA_DIR", REPO_ROOT / "data")),
            host=os.environ.get("ALT_HOST", "127.0.0.1"),
            port=int(os.environ.get("ALT_PORT", "8000")),
        )
