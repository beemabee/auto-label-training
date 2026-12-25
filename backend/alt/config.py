"""Settings, all from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# The only addresses the server binds to and answers for. Opening it to other computers needs a login first.
LOCAL_HOSTS = ("127.0.0.1", "localhost")
MODES = ("mock", "real")
# Windows refuses paths over 260 characters by default, and AL&T adds up to 130 below the data folder.
MAX_WINDOWS_DATA_DIR = 120


def data_folder(value: str | Path, windows: bool = os.name == "nt") -> Path:
    """Absolute, because the server and the worker are separate processes and must agree on it."""
    path = Path(value).expanduser().resolve()
    if windows and len(str(path)) > MAX_WINDOWS_DATA_DIR:
        raise ValueError(
            f"ALT_DATA_DIR is {len(str(path))} characters long. Windows limits path length, "
            f"so choose a folder of at most {MAX_WINDOWS_DATA_DIR} characters, for example D:\\alt-data."
        )
    return path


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
        mode = os.environ.get("ALT_MODE", "mock")
        if mode not in MODES:
            raise ValueError(f"ALT_MODE={mode} is unknown. Use {' or '.join(MODES)}.")
        return cls(
            mode=mode,
            data_dir=data_folder(os.environ.get("ALT_DATA_DIR") or REPO_ROOT / "data"),
            host=host,
            port=int(os.environ.get("ALT_PORT", "8000")),
        )
