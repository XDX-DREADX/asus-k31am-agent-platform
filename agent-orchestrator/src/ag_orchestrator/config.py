"""
Konfigurasi runtime untuk `ag-node-daemon` yang diselaraskan dengan `shared/contract.yaml`.
"""

from __future__ import annotations

import json
import os
import re
import socket
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ENV_FILE = Path(r"C:\ag-platform\ag.env") if os.name == "nt" else Path("/etc/ag/ag.env")

# State Machine Job sesuai shared/contract.yaml
ALLOWED_JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    "QUEUED": frozenset({"UNPACKING", "FAILED_INTEGRITY_HALT", "CANCELLED"}),
    "UNPACKING": frozenset(
        {"UX_DESIGNING", "WAITING_PLAN_APPROVAL", "CODING", "FAILED_INTEGRITY_HALT", "CANCELLED"}
    ),
    "UX_DESIGNING": frozenset(
        {"WAITING_PLAN_APPROVAL", "SESSION_EXPIRED", "FAILED_INTEGRITY_HALT", "CANCELLED"}
    ),
    "WAITING_PLAN_APPROVAL": frozenset(
        {"CODING", "UX_DESIGNING", "FAILED_INTEGRITY_HALT", "CANCELLED"}
    ),
    "CODING": frozenset(
        {"TESTING", "WAITING_PLAN_APPROVAL", "SESSION_EXPIRED", "FAILED_INTEGRITY_HALT", "CANCELLED"}
    ),
    "TESTING": frozenset({"PACKING", "CODING", "FAILED_INTEGRITY_HALT", "CANCELLED"}),
    "PACKING": frozenset({"READY_FOR_PULL", "FAILED_INTEGRITY_HALT", "CANCELLED"}),
    "READY_FOR_PULL": frozenset({"DONE", "FAILED_INTEGRITY_HALT"}),
    "SESSION_EXPIRED": frozenset(
        {"UX_DESIGNING", "CODING", "FAILED_INTEGRITY_HALT", "CANCELLED"}
    ),
    "DONE": frozenset(),
    "FAILED_INTEGRITY_HALT": frozenset(),
    "CANCELLED": frozenset(),
}

NTFY_TOPIC_REGEX = re.compile(r"^[A-Za-z0-9_-]{24,64}$")


def parse_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        clean_val = val.strip()
        if len(clean_val) >= 2 and clean_val[0] == clean_val[-1] and clean_val[0] in ("'", '"'):
            clean_val = clean_val[1:-1]
        values[key.strip()] = clean_val
    return values


