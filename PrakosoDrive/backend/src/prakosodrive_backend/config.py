"""
Konfigurasi runtime untuk PrakosoDrive (`PrakosoDrive/backend`) sesuai `shared/contract.yaml`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_FRONTEND_DIST = REPO_ROOT / "PrakosoDrive" / "frontend" / "dist"

STRICT_CORS_ORIGIN_REGEX = (
    r"^(?:"
    r"tauri://localhost|"
    r"https?://tauri\.localhost(?::\d+)?|"
    r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?|"
    r"https?://192\.168\.\d{1,3}\.\d{1,3}(?::\d+)?|"
    r"https?://10\.\d{1,3}\.\d{1,3}\.\d{1,3}(?::\d+)?|"
    r"https?://172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}(?::\d+)?|"
    r"https?://100\.(?:6[4-9]|[7-9]\d|1[0-1]\d|12[0-7])\.\d{1,3}\.\d{1,3}(?::\d+)?|"
    r"https?://[A-Za-z0-9.-]+\.ts\.net(?::\d+)?"
    r")$"
)


def _default_storage_root() -> Path:
    return Path(r"C:\ag-platform\personal") if os.name == "nt" else Path("/srv/ag/personal")


def _default_db_path() -> Path:
    return (
        Path(r"C:\ag-platform\prakosodrive-state\drive.db")
        if os.name == "nt"
        else Path("/var/lib/ag-prakosodrive/drive.db")
    )


@dataclass
class DriveSettings:
    bind_host: str = "0.0.0.0"
    bind_port: int = 8484
    storage_root: Path = _default_storage_root()
    db_path: Path = _default_db_path()
    frontend_dist_dir: Path = DEFAULT_FRONTEND_DIST
    hub_device_id: str = "hub-k31am-primary"
    hub_device_name: str = "ASUS K31AM-J"
    tailscale_ip: str = "100.64.0.1"
    bootstrap_password: str = "prakoso2026"
    hub_bootstrap_token: str = ""
    session_ttl_hours: int = 168

    @classmethod
    def from_env(cls) -> "DriveSettings":
        env = os.environ
        root_str = (
            env.get("AG_PRAKOSODRIVE_ROOT")
            or env.get("AG_PERSONAL_VAULT_PATH")
            or str(_default_storage_root())
        )
        db_str = (
            env.get("AG_PRAKOSODRIVE_DB")
            or env.get("AG_PRAKOSODRIVE_DB_PATH")
            or str(_default_db_path())
        )
        return cls(
            bind_host=env.get("AG_PRAKOSODRIVE_HOST", "0.0.0.0"),
            bind_port=int(env.get("AG_PRAKOSODRIVE_PORT", "8484")),
            storage_root=Path(root_str),
            db_path=Path(db_str),
            frontend_dist_dir=Path(
                env.get("AG_PRAKOSODRIVE_FRONTEND_DIST", str(DEFAULT_FRONTEND_DIST))
            ),
            hub_device_id=env.get("AG_DEVICE_ID", "hub-k31am-primary"),
            hub_device_name=env.get("AG_DEVICE_NAME", "ASUS K31AM-J"),
            tailscale_ip=env.get("AG_TAILSCALE_IP", "100.64.0.1"),
            bootstrap_password=env.get("AG_PRAKOSODRIVE_BOOTSTRAP_PASSWORD", "prakoso2026"),
            hub_bootstrap_token=env.get("AG_HUB_BOOTSTRAP_TOKEN", ""),
            session_ttl_hours=int(env.get("AG_PRAKOSODRIVE_SESSION_TTL_HOURS", "168")),
        )
