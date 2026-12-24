"""Settings, all from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# The only addresses the server binds to and answers for. Opening it to other computers needs a login first.
LOCAL_HOSTS = ("127.0.0.1", "localhost")


@dataclass(frozen=True)
class Settings:
    mode: str  # mock | real
    data_dir: Path  # database, uploads, frames, snapshots, runs. Never committed.
    host: str
    port: int

    @classmethod
    def from_env(cls) -> Settings:
        host = os.environ.get("ALT_HOST", "127.0.0.1")
        if host not in LOCAL_HOSTS:
            raise ValueError(
                f"ALT_HOST={host} would open AL&T to the network. It has no login, "
                f"so it only listens on this computer: use {' or '.join(LOCAL_HOSTS)}."
            )
        return cls(
            mode=os.environ.get("ALT_MODE", "mock"),
            data_dir=Path(os.environ.get("ALT_DATA_DIR", REPO_ROOT / "data")),
            host=host,
            port=int(os.environ.get("ALT_PORT", "8000")),
        )