@dataclass
class NodeConfig:
    device_id: str = field(default_factory=lambda: socket.gethostname())
    device_name: str = field(default_factory=lambda: socket.gethostname())
    device_role: str = "HUB_AGENT"  # HUB_AGENT | LAPTOP_AGENT
    os_type: str = "linux"  # linux | windows
    is_laptop: bool = False
    tailscale_ip: str = "127.0.0.1"

    hub_base_url: str = "http://127.0.0.1:8765"
    bearer_token: str = ""
    heartbeat_interval_seconds: int = 30

    listen_host: str = "0.0.0.0"
    listen_port: int = 8766
    x11_display: str = ":0"

    workspaces_inbox: Path = Path("/srv/ag/workspaces/inbox")
    workspaces_active: Path = Path("/srv/ag/workspaces/active")
    workspaces_outbox: Path = Path("/srv/ag/workspaces/outbox")
    workspaces_pkg_cache: Path = Path("/srv/ag/workspaces/pkg-cache")

    ssd_state_root: Path = Path("/srv/ag/ssd-state")
    chromium_ux_profile: Path = Path("/srv/ag/ssd-state/chromium-ux-profile")
    sqlite_db_path: Path = Path("/srv/ag/ssd-state/hub.db")
    gemini_home: Path = field(default_factory=lambda: (Path.home() / ".gemini").resolve())

    stitch_url: str = "https://stitch.withgoogle.com/"
    ux_pilot_url: str = "https://uxpilot.ai/app"

    ntfy_enabled: bool = True
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""

    remote_protocol: str = "novnc"
    remote_port: int = 6080
    remote_desktop_url: str = ""
    rustdesk_id: str = ""

    @property
    def runtime_dir(self) -> Path:
        return self.ssd_state_root / "runtime"

    @property
    def ux_health_file(self) -> Path:
        return self.runtime_dir / "ux_session_health.json"

    @property
    def chromium_lock_file(self) -> Path:
        return self.runtime_dir / "chromium_ux.lock"

    @property
    def credentials_file(self) -> Path:
        return self.runtime_dir / "node_credentials.json"

    def save_paired_credentials(self, device_id: str, access_token: str, role: str | None = None) -> None:
        self.device_id = device_id
        self.bearer_token = access_token
        if role:
            self.device_role = role
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "device_id": self.device_id,
            "device_role": self.device_role,
            "access_token": self.bearer_token,
        }
        self.credentials_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        try:
            os.chmod(self.credentials_file, 0o600)
        except OSError:
            pass

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "NodeConfig":
        file_vars = parse_env_file(env_file or DEFAULT_ENV_FILE)
        merged = {**file_vars, **os.environ}

        def _bool(key: str, default: bool) -> bool:
            raw = merged.get(key)
            if raw is None:
                return default
            return raw.strip().lower() in ("1", "true", "yes", "on")

        role = merged.get("AG_DEVICE_ROLE", "HUB_AGENT")
        default_os = "windows" if os.name == "nt" else "linux"
        os_type = merged.get("AG_DEVICE_OS", default_os).strip().lower()
        if os_type not in ("linux", "windows"):
            os_type = default_os
        is_laptop_default = role == "LAPTOP_AGENT"

        base_default = r"C:\ag-platform" if os_type == "windows" else "/srv/ag"

        cfg = cls(
            device_id=merged.get("AG_DEVICE_ID", socket.gethostname()),
            device_name=merged.get("AG_DEVICE_NAME", socket.gethostname()),
            device_role=role,
            os_type=os_type,
            is_laptop=_bool("AG_IS_LAPTOP", is_laptop_default),
            tailscale_ip=merged.get("AG_TAILSCALE_IP", "127.0.0.1"),
            hub_base_url=merged.get("AG_HUB_BASE_URL", "http://127.0.0.1:8765").rstrip("/"),
            bearer_token=merged.get("AG_DEVICE_BEARER_TOKEN", ""),
            heartbeat_interval_seconds=int(merged.get("AG_HEARTBEAT_INTERVAL_SECONDS", "30")),
            listen_host=merged.get("AG_AGENT_LISTEN_HOST", "0.0.0.0"),
            listen_port=int(merged.get("AG_AGENT_LISTEN_PORT", "8766")),
            x11_display=merged.get("DISPLAY", ":0") or ":0",
            workspaces_inbox=Path(merged.get("AG_WORKSPACES_INBOX", f"{base_default}/workspaces/inbox")),
            workspaces_active=Path(merged.get("AG_WORKSPACES_ACTIVE", f"{base_default}/workspaces/active")),
            workspaces_outbox=Path(merged.get("AG_WORKSPACES_OUTBOX", f"{base_default}/workspaces/outbox")),
            workspaces_pkg_cache=Path(
                merged.get("AG_WORKSPACES_PKG_CACHE", f"{base_default}/workspaces/pkg-cache")
            ),
            ssd_state_root=Path(merged.get("AG_SSD_STATE_ROOT", f"{base_default}/ssd-state")),
            chromium_ux_profile=Path(
                merged.get("AG_CHROMIUM_UX_PROFILE_PATH", f"{base_default}/ssd-state/chromium-ux-profile")
            ),
            sqlite_db_path=Path(merged.get("AG_SQLITE_DB_PATH", f"{base_default}/ssd-state/hub.db")),
            gemini_home=Path(
                merged.get("AG_GEMINI_HOME", str((Path.home() / ".gemini").resolve()))
            ),
            stitch_url=merged.get("AG_STITCH_URL", "https://stitch.withgoogle.com/"),
            ux_pilot_url=merged.get("AG_UXPILOT_URL", "https://uxpilot.ai/app"),
            ntfy_enabled=_bool("AG_NTFY_ENABLED", True),
            ntfy_server=merged.get("AG_NTFY_SERVER", "https://ntfy.sh").rstrip("/"),
            ntfy_topic=merged.get("AG_NTFY_TOPIC", ""),
            remote_protocol=merged.get("AG_REMOTE_PROTOCOL", "novnc"),
            remote_port=int(merged.get("AG_REMOTE_PORT", "6080")),
            remote_desktop_url=merged.get("AG_REMOTE_DESKTOP_URL", ""),
            rustdesk_id=merged.get("AG_RUSTDESK_ID", ""),
        )

        # Muat kredensial hasil pairing sebelumnya bila tersedia
        if cfg.credentials_file.is_file():
            try:
                saved = json.loads(cfg.credentials_file.read_text(encoding="utf-8"))
                if saved.get("device_id"):
                    cfg.device_id = str(saved["device_id"])
                if saved.get("access_token") and (
                    not cfg.bearer_token or cfg.bearer_token.startswith("CHANGE_ME_")
                ):
                    cfg.bearer_token = str(saved["access_token"])
                if saved.get("device_role"):
                    cfg.device_role = str(saved["device_role"])
            except (OSError, json.JSONDecodeError):
                pass

        return cfg
