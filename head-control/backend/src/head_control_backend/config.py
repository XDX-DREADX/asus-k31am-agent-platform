"""
Konfigurasi Hub Control Plane (`head-control/backend`) sesuai `shared/contract.yaml`.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_SCHEMA_PATH = REPO_ROOT / "shared" / "schema.sql"
DEFAULT_FRONTEND_DIST = REPO_ROOT / "head-control" / "frontend" / "dist"

# CORS ketat: HANYA mengizinkan:
# 1. Tauri WebView (Desktop Windows & Android APK): tauri://localhost, http(s)://tauri.localhost
# 2. Localhost development/loopback: http(s)://localhost(:port), http(s)://127.0.0.1(:port)
# 3. Subnet LAN privat RFC1918: 192.168.x.x, 10.x.x.x, 172.16-31.x.x
# 4. Subnet Tailscale Mesh CGNAT (100.64.0.0/10 -> 100.64-127.x.x) & MagicDNS (*.ts.net)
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

ALLOWED_JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    "QUEUED": frozenset({"UNPACKING", "CANCELLED", "FAILED_INTEGRITY_HALT"}),
    "UNPACKING": frozenset(
        {"UX_DESIGNING", "WAITING_PLAN_APPROVAL", "CODING", "CANCELLED", "FAILED_INTEGRITY_HALT"}
    ),
    "UX_DESIGNING": frozenset(
        {"WAITING_PLAN_APPROVAL", "SESSION_EXPIRED", "CANCELLED", "FAILED_INTEGRITY_HALT"}
    ),
    "WAITING_PLAN_APPROVAL": frozenset(
        {"CODING", "UX_DESIGNING", "CANCELLED", "FAILED_INTEGRITY_HALT"}
    ),
    "CODING": frozenset(
        {"TESTING", "WAITING_PLAN_APPROVAL", "SESSION_EXPIRED", "CANCELLED", "FAILED_INTEGRITY_HALT"}
    ),
    "TESTING": frozenset({"PACKING", "CODING", "CANCELLED", "FAILED_INTEGRITY_HALT"}),
    "PACKING": frozenset({"READY_FOR_PULL", "CANCELLED", "FAILED_INTEGRITY_HALT"}),
    "READY_FOR_PULL": frozenset({"DONE", "FAILED_INTEGRITY_HALT"}),
    "SESSION_EXPIRED": frozenset({"UX_DESIGNING", "CODING", "CANCELLED", "FAILED_INTEGRITY_HALT"}),
    "DONE": frozenset(),
    "CANCELLED": frozenset(),
    "FAILED_INTEGRITY_HALT": frozenset(),
}

NTFY_TOPIC_REGEX = re.compile(r"^[A-Za-z0-9_-]{24,64}$")
PAIRING_TOKEN_TTL_SECONDS = 900  # 15 menit (dikunci kontrak)
HEARTBEAT_OFFLINE_SECONDS = 90  # 3x 30 detik


@dataclass
class HubSettings:
    hub_device_id: str = "hub-k31am-primary"
    hub_device_name: str = "ASUS K31AM-J"
    tailscale_ip: str = "100.64.0.1"
    bind_host: str = "0.0.0.0"
    bind_port: int = 8765
    public_hub_url: str = "http://100.64.0.1:8765"

    bootstrap_token: str = ""
    sqlite_db_path: Path = Path("/srv/ag/ssd-state/hub.db")
    schema_sql_path: Path = DEFAULT_SCHEMA_PATH
    frontend_dist_dir: Path = DEFAULT_FRONTEND_DIST

    workspaces_inbox: Path = Path("/srv/ag/workspaces/inbox")
    workspaces_active: Path = Path("/srv/ag/workspaces/active")
    workspaces_outbox: Path = Path("/srv/ag/workspaces/outbox")
    workspaces_pkg_cache: Path = Path("/srv/ag/workspaces/pkg-cache")
    personal_vault_path: Path = Path("/srv/ag/personal")
    ssd_state_root: Path = Path("/srv/ag/ssd-state")
    chromium_ux_profile: Path = Path("/srv/ag/ssd-state/chromium-ux-profile")
    gemini_home: Path = field(default_factory=lambda: (Path.home() / ".gemini").resolve())

    ntfy_enabled: bool = True
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    agent_daemon_port: int = 8766

    @property
    def runtime_dir(self) -> Path:
        return self.ssd_state_root / "runtime"

    @classmethod
    def from_env(cls) -> "HubSettings":
        env = os.environ
        ts_ip = env.get("AG_TAILSCALE_IP", "100.64.0.1")
        port = int(env.get("AG_HUB_PORT", "8765"))
        base_url = env.get("AG_HUB_BASE_URL", f"http://{ts_ip}:{port}").rstrip("/")

        schema_candidate = Path(env.get("AG_SCHEMA_SQL_PATH", str(DEFAULT_SCHEMA_PATH)))
        if not schema_candidate.is_file() and Path("/etc/ag/schema.sql").is_file():
            schema_candidate = Path("/etc/ag/schema.sql")

        return cls(
            hub_device_id=env.get("AG_DEVICE_ID", "hub-k31am-primary"),
            hub_device_name=env.get("AG_DEVICE_NAME", "ASUS K31AM-J"),
            tailscale_ip=ts_ip,
            bind_host=env.get("AG_HUB_BIND_HOST", "0.0.0.0"),
            bind_port=port,
            public_hub_url=base_url,
            bootstrap_token=env.get("AG_HUB_BOOTSTRAP_TOKEN", ""),
            sqlite_db_path=Path(env.get("AG_SQLITE_DB_PATH", "/srv/ag/ssd-state/hub.db")),
            schema_sql_path=schema_candidate,
            frontend_dist_dir=Path(env.get("AG_FRONTEND_DIST_DIR", str(DEFAULT_FRONTEND_DIST))),
            workspaces_inbox=Path(env.get("AG_WORKSPACES_INBOX", "/srv/ag/workspaces/inbox")),
            workspaces_active=Path(env.get("AG_WORKSPACES_ACTIVE", "/srv/ag/workspaces/active")),
            workspaces_outbox=Path(env.get("AG_WORKSPACES_OUTBOX", "/srv/ag/workspaces/outbox")),
            workspaces_pkg_cache=Path(
                env.get("AG_WORKSPACES_PKG_CACHE", "/srv/ag/workspaces/pkg-cache")
            ),
            personal_vault_path=Path(env.get("AG_PERSONAL_VAULT_PATH", "/srv/ag/personal")),
            ssd_state_root=Path(env.get("AG_SSD_STATE_ROOT", "/srv/ag/ssd-state")),
            chromium_ux_profile=Path(
                env.get("AG_CHROMIUM_UX_PROFILE_PATH", "/srv/ag/ssd-state/chromium-ux-profile")
            ),
            gemini_home=Path(
                env.get("AG_GEMINI_HOME", str((Path.home() / ".gemini").resolve()))
            ),
            ntfy_enabled=env.get("AG_NTFY_ENABLED", "true").lower() in ("1", "true", "yes"),
            ntfy_server=env.get("AG_NTFY_SERVER", "https://ntfy.sh").rstrip("/"),
            ntfy_topic=env.get("AG_NTFY_TOPIC", ""),
            agent_daemon_port=int(env.get("AG_AGENT_LISTEN_PORT", "8766")),
        )
