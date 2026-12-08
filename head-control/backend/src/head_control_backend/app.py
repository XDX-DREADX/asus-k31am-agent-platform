"""
Aplikasi FastAPI Control Plane (`head-control/backend`):
- Device Fleet & Pairing (15-min Pairing Token + QR Payload + Bootstrap Command)
- Job Queue & Routing (Target Node, Full-Auto UX Stitch/UX Pilot, Auto-Approve,
  Render & Sign-Off `implementation_plan.md`, Live Stream `transcript.jsonl`, & `outbox/`)
- System Telemetry, Personal Vault Status, Wi-Fi (`nmcli` shell=False),
  5 Gerbang Safe-Idle Shutdown, `Hold Shutdown`, & `Safe Shutdown Now`
- Strict CORS (LAN RFC1918, Tailscale Mesh, & Tauri Desktop/Android)
- Penyajian langsung build statis Website (`frontend/dist/`) di `/`
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import io
import json
import secrets
import stat
import urllib.error
import urllib.request
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .auth import extract_bearer_token, get_db, require_authenticated_device, require_roles
from .config import (
    ALLOWED_JOB_TRANSITIONS,
    PAIRING_TOKEN_TTL_SECONDS,
    STRICT_CORS_ORIGIN_REGEX,
    HubSettings,
)
from .db import HubDatabase, sha256_hex, utc_now_iso
from .events import HubEventBus, format_sse_frame, send_safe_ntfy_notification
from .system_ops import (
    SystemOperationError,
    collect_hub_local_telemetry,
    evaluate_five_shutdown_gates,
    scan_or_proxy_wifi,
    switch_or_proxy_wifi,
    trigger_system_shutdown,
)


# ------------------------------------------------------------------------------
# Pydantic Schemas
# ------------------------------------------------------------------------------
class IssuePairTokenRequest(BaseModel):
    intended_role: str = Field(default="LAPTOP_AGENT", pattern="^(HUB_AGENT|LAPTOP_AGENT|MAIN_DEVICE)$")
    device_label: str = Field(default="New Fleet Device", max_length=80)


class ClaimPairRequest(BaseModel):
    pairing_token: str = Field(..., min_length=6, max_length=128)
    name: str = Field(..., min_length=1, max_length=80)
    os_type: str = Field(default="linux", pattern="^(linux|windows)$")
    tailscale_ip: str | None = Field(default=None, max_length=64)
    is_laptop: bool = False
    battery_pct: int | None = Field(default=None, ge=0, le=100)
    remote_desktop_url: str | None = Field(default=None, max_length=256)
    remote_protocol: str = Field(default="novnc", pattern="^(novnc|rdp|rustdesk)$")
    remote_port: int = Field(default=6080, ge=1, le=65535)
    rustdesk_id: str | None = Field(default=None, max_length=64)


class HeartbeatRequest(BaseModel):
    device_id: str | None = None
    status: str = "IDLE"  # IDLE | BUSY | ONLINE | MAINTENANCE | SHUTTING_DOWN
    db_status: str | None = None
    os_type: str | None = Field(default=None, pattern="^(linux|windows)$")
    tailscale_ip: str | None = None
    is_laptop: bool = False
    battery_pct: int | None = Field(default=None, ge=0, le=100)
    active_job_id: str | None = None
    battery: dict[str, Any] | None = None
    metrics: dict[str, Any] | None = None
    ux_session: dict[str, Any] | None = None
    remote_desktop_url: str | None = Field(default=None, max_length=256)
    remote_protocol: str | None = Field(default=None, pattern="^(novnc|rdp|rustdesk)$")
    remote_port: int | None = Field(default=None, ge=1, le=65535)
    rustdesk_id: str | None = Field(default=None, max_length=64)


class CreateJobJsonRequest(BaseModel):
    job_id: str | None = Field(default=None, pattern="^[A-Za-z0-9_-]{4,64}$")
    inbox_sha256: str | None = Field(default=None, pattern="^[0-9a-fA-F]{64}$")
    project_name: str = Field(..., min_length=1, max_length=120)
    target_device_id: str | None = None
    stack: str = Field(default="auto", pattern="^(auto|nodejs|python|flutter)$")
    package_manager: str = Field(
        default="auto", pattern="^(auto|npm|pnpm|pip|uv|dart|flutter)$"
    )
    job_type: str = Field(default="new_project", pattern="^(new_project|handoff)$")
    source_conversation_id: str | None = Field(default=None, max_length=128)
    prompt: str = Field(default="Implement requested feature set.", max_length=8000)
    ux_enabled: bool = True
    ux_provider: str = Field(default="stitch", pattern="^(stitch|ux_pilot)$")
    auto_approve: bool = False
    plan_markdown: str | None = None


class JobTransitionRequest(BaseModel):
    state: str
    device_id: str | None = None
    plan_summary: str | None = None
    outbox_archive_path: str | None = None
    outbox_sha256: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    resolved_stack: str | None = Field(default=None, pattern="^(nodejs|python|flutter)$")
    resolved_package_manager: str | None = Field(
        default=None, pattern="^(npm|pnpm|pip|uv|dart|flutter)$"
    )


class CancelJobRequest(BaseModel):
    reason: str = Field(default="Cancelled by operator", max_length=300)


class UpdateJobStackRequest(BaseModel):
    stack: str = Field(..., pattern="^(auto|nodejs|python|flutter)$")
    package_manager: str = Field(..., pattern="^(auto|npm|pnpm|pip|uv|dart|flutter)$")


class ApprovePlanRequest(BaseModel):
    approved: bool = True
    action: str = Field(default="approve", pattern="^(approve|revise_ux|abort)$")
    feedback: str = Field(default="", max_length=2000)


class AppendLogRequest(BaseModel):
    level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARN|ERROR|AUDIT)$")
    event_type: str = Field(
        default="STDOUT",
        pattern="^(STATE_CHANGE|STDOUT|STDERR|INTEGRITY_CHECK|PLAN_EVENT|SYSTEM_EVENT)$",
    )
    message: str = Field(..., min_length=1, max_length=4000)
    state_at_log: str | None = None
    metadata: dict[str, Any] | None = None


class AckPullRequest(BaseModel):
    verified_sha256: str = Field(..., min_length=64, max_length=64)


class WifiSwitchRequest(BaseModel):
    ssid: str = Field(..., min_length=1, max_length=64)
    password: str | None = Field(default=None, max_length=128)
    priority_slot: int | None = Field(default=None, ge=1, le=3)
    target_device_id: str | None = None


class PowerHoldRequest(BaseModel):
    enabled: bool
    reason: str = Field(default="Operator hold from Head Control UI", max_length=200)
    ttl_minutes: int = Field(default=720, ge=1, le=10080)
    target_device_id: str | None = None


class PowerShutdownRequest(BaseModel):
    target_device_id: str | None = None
    force: bool = False
    delay_seconds: int = Field(default=0, ge=0, le=300)


class UXPolicyUpdateRequest(BaseModel):
    ux_auto_enabled: bool | None = None
    ux_primary_provider: str | None = Field(default=None, pattern="^(stitch|ux_pilot)$")
    plan_auto_approve: bool | None = None
    active_account_id: str | None = None


# ------------------------------------------------------------------------------
# Application Factory
# ------------------------------------------------------------------------------
def create_app(
    settings: HubSettings | None = None,
    subprocess_runner: Callable[..., Any] | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> FastAPI:
    cfg = settings or HubSettings.from_env()
    database = HubDatabase(cfg)
    event_bus = HubEventBus()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database.initialize()
        yield

    app = FastAPI(
        title="Head Control — ASUS K31AM-J Agentic Hub",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = database
    app.state.events = event_bus
    app.state.subprocess_runner = subprocess_runner
    app.state.http_opener = http_opener
    app.state.remote_sessions = {}

    # Pastikan skema terinisialisasi walau dipakai tanpa lifespan context di unit test sederhana
    database.initialize()

    # CORS Ketat: HANYA LAN RFC1918, Tailscale CGNAT/MagicDNS, localhost, & Tauri origins
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=STRICT_CORS_ORIGIN_REGEX,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
    )

    # --------------------------------------------------------------------------
    # Helper Internal
    # --------------------------------------------------------------------------
    def _serialize_device_row(row: Any) -> dict[str, Any]:
        d = dict(row)
        d.pop("auth_token_hash", None)
        caps_raw = d.pop("capabilities_json", "{}") or "{}"
        try:
            caps = json.loads(caps_raw)
        except json.JSONDecodeError:
            caps = {}
        d["is_laptop"] = bool(d.get("is_laptop", 0))
        d["worker_state"] = caps.get(
            "worker_state",
            "BUSY" if d.get("status") == "BUSY" else ("IDLE" if d.get("status") == "ONLINE" else d.get("status")),
        )
        d["telemetry"] = caps.get("telemetry", {})
        d["ux_session"] = caps.get("ux_session", {})
        d["active_job_id"] = caps.get("active_job_id")
        d["rustdesk_id"] = caps.get("rustdesk_id")
        return d

    def _serialize_job_row(row: Any) -> dict[str, Any]:
        j = dict(row)
        j["requires_ux_design"] = bool(j.get("requires_ux_design", 0))
        try:
            j["manifest"] = json.loads(j.get("manifest_json") or "{}")
        except json.JSONDecodeError:
            j["manifest"] = {}
        return j

    def _lookup_device(conn: Any, device_id: str | None) -> dict[str, Any] | None:
        if not device_id:
            return None
        r = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        return _serialize_device_row(r) if r else None

    def _notify_node_daemon(
        target_dev: dict[str, Any] | None,
        subpath: str,
        payload: dict[str, Any],
    ) -> bool:
        if not target_dev or target_dev.get("role") not in ("HUB_AGENT", "LAPTOP_AGENT"):
            return False
        ip = target_dev.get("tailscale_ip") or "127.0.0.1"
        url = f"http://{ip}:{cfg.agent_daemon_port}{subpath}"
        headers = {"Content-Type": "application/json"}
        if cfg.bootstrap_token:
            headers["Authorization"] = f"Bearer {cfg.bootstrap_token}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers=headers,
        )
        open_fn = app.state.http_opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=4) as resp:
                return 200 <= int(getattr(resp, "status", 200)) < 300
        except (OSError, urllib.error.URLError):
            return False

    # --------------------------------------------------------------------------
    # 0. Health Probe Publik (Tanpa Secret)
    # --------------------------------------------------------------------------
    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return {
            "status": "ok",
            "platform": "asus-k31am-agent-platform",
            "hub_device_id": cfg.hub_device_id,
            "hub_name": cfg.hub_device_name,
            "tailscale_ip": cfg.tailscale_ip,
            "timestamp": utc_now_iso(),
        }

    # --------------------------------------------------------------------------
    # 1. Device Fleet & Pairing (/api/devices, /api/devices/pair)
    # --------------------------------------------------------------------------
    @app.get("/api/devices")
    def list_devices(
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            db.refresh_stale_devices(conn)
            conn.commit()
            rows = conn.execute(
                """
                SELECT * FROM devices
                 ORDER BY CASE role
                            WHEN 'HUB_AGENT' THEN 0
                            WHEN 'LAPTOP_AGENT' THEN 1
                            ELSE 2
                          END,
                          created_at ASC
                """
            ).fetchall()

        devices = [_serialize_device_row(r) for r in rows]
        # Perkaya HUB_AGENT dengan telemetri real-time lokal bila belum terisi heartbeat eksternal
        for dev in devices:
            if dev["device_id"] == cfg.hub_device_id and not dev["telemetry"]:
                local_t = collect_hub_local_telemetry(cfg, runner=app.state.subprocess_runner)
                dev["telemetry"] = {
                    "cpu": local_t["cpu"],
                    "memory": local_t["memory"],
                    "temperature_c": local_t["cpu"]["temperature_c"],
                }
                dev["ux_session"] = local_t["ux_session"]

        online_count = sum(1 for d in devices if d["status"] in ("ONLINE", "BUSY"))
        return {
            "devices": devices,
            "total": len(devices),
            "online_count": online_count,
        }

    @app.get("/api/devices/{device_id}")
    def get_device_detail(
        device_id: str,
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Device not found.")
        return _serialize_device_row(row)

    @app.get("/api/devices/{device_id}/remote-session")
    def issue_remote_desktop_session(
        device_id: str,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        """
        Menerbitkan token sesi WebSocket jangka pendek (TTL 300s) untuk koneksi
        Remote Desktop (noVNC / RDP / RustDesk) pada perangkat target.
        """
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Device not found.")
        dev = _serialize_device_row(row)
        if dev["role"] == "MAIN_DEVICE":
            raise HTTPException(status_code=400, detail="Remote Desktop only applies to Agent/Hub nodes.")

        now_dt = dt.datetime.now(dt.timezone.utc)
        ttl_seconds = 300
        exp_dt = now_dt + dt.timedelta(seconds=ttl_seconds)
        expires_iso = exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        session_token = f"rds_{secrets.token_urlsafe(24)}"

        # Bersihkan sesi kedaluwarsa di memory
        now_ts = now_dt.timestamp()
        sessions: dict[str, dict[str, Any]] = app.state.remote_sessions
        for k in [sk for sk, sv in sessions.items() if float(sv.get("exp_ts", 0)) < now_ts]:
            sessions.pop(k, None)

        target_ip = dev.get("tailscale_ip") or ("127.0.0.1" if device_id == cfg.hub_device_id else "")
        remote_port = int(dev.get("remote_port") or 6080)
        remote_protocol = str(dev.get("remote_protocol") or "novnc")
        direct_ws = dev.get("remote_desktop_url") or (
            f"ws://{target_ip}:{remote_port}/websockify" if target_ip else None
        )

        sessions[session_token] = {
            "device_id": device_id,
            "issued_by": caller["device_id"],
            "target_ws_url": direct_ws,
            "target_host": target_ip or "127.0.0.1",
            "vnc_tcp_port": 5900,
            "exp_ts": exp_dt.timestamp(),
            "expires_at": expires_iso,
        }

        return {
            "device_id": device_id,
            "device_name": dev["name"],
            "os_type": dev.get("os_type", "linux"),
            "tailscale_ip": target_ip,
            "remote_protocol": remote_protocol,
            "remote_port": remote_port,
            "remote_desktop_url": direct_ws,
            "hub_proxy_ws_path": f"/ws/remote/{device_id}?session_token={session_token}",
            "session_token": session_token,
            "ttl_seconds": ttl_seconds,
            "expires_at": expires_iso,
            "rdp_address": f"{target_ip}:3389" if (target_ip and dev.get("os_type") == "windows") else None,
            "rustdesk_id": dev.get("rustdesk_id") or target_ip,
        }

    @app.websocket("/ws/remote/{device_id}")
    async def websocket_remote_desktop_proxy(websocket: WebSocket, device_id: str) -> None:
        session_token = websocket.query_params.get("session_token", "").strip()
        sessions: dict[str, dict[str, Any]] = app.state.remote_sessions
        sess = sessions.get(session_token)
        now_ts = dt.datetime.now(dt.timezone.utc).timestamp()

        if not sess or sess.get("device_id") != device_id or float(sess.get("exp_ts", 0)) < now_ts:
            await websocket.close(code=4401)
            return

        await websocket.accept()
        upstream_ws_url = sess.get("target_ws_url")
        target_host = str(sess.get("target_host") or "127.0.0.1")
        vnc_port = int(sess.get("vnc_tcp_port") or 5900)

        # Prioritas 1: Bridge WebSocket ke websockify node via `websockets`
        if upstream_ws_url:
            try:
                import websockets  # type: ignore[import-untyped]

                async with websockets.connect(upstream_ws_url, open_timeout=5, subprotocols=["binary"]) as upstream:  # type: ignore[arg-type]
                    async def _c2u() -> None:
                        while True:
                            msg = await websocket.receive_bytes()
                            await upstream.send(msg)

                    async def _u2c() -> None:
                        async for raw in upstream:
                            if isinstance(raw, (bytes, bytearray)):
                                await websocket.send_bytes(bytes(raw))
                            else:
                                await websocket.send_text(str(raw))

                    await asyncio.gather(_c2u(), _u2c())
                    return
            except (OSError, WebSocketDisconnect, Exception):
                pass

        # Fallback: Bridge TCP RFB langsung ke port 5900 jika node menjalankan VNC server lokal
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(target_host, vnc_port), timeout=4.0)
        except (OSError, asyncio.TimeoutError):
            await websocket.close(code=1013)
            return

        async def _ws_to_tcp() -> None:
            while True:
                data = await websocket.receive_bytes()
                writer.write(data)
                await writer.drain()

        async def _tcp_to_ws() -> None:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                await websocket.send_bytes(chunk)

        try:
            await asyncio.gather(_ws_to_tcp(), _tcp_to_ws())
        except WebSocketDisconnect:
            pass
        finally:
            writer.close()

    @app.delete("/api/devices/{device_id}")
    def revoke_device(
        device_id: str,
        _caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        if device_id == cfg.hub_device_id:
            raise HTTPException(status_code=400, detail="Cannot revoke primary HUB_AGENT device.")
        with db.connect() as conn:
            cur = conn.execute("DELETE FROM devices WHERE device_id = ?", (device_id,))
            conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Device not found.")
        event_bus.publish_nowait("device_revoked", {"device_id": device_id})
        return {"revoked": True, "device_id": device_id}

    @app.post("/api/devices/heartbeat")
    def receive_device_heartbeat(
        payload: HeartbeatRequest,
        caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        dev_id = payload.device_id or caller["device_id"]
        if caller["role"] != "HUB_AGENT" and dev_id != caller["device_id"]:
            raise HTTPException(status_code=403, detail="Cannot spoof heartbeat for another device.")

        raw_upper = payload.status.upper()
        if payload.db_status in ("ONLINE", "BUSY", "OFFLINE", "MAINTENANCE", "SHUTTING_DOWN"):
            db_status = payload.db_status
        elif raw_upper in ("IDLE", "ONLINE"):
            db_status = "ONLINE"
        elif raw_upper == "BUSY":
            db_status = "BUSY"
        elif raw_upper in ("MAINTENANCE", "SHUTTING_DOWN", "OFFLINE"):
            db_status = raw_upper
        else:
            db_status = "ONLINE"

        worker_state = "BUSY" if db_status == "BUSY" else ("IDLE" if db_status == "ONLINE" else db_status)
        caps_obj = {
            "worker_state": worker_state,
            "active_job_id": payload.active_job_id,
            "battery": payload.battery,
            "telemetry": payload.metrics or {},
            "ux_session": payload.ux_session or {},
            "rustdesk_id": payload.rustdesk_id,
        }
        now_iso = utc_now_iso()
        bat_pct = payload.battery_pct if payload.is_laptop else None

        with db.connect() as conn:
            conn.execute(
                """
                UPDATE devices
                   SET status = ?,
                       os_type = COALESCE(?, os_type),
                       tailscale_ip = COALESCE(?, tailscale_ip),
                       remote_desktop_url = COALESCE(?, remote_desktop_url),
                       remote_protocol = COALESCE(?, remote_protocol),
                       remote_port = COALESCE(?, remote_port),
                       is_laptop = ?,
                       battery_pct = ?,
                       last_heartbeat = ?,
                       capabilities_json = ?
                 WHERE device_id = ?
                """,
                (
                    db_status,
                    payload.os_type,
                    payload.tailscale_ip,
                    payload.remote_desktop_url,
                    payload.remote_protocol,
                    payload.remote_port,
                    1 if payload.is_laptop else 0,
                    bat_pct,
                    now_iso,
                    json.dumps(caps_obj),
                    dev_id,
                ),
            )
            conn.commit()

        event_bus.publish_nowait(
            "device_heartbeat",
            {"device_id": dev_id, "status": db_status, "worker_state": worker_state, "battery_pct": bat_pct},
        )
        return {"ok": True, "device_id": dev_id, "recorded_at": now_iso}

    @app.post("/api/devices/pair/token")
    def generate_pairing_token(
        req_body: IssuePairTokenRequest,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        """
        Menerbitkan Pairing Token 15 menit (TTL 900s) beserta QR payload JSON dan
        perintah bootstrap otomatis untuk fitur **Add Device**.
        """
        seg_a = secrets.token_hex(2).upper()
        seg_b = secrets.token_hex(3).upper()
        seg_c = secrets.token_hex(3).upper()
        raw_pair_token = f"HC-AG-{seg_a}-{seg_b}-{seg_c}"
        token_id = f"ptk_{uuid.uuid4().hex[:16]}"

        now_dt = dt.datetime.now(dt.timezone.utc)
        exp_dt = now_dt + dt.timedelta(seconds=PAIRING_TOKEN_TTL_SECONDS)
        expires_iso = exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO pairing_tokens (
                    token_id, token_hash, intended_role, device_label,
                    ttl_seconds, created_by_device_id, expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token_id,
                    sha256_hex(raw_pair_token),
                    req_body.intended_role,
                    req_body.device_label,
                    PAIRING_TOKEN_TTL_SECONDS,
                    caller["device_id"],
                    expires_iso,
                ),
            )
            conn.commit()

        hub_url = cfg.public_hub_url
        qr_payload = {
            "platform": "asus-k31am-agent-platform",
            "hub_url": hub_url,
            "pairing_token": raw_pair_token,
            "intended_role": req_body.intended_role,
            "device_label": req_body.device_label,
            "expires_at": expires_iso,
        }

        if req_body.intended_role == "LAPTOP_AGENT":
            linux_cmd = (
                f"sudo ./server-provisioning/setup_server.sh --os linux --device laptop --roles agent "
                f"--pair-token {raw_pair_token} --hub-url {hub_url}"
            )
            windows_cmd = (
                f"powershell -ExecutionPolicy Bypass -File .\\server-provisioning\\windows\\setup_windows_agent.ps1 "
                f"-DeviceType laptop -Roles agent -HubUrl {hub_url} -PairToken {raw_pair_token}"
            )
            daemon_cmd = f"ag-node-daemon --pair-token {raw_pair_token} --hub-url {hub_url}"
        elif req_body.intended_role == "HUB_AGENT":
            linux_cmd = (
                f"sudo ./server-provisioning/setup_server.sh --os linux --device pc --roles agent,hub,vault "
                f"--pair-token {raw_pair_token} --hub-url {hub_url}"
            )
            windows_cmd = (
                f"powershell -ExecutionPolicy Bypass -File .\\server-provisioning\\windows\\setup_windows_agent.ps1 "
                f"-DeviceType pc -Roles agent,hub,vault"
            )
            daemon_cmd = f"ag-node-daemon --pair-token {raw_pair_token} --hub-url {hub_url}"
        else:
            linux_cmd = (
                f"curl -fsSL -X POST {hub_url}/api/devices/pair "
                f"-H 'Content-Type: application/json' "
                f"-d '{{\"pairing_token\":\"{raw_pair_token}\",\"name\":\"{req_body.device_label}\"}}'"
            )
            windows_cmd = linux_cmd
            daemon_cmd = linux_cmd

        return {
            "pairing_token": raw_pair_token,
            "intended_role": req_body.intended_role,
            "device_label": req_body.device_label,
            "ttl_seconds": PAIRING_TOKEN_TTL_SECONDS,
            "expires_at": expires_iso,
            "hub_url": hub_url,
            "qr_payload": qr_payload,
            "qr_payload_string": json.dumps(qr_payload),
            "setup_commands": {
                "linux_provisioning": linux_cmd,
                "windows_provisioning": windows_cmd,
                "daemon_direct": daemon_cmd,
            },
        }

    @app.post("/api/devices/pair")
    def claim_pairing_token(
        req_body: ClaimPairRequest,
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        """Menukarkan `pairing_token` sekali pakai (TTL 15m) menjadi Bearer Token perangkat."""
        tok_hash = sha256_hex(req_body.pairing_token.strip())
        now_iso = utc_now_iso()

        with db.connect() as conn:
            pt_row = conn.execute(
                "SELECT * FROM pairing_tokens WHERE token_hash = ?",
                (tok_hash,),
            ).fetchone()
            if not pt_row:
                raise HTTPException(status_code=401, detail="Invalid pairing token.")
            if pt_row["used_at"] is not None:
                raise HTTPException(status_code=409, detail="Pairing token has already been used.")
            if str(pt_row["expires_at"]) < now_iso:
                raise HTTPException(status_code=401, detail="Pairing token has expired (15m TTL).")

            role = str(pt_row["intended_role"])
            slug_prefix = role.lower().replace("_", "-")
            new_device_id = f"{slug_prefix}-{uuid.uuid4().hex[:8]}"
            issued_access_token = f"ag_dev_{secrets.token_urlsafe(32)}"

            is_laptop_val = 1 if (req_body.is_laptop or role == "LAPTOP_AGENT") else 0
            bat_val = req_body.battery_pct if is_laptop_val == 1 else None

            conn.execute(
                """
                INSERT INTO devices (
                    device_id, name, role, os_type, tailscale_ip,
                    remote_desktop_url, remote_protocol, remote_port,
                    is_laptop, battery_pct,
                    status, last_heartbeat, auth_token_hash, capabilities_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ONLINE', ?, ?, ?)
                """,
                (
                    new_device_id,
                    req_body.name.strip(),
                    role,
                    req_body.os_type,
                    req_body.tailscale_ip,
                    req_body.remote_desktop_url,
                    req_body.remote_protocol,
                    req_body.remote_port,
                    is_laptop_val,
                    bat_val,
                    now_iso,
                    sha256_hex(issued_access_token),
                    json.dumps({"worker_state": "IDLE", "rustdesk_id": req_body.rustdesk_id}),
                ),
            )
            conn.execute(
                """
                UPDATE pairing_tokens
                   SET used_at = ?,
                       claimed_by_device_id = ?
                 WHERE token_id = ?
                """,
                (now_iso, new_device_id, pt_row["token_id"]),
            )
            conn.commit()

        event_bus.publish_nowait(
            "device_paired",
            {"device_id": new_device_id, "name": req_body.name.strip(), "role": role},
        )
        return {
            "device_id": new_device_id,
            "name": req_body.name.strip(),
            "role": role,
            "os_type": req_body.os_type,
            "access_token": issued_access_token,
            "heartbeat_interval_seconds": 30,
        }

    # --------------------------------------------------------------------------
    # 2. Job Queue, Routing, Approval, Live Transcript, & Outbox (/api/jobs)
    # --------------------------------------------------------------------------
    @app.get("/api/jobs")
    def list_jobs(
        state: str | None = Query(default=None),
        target_device_id: str | None = Query(default=None),
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if state:
            clauses.append("state = ?")
            params.append(state)
        if target_device_id:
            clauses.append("target_device_id = ?")
            params.append(target_device_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM jobs {where_sql} ORDER BY created_at DESC LIMIT 100",
                tuple(params),
            ).fetchall()

        return {"jobs": [_serialize_job_row(r) for r in rows]}

    @app.get("/api/jobs/outbox")
    def list_outbox_artifacts(
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        seen_paths: set[str] = set()

        with db.connect() as conn:
            rows = conn.execute(
                """
                SELECT job_id, project_name, target_device_id, state,
                       outbox_archive_path, outbox_sha256, updated_at
                  FROM jobs
                 WHERE state IN ('READY_FOR_PULL', 'DONE')
                    OR outbox_archive_path IS NOT NULL
                 ORDER BY updated_at DESC
                """
            ).fetchall()

        for r in rows:
            p_str = r["outbox_archive_path"]
            size_bytes = 0
            if p_str:
                seen_paths.add(str(Path(p_str).name))
                p_obj = Path(p_str)
                if p_obj.is_file():
                    size_bytes = p_obj.stat().st_size
            items.append(
                {
                    "job_id": r["job_id"],
                    "project_name": r["project_name"],
                    "target_device_id": r["target_device_id"],
                    "state": r["state"],
                    "filename": Path(p_str).name if p_str else f"{r['job_id']}-outbox.agpack.zip",
                    "sha256": r["outbox_sha256"],
                    "size_bytes": size_bytes,
                    "updated_at": r["updated_at"],
                }
            )

        if cfg.workspaces_outbox.is_dir():
            for f in sorted(cfg.workspaces_outbox.glob("*.agpack.zip")):
                if f.name in seen_paths:
                    continue
                sha_sidecar = Path(f"{f}.sha256")
                sha_val = (
                    sha_sidecar.read_text(encoding="utf-8").split()[0]
                    if sha_sidecar.is_file()
                    else None
                )
                items.append(
                    {
                        "job_id": f.stem.replace(".agpack", ""),
                        "project_name": f.stem.replace(".agpack", ""),
                        "target_device_id": cfg.hub_device_id,
                        "state": "READY_FOR_PULL",
                        "filename": f.name,
                        "sha256": sha_val,
                        "size_bytes": f.stat().st_size,
                        "updated_at": utc_now_iso(),
                    }
                )

        return {"outbox": items, "count": len(items)}

    @app.post("/api/jobs", status_code=status.HTTP_201_CREATED)
    async def create_and_route_job(
        request: Request,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        """
        Menerima pengiriman job baru ke `target_device_id` tertentu:
        - Mendukung `application/json` (dari Web/Tauri UI)
        - Mendukung `multipart/form-data` (dari `ag-pack` CLI lengkap dengan file `.agpack.zip`)
        """
        content_type = request.headers.get("content-type", "").lower()
        cfg.workspaces_inbox.mkdir(parents=True, exist_ok=True)
        job_id = f"agt_{uuid.uuid4().hex[:8]}"

        inbox_file_path: str | None = None
        inbox_sha256: str | None = None
        plan_md: str | None = None
        job_type = "new_project"
        source_conv_id: str | None = None

        if "multipart/form-data" in content_type:
            form = await request.form()
            manifest_raw = str(form.get("manifest_json") or "{}")
            manifest_obj = json.loads(manifest_raw)
            job_id = str(manifest_obj.get("job_id") or job_id)
            project_name = str(manifest_obj.get("project_name") or "untitled-project")
            stack_info = manifest_obj.get("stack", {})
            stack = str(stack_info.get("name") or "auto")
            pm = str(stack_info.get("package_manager") or ("auto" if stack == "auto" else "pnpm"))
            ux_enabled = bool(manifest_obj.get("ux_design", {}).get("enabled", False))
            ux_provider = str(manifest_obj.get("ux_design", {}).get("provider", "stitch"))
            require_approval = bool(manifest_obj.get("task", {}).get("require_plan_approval", True))
            target_device_id = str(form.get("target_device_id") or cfg.hub_device_id)
            supplied_sha = str(form.get("archive_sha256") or "").strip().lower()
            job_type = str(form.get("job_type") or manifest_obj.get("job_type") or "new_project")
            if job_type not in ("new_project", "handoff"):
                job_type = "new_project"
            source_conv_id = (
                manifest_obj.get("antigravity_context", {}).get("conversation_id")
                or form.get("source_conversation_id")
            )

            upload = form.get("archive")
            if isinstance(upload, UploadFile) or hasattr(upload, "read"):
                raw_bytes = await upload.read()  # type: ignore[union-attr]
                actual_sha = hashlib.sha256(raw_bytes).hexdigest()
                if supplied_sha and supplied_sha != actual_sha:
                    raise HTTPException(
                        status_code=400,
                        detail="Uploaded archive SHA-256 does not match archive_sha256.",
                    )
                dst_archive = cfg.workspaces_inbox / f"{job_id}.agpack.zip"
                dst_archive.write_bytes(raw_bytes)
                Path(f"{dst_archive}.sha256").write_text(
                    f"{actual_sha}  {dst_archive.name}\n",
                    encoding="utf-8",
                )
                inbox_file_path = str(dst_archive)
                inbox_sha256 = actual_sha
        else:
            body_json = await request.json()
            parsed = CreateJobJsonRequest(**body_json)
            if parsed.job_id:
                job_id = parsed.job_id
            project_name = parsed.project_name
            target_device_id = parsed.target_device_id or cfg.hub_device_id
            stack = parsed.stack
            pm = "auto" if stack == "auto" else parsed.package_manager
            ux_enabled = parsed.ux_enabled
            ux_provider = parsed.ux_provider
            require_approval = not parsed.auto_approve
            plan_md = parsed.plan_markdown
            job_type = parsed.job_type
            source_conv_id = parsed.source_conversation_id

            # Dukungan pengiriman cepat via LAN SMB ke /srv/ag/workspaces/inbox/<job_id>.agpack.zip
            smb_candidate = cfg.workspaces_inbox / f"{job_id}.agpack.zip"
            if smb_candidate.is_file():
                actual_sha = hashlib.sha256(smb_candidate.read_bytes()).hexdigest()
                if parsed.inbox_sha256 and parsed.inbox_sha256.lower() != actual_sha:
                    raise HTTPException(
                        status_code=400,
                        detail="LAN SMB inbox archive SHA-256 does not match inbox_sha256.",
                    )
                inbox_file_path = str(smb_candidate)
                inbox_sha256 = actual_sha
            elif parsed.inbox_sha256:
                inbox_sha256 = parsed.inbox_sha256.lower()
            manifest_obj = {
                "manifest_version": "1.0",
                "project_name": project_name,
                "job_id": job_id,
                "source_device_id": caller["device_id"],
                "created_at": utc_now_iso(),
                "stack": {"name": stack, "package_manager": pm, "runtime_version": "auto"},
                "paths": {
                    "workspace_root": "{{WORKSPACE_ROOT}}",
                    "gemini_home": "{{GEMINI_HOME}}",
                    "config_files_normalized": [],
                },
                "ux_design": {"enabled": ux_enabled, "provider": ux_provider},
                "task": {
                    "prompt": parsed.prompt,
                    "require_plan_approval": require_approval,
                    "commands": {},
                },
                "integrity": {
                    "algorithm": "sha256",
                    "archive_sha256": inbox_sha256 or ("0" * 64),
                    "file_count": 1,
                },
            }

        # Validasi pasangan stack & package_manager terhadap kontrak
        valid_pairs = {
            "auto": ("auto",),
            "nodejs": ("npm", "pnpm"),
            "python": ("pip", "uv"),
            "flutter": ("dart", "flutter"),
        }
        if stack == "auto":
            pm = "auto"
        if pm not in valid_pairs.get(stack, ()):
            raise HTTPException(
                status_code=422,
                detail=f"Invalid package_manager '{pm}' for stack '{stack}'.",
            )

        with db.connect() as conn:
            target_dev = _lookup_device(conn, target_device_id)
            if not target_dev:
                raise HTTPException(
                    status_code=404,
                    detail=f"Target device '{target_device_id}' is not registered.",
                )
            if target_dev["role"] == "MAIN_DEVICE":
                raise HTTPException(
                    status_code=400,
                    detail="Cannot route execution job to a MAIN_DEVICE controller.",
                )

            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, project_name, job_type, source_conversation_id,
                    submitted_by_device_id, target_device_id,
                    stack, package_manager, state, requires_ux_design, manifest_json,
                    inbox_archive_path, inbox_sha256, active_workspace_path, plan_summary
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    project_name,
                    job_type,
                    source_conv_id,
                    caller["device_id"],
                    target_device_id,
                    stack,
                    pm,
                    1 if ux_enabled else 0,
                    json.dumps(manifest_obj),
                    inbox_file_path,
                    inbox_sha256,
                    str(cfg.workspaces_active / job_id),
                    plan_md,
                ),
            )
            conn.execute(
                """
                INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message, metadata_json)
                VALUES (?, ?, 'QUEUED', 'INFO', 'STATE_CHANGE', ?, ?)
                """,
                (
                    job_id,
                    target_device_id,
                    f"[INIT] Queued {project_name} ({stack}/{pm}) -> {target_dev['name']} "
                    f"(UX={'ON:' + ux_provider if ux_enabled else 'OFF'}, "
                    f"Gate={'Auto-Approve' if not require_approval else 'Manual Approval'})",
                    json.dumps({"ux_provider": ux_provider, "auto_approve": not require_approval}),
                ),
            )
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            conn.commit()

        job_dict = _serialize_job_row(row)
        event_bus.publish_nowait("job_created", job_dict)

        if inbox_file_path:
            _notify_node_daemon(
                target_dev,
                "/agent/v1/jobs",
                {
                    "job_id": job_id,
                    "job_type": job_type,
                    "conversation_id": source_conv_id,
                    "archive_path": inbox_file_path,
                    "expected_sha256": inbox_sha256,
                    "ux_provider": ux_provider,
                    "ux_enabled": ux_enabled,
                    "require_plan_approval": require_approval,
                },
            )

        return job_dict

    @app.post("/api/jobs/handoff", status_code=status.HTTP_201_CREATED)
    async def submit_handoff_job(
        request: Request,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        """
        Menerima unggahan paket `.agpack.zip` + `.sha256` proyek setengah jalan
        dari Antigravity komputer utama, memverifikasi SHA-256 & proteksi Zip Slip
        sebelum memasukkan ke `/srv/ag/workspaces/inbox/` dan mengantrekan job `handoff`.
        """
        form = await request.form()
        upload = form.get("archive")
        if not (isinstance(upload, UploadFile) or hasattr(upload, "read")):
            raise HTTPException(status_code=400, detail="File archive (.agpack.zip) wajib diunggah.")

        raw_bytes = await upload.read()  # type: ignore[union-attr]
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="File arsip handoff kosong.")

        actual_sha = hashlib.sha256(raw_bytes).hexdigest()

        # Cek kecocokan SHA-256 dari field archive_sha256 maupun file .sha256 opsional
        expected_sha = str(form.get("archive_sha256") or "").strip().lower()
        sha_upload = form.get("sha256_file")
        if not expected_sha and (isinstance(sha_upload, UploadFile) or hasattr(sha_upload, "read")):
            sha_raw = (await sha_upload.read()).decode("utf-8", errors="replace").strip()  # type: ignore[union-attr]
            if sha_raw:
                expected_sha = sha_raw.split()[0].lower()

        if expected_sha:
            if len(expected_sha) != 64 or any(c not in "0123456789abcdef" for c in expected_sha):
                raise HTTPException(status_code=400, detail="Format SHA-256 handoff tidak valid.")
            if not secrets.compare_digest(expected_sha, actual_sha):
                raise HTTPException(
                    status_code=400,
                    detail="Handoff archive SHA-256 mismatch (file korup atau tidak cocok).",
                )

        # Validasi struktur ZIP & proteksi Zip Slip sebelum menulis 1 byte pun ke inbox
        manifest_obj: dict[str, Any] = {}
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r") as zf:
                bad_entry = zf.testzip()
                if bad_entry is not None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"CRC-32 arsip handoff korup pada entri '{bad_entry}'.",
                    )
                for info in zf.infolist():
                    fname = info.filename
                    if (
                        not fname
                        or "\x00" in fname
                        or fname.startswith(("/", "\\"))
                        or ":" in fname
                        or ".." in fname.replace("\\", "/").split("/")
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail=f"Zip Slip / path traversal ditolak pada arsip handoff: '{fname}'.",
                        )
                    unix_mode = (info.external_attr >> 16) & 0xFFFF
                    if unix_mode and stat.S_ISLNK(unix_mode):
                        raise HTTPException(
                            status_code=400,
                            detail=f"Symlink terlarang di dalam arsip handoff: '{fname}'.",
                        )
                if "ag-manifest.json" in zf.namelist():
                    manifest_obj = json.loads(zf.read("ag-manifest.json").decode("utf-8"))
        except HTTPException:
            raise
        except (zipfile.BadZipFile, OSError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Arsip handoff tidak valid: {exc}") from exc

        job_id = str(form.get("job_id") or manifest_obj.get("job_id") or f"agh_{uuid.uuid4().hex[:8]}")
        raw_filename = str(getattr(upload, "filename", "") or "handoff-project.agpack.zip")
        fallback_proj = raw_filename.replace(".agpack.zip", "").replace(".zip", "") or "handoff-project"
        project_name = str(form.get("project_name") or manifest_obj.get("project_name") or fallback_proj).strip()
        target_device_id = str(form.get("target_device_id") or cfg.hub_device_id).strip()
        resume_prompt = str(form.get("resume_prompt") or "").strip()

        stack_info = manifest_obj.get("stack", {})
        stack = str(stack_info.get("name") or "auto")
        pm = str(stack_info.get("package_manager") or ("auto" if stack == "auto" else "pnpm"))
        valid_pairs = {
            "auto": ("auto",),
            "nodejs": ("npm", "pnpm"),
            "python": ("pip", "uv"),
            "flutter": ("dart", "flutter"),
        }
        if stack not in valid_pairs or pm not in valid_pairs[stack]:
            stack, pm = "auto", "auto"

        ux_raw = form.get("ux_enabled")
        ux_enabled = (
            str(ux_raw).lower() in ("1", "true", "yes")
            if ux_raw is not None
            else bool(manifest_obj.get("ux_design", {}).get("enabled", False))
        )
        ux_provider = str(
            form.get("ux_provider") or manifest_obj.get("ux_design", {}).get("provider", "stitch")
        )
        if ux_provider not in ("stitch", "ux_pilot"):
            ux_provider = "stitch"

        auto_app_raw = form.get("auto_approve")
        require_approval = (
            str(auto_app_raw).lower() not in ("1", "true", "yes")
            if auto_app_raw is not None
            else bool(manifest_obj.get("task", {}).get("require_plan_approval", False))
        )

        source_conv_id = str(
            form.get("source_conversation_id")
            or manifest_obj.get("antigravity_context", {}).get("conversation_id")
            or ""
        ).strip() or None

        manifest_obj["job_id"] = job_id
        manifest_obj["job_type"] = "handoff"
        manifest_task = dict(manifest_obj.get("task", {}))
        if resume_prompt:
            manifest_task["resume_prompt"] = resume_prompt
        manifest_obj["task"] = manifest_task

        with db.connect() as conn:
            target_dev = _lookup_device(conn, target_device_id)
            if not target_dev:
                raise HTTPException(
                    status_code=404,
                    detail=f"Target device '{target_device_id}' is not registered.",
                )
            if target_dev["role"] == "MAIN_DEVICE":
                raise HTTPException(
                    status_code=400,
                    detail="Cannot route handoff job to a MAIN_DEVICE controller.",
                )

            cfg.workspaces_inbox.mkdir(parents=True, exist_ok=True)
            dst_archive = cfg.workspaces_inbox / f"{job_id}.agpack.zip"
            dst_archive.write_bytes(raw_bytes)
            Path(f"{dst_archive}.sha256").write_text(
                f"{actual_sha}  {dst_archive.name}\n",
                encoding="utf-8",
            )

            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, project_name, job_type, source_conversation_id,
                    submitted_by_device_id, target_device_id,
                    stack, package_manager, state, requires_ux_design, manifest_json,
                    inbox_archive_path, inbox_sha256, active_workspace_path
                )
                VALUES (?, ?, 'handoff', ?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    project_name,
                    source_conv_id,
                    caller["device_id"],
                    target_device_id,
                    stack,
                    pm,
                    1 if ux_enabled else 0,
                    json.dumps(manifest_obj),
                    str(dst_archive),
                    actual_sha,
                    str(cfg.workspaces_active / job_id),
                ),
            )
            conn.execute(
                """
                INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message, metadata_json)
                VALUES (?, ?, 'QUEUED', 'INFO', 'STATE_CHANGE', ?, ?)
                """,
                (
                    job_id,
                    target_device_id,
                    f"[HANDOFF] Queued resume package '{project_name}' ({stack}/{pm}) -> {target_dev['name']}",
                    json.dumps({"job_type": "handoff", "source_conversation_id": source_conv_id}),
                ),
            )
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            conn.commit()

        job_dict = _serialize_job_row(row)
        event_bus.publish_nowait("job_created", job_dict)
        _notify_node_daemon(
            target_dev,
            "/agent/v1/jobs",
            {
                "job_id": job_id,
                "job_type": "handoff",
                "conversation_id": source_conv_id,
                "resume_prompt": resume_prompt or None,
                "archive_path": str(dst_archive),
                "expected_sha256": actual_sha,
                "ux_provider": ux_provider,
                "ux_enabled": ux_enabled,
                "require_plan_approval": require_approval,
            },
        )
        return job_dict

    @app.get("/api/jobs/events")
    async def stream_job_events_sse(
        request: Request,
        _caller: dict[str, Any] = Depends(require_authenticated_device),
    ) -> StreamingResponse:
        async def _gen() -> AsyncIterator[str]:
            yield format_sse_frame("connected", {"status": "streaming", "timestamp": utc_now_iso()})
            sub = event_bus.subscribe()
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        evt = await asyncio.wait_for(sub.__anext__(), timeout=15.0)
                        yield format_sse_frame(str(evt["event"]), dict(evt["data"]))
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                await sub.aclose()  # type: ignore[attr-defined]

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/jobs/{job_id}")
    def get_job_detail(
        job_id: str,
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found.")
        return _serialize_job_row(row)

    @app.get("/api/jobs/{job_id}/plan")
    def get_job_implementation_plan(
        job_id: str,
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT job_id, project_name, state, active_workspace_path, plan_summary, plan_approved_at FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found.")

        md_content = row["plan_summary"] or ""
        ws_path = row["active_workspace_path"]
        if ws_path:
            plan_file = Path(ws_path) / "implementation_plan.md"
            if plan_file.is_file():
                md_content = plan_file.read_text(encoding="utf-8", errors="replace")

        if not md_content:
            md_content = (
                f"## Implementation Plan — {row['project_name']}\n\n"
                "Waiting for agent worker to publish `implementation_plan.md`...\n"
            )

        return {
            "job_id": job_id,
            "state": row["state"],
            "approved_at": row["plan_approved_at"],
            "markdown": md_content,
        }

    @app.post("/api/jobs/{job_id}/approve")
    def approve_or_revise_job_plan(
        job_id: str,
        req_body: ApprovePlanRequest,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Job not found.")
            cur_state = str(row["state"])
            if cur_state != "WAITING_PLAN_APPROVAL":
                raise HTTPException(
                    status_code=409,
                    detail=f"Job is in state '{cur_state}', expected 'WAITING_PLAN_APPROVAL'.",
                )

            if req_body.approved and req_body.action == "approve":
                next_state = "CODING"
                approved_at = utc_now_iso()
                approved_by = caller["device_id"]
                log_msg = "[EXEC] Operator approved implementation_plan.md — starting codegen"
            elif req_body.action == "revise_ux":
                next_state = "UX_DESIGNING"
                approved_at = None
                approved_by = None
                log_msg = f"[GATE] Operator requested UX/Plan revision: {req_body.feedback or 'revise'}"
            else:
                next_state = "FAILED_INTEGRITY_HALT"
                approved_at = None
                approved_by = None
                log_msg = "[HALT] Operator aborted implementation plan."

            conn.execute(
                """
                UPDATE jobs
                   SET state = ?,
                       plan_approved_by = COALESCE(?, plan_approved_by),
                       plan_approved_at = COALESCE(?, plan_approved_at)
                 WHERE job_id = ?
                """,
                (next_state, approved_by, approved_at, job_id),
            )
            conn.execute(
                """
                INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message)
                VALUES (?, ?, ?, 'AUDIT', 'PLAN_EVENT', ?)
                """,
                (job_id, caller["device_id"], next_state, log_msg),
            )
            target_dev = _lookup_device(conn, row["target_device_id"])
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            conn.commit()

        _notify_node_daemon(
            target_dev,
            f"/agent/v1/jobs/{job_id}/plan-decision",
            {
                "approved": req_body.approved,
                "action": req_body.action,
                "feedback": req_body.feedback,
            },
        )
        serialized = _serialize_job_row(updated)
        event_bus.publish_nowait("job_updated", serialized)
        event_bus.publish_nowait(
            "transcript_line",
            {"job_id": job_id, "timestamp": utc_now_iso(), "state": next_state, "message": log_msg},
        )
        return serialized

    @app.post("/api/jobs/{job_id}/transition")
    def transition_job_state(
        job_id: str,
        req_body: JobTransitionRequest,
        caller: dict[str, Any] = Depends(require_roles("HUB_AGENT", "LAPTOP_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Job not found.")

            cur_state = str(row["state"])
            next_state = req_body.state
            if next_state != cur_state:
                allowed = ALLOWED_JOB_TRANSITIONS.get(cur_state, frozenset())
                if next_state not in allowed:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Transition {cur_state} -> {next_state} violates shared/contract.yaml.",
                    )

            now_iso = utc_now_iso()
            started_at = now_iso if (cur_state == "QUEUED" and next_state == "UNPACKING") else None
            completed_at = now_iso if next_state in ("DONE", "CANCELLED", "FAILED_INTEGRITY_HALT") else None

            conn.execute(
                """
                UPDATE jobs
                   SET state = ?,
                       stack = COALESCE(?, stack),
                       package_manager = COALESCE(?, package_manager),
                       plan_summary = COALESCE(?, plan_summary),
                       outbox_archive_path = COALESCE(?, outbox_archive_path),
                       outbox_sha256 = COALESCE(?, outbox_sha256),
                       error_code = COALESCE(?, error_code),
                       error_message = COALESCE(?, error_message),
                       started_at = COALESCE(?, started_at),
                       completed_at = COALESCE(?, completed_at)
                 WHERE job_id = ?
                """,
                (
                    next_state,
                    req_body.resolved_stack,
                    req_body.resolved_package_manager,
                    req_body.plan_summary,
                    req_body.outbox_archive_path,
                    req_body.outbox_sha256,
                    req_body.error_code,
                    req_body.error_message,
                    started_at,
                    completed_at,
                    job_id,
                ),
            )
            log_text = f"[{next_state}] State changed {cur_state} -> {next_state}"
            conn.execute(
                """
                INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message)
                VALUES (?, ?, ?, 'INFO', 'STATE_CHANGE', ?)
                """,
                (job_id, caller["device_id"], next_state, log_text),
            )
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            conn.commit()

        # Kirim push notification ntfy.sh sesuai kontrak untuk state yang membutuhkan perhatian user
        ntfy_map: dict[str, tuple[str, int, list[str]]] = {
            "WAITING_PLAN_APPROVAL": ("[AG-Hub] Persetujuan Plan Diperlukan", 4, ["clipboard", "hourglass"]),
            "READY_FOR_PULL": ("[AG-Hub] Paket Outbox Siap Di-Pull", 3, ["package", "white_check_mark"]),
            "FAILED_INTEGRITY_HALT": ("[AG-Hub] FAILED_INTEGRITY_HALT", 5, ["rotating_light", "octagonal_sign"]),
            "SESSION_EXPIRED": ("[AG-Hub] Sesi UX Kedaluwarsa", 4, ["key", "warning"]),
        }
        if next_state in ntfy_map:
            title, prio, tags = ntfy_map[next_state]
            send_safe_ntfy_notification(
                cfg,
                title=title,
                message=f"Job {job_id} pada perangkat {caller['name']} berada di status {next_state}.",
                priority=prio,
                tags=tags,
                http_opener=app.state.http_opener,
            )

        serialized = _serialize_job_row(updated)
        event_bus.publish_nowait("job_updated", serialized)
        event_bus.publish_nowait(
            "transcript_line",
            {"job_id": job_id, "timestamp": utc_now_iso(), "state": next_state, "message": log_text},
        )
        return serialized

    @app.post("/api/jobs/{job_id}/logs")
    def append_job_transcript_log(
        job_id: str,
        req_body: AppendLogRequest,
        caller: dict[str, Any] = Depends(require_roles("HUB_AGENT", "LAPTOP_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT state FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Job not found.")
            st = req_body.state_at_log or str(row["state"])
            cur = conn.execute(
                """
                INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    caller["device_id"],
                    st,
                    req_body.level,
                    req_body.event_type,
                    req_body.message,
                    json.dumps(req_body.metadata) if req_body.metadata else None,
                ),
            )
            log_id = cur.lastrowid
            conn.commit()

        entry = {
            "log_id": log_id,
            "job_id": job_id,
            "device_id": caller["device_id"],
            "state": st,
            "level": req_body.level,
            "event_type": req_body.event_type,
            "message": req_body.message,
            "timestamp": utc_now_iso(),
        }
        event_bus.publish_nowait("transcript_line", entry)
        return entry

    def _collect_transcript_entries(db: HubDatabase, job_id: str) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        with db.connect() as conn:
            job_row = conn.execute(
                "SELECT active_workspace_path FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if not job_row:
                raise HTTPException(status_code=404, detail="Job not found.")

            log_rows = conn.execute(
                "SELECT * FROM job_logs WHERE job_id = ? ORDER BY log_id ASC LIMIT 500",
                (job_id,),
            ).fetchall()

        for lr in log_rows:
            entries.append(
                {
                    "log_id": lr["log_id"],
                    "job_id": lr["job_id"],
                    "timestamp": lr["created_at"],
                    "state": lr["state_at_log"],
                    "level": lr["level"],
                    "event_type": lr["event_type"],
                    "message": lr["message"],
                }
            )

        # Sertakan pula baris dari file transcript.jsonl di workspace bila ada
        ws_str = job_row["active_workspace_path"]
        if ws_str:
            transcript_file = Path(ws_str) / "transcript.jsonl"
            if transcript_file.is_file():
                for idx, raw_ln in enumerate(
                    transcript_file.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
                ):
                    if not raw_ln.strip():
                        continue
                    try:
                        parsed = json.loads(raw_ln)
                        msg = str(parsed.get("message") or parsed.get("content") or raw_ln)
                        ts = str(parsed.get("timestamp") or utc_now_iso())
                    except json.JSONDecodeError:
                        msg = raw_ln
                        ts = utc_now_iso()
                    entries.append(
                        {
                            "log_id": 100000 + idx,
                            "job_id": job_id,
                            "timestamp": ts,
                            "state": "CODING",
                            "level": "INFO",
                            "event_type": "STDOUT",
                            "message": msg,
                        }
                    )
        return entries

    @app.get("/api/jobs/{job_id}/transcript")
    def get_job_transcript(
        job_id: str,
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        entries = _collect_transcript_entries(db, job_id)
        jsonl_text = "\n".join(json.dumps(item) for item in entries)
        return {"job_id": job_id, "entries": entries, "jsonl": jsonl_text}

    @app.get("/api/jobs/{job_id}/transcript/stream")
    async def stream_job_transcript_sse(
        job_id: str,
        request: Request,
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> StreamingResponse:
        initial = _collect_transcript_entries(db, job_id)

        async def _gen() -> AsyncIterator[str]:
            for item in initial:
                yield format_sse_frame("transcript_line", item)
            sub = event_bus.subscribe()
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        evt = await asyncio.wait_for(sub.__anext__(), timeout=15.0)
                        if evt["event"] == "transcript_line" and evt["data"].get("job_id") == job_id:
                            yield format_sse_frame("transcript_line", dict(evt["data"]))
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                await sub.aclose()  # type: ignore[attr-defined]

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/jobs/{job_id}/artifact")
    def download_job_artifact(
        job_id: str,
        kind: str = Query(default="auto", pattern="^(auto|inbox|outbox)$"),
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> FileResponse:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT inbox_archive_path, outbox_archive_path FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found.")

        selected = (
            row["outbox_archive_path"]
            if kind in ("auto", "outbox") and row["outbox_archive_path"]
            else row["inbox_archive_path"]
        )
        if not selected or not Path(selected).is_file():
            raise HTTPException(status_code=404, detail="Artifact archive file not found on disk.")
        return FileResponse(
            path=str(selected),
            media_type="application/zip",
            filename=Path(selected).name,
        )

    @app.post("/api/jobs/{job_id}/ack-pull")
    def acknowledge_outbox_pull(
        job_id: str,
        req_body: AckPullRequest,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Job not found.")
            if row["state"] != "READY_FOR_PULL":
                raise HTTPException(status_code=409, detail="Job is not in READY_FOR_PULL state.")
            expected = (row["outbox_sha256"] or "").lower()
            if expected and expected != req_body.verified_sha256.lower():
                raise HTTPException(status_code=400, detail="SHA-256 mismatch on pulled outbox archive.")

            now_iso = utc_now_iso()
            conn.execute(
                "UPDATE jobs SET state = 'DONE', completed_at = ? WHERE job_id = ?",
                (now_iso, job_id),
            )
            conn.execute(
                """
                INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message)
                VALUES (?, ?, 'DONE', 'AUDIT', 'INTEGRITY_CHECK', '[DONE] Outbox archive pulled & SHA-256 verified by Main Device')
                """,
                (job_id, caller["device_id"]),
            )
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            conn.commit()

        serialized = _serialize_job_row(updated)
        event_bus.publish_nowait("job_updated", serialized)
        return serialized

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_or_abort_job(
        job_id: str,
        req_body: CancelJobRequest | None = None,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        """
        Membatalkan antrean QUEUED atau menghentikan paksa job aktif di Agent Device
        (`POST /local/jobs/{job_id}/cancel`), lalu menandai job sebagai CANCELLED.
        """
        reason = (req_body.reason if req_body else "Cancelled by operator").strip() or "Cancelled by operator"
        now_iso = utc_now_iso()
        target_dev: dict[str, Any] | None = None

        with db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Job not found.")
            cur_state = str(row["state"])
            if "CANCELLED" not in ALLOWED_JOB_TRANSITIONS.get(cur_state, frozenset()):
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot cancel job in terminal state '{cur_state}'.",
                )

            inbox_raw = row["inbox_archive_path"]
            if cur_state == "QUEUED" and inbox_raw:
                inbox_p = Path(str(inbox_raw))
                inbox_p.unlink(missing_ok=True)
                Path(f"{inbox_p}.sha256").unlink(missing_ok=True)

            if cur_state != "QUEUED":
                target_dev = _lookup_device(conn, row["target_device_id"])

            conn.execute(
                """
                UPDATE jobs
                   SET state = 'CANCELLED',
                       error_code = 'USER_CANCELLED',
                       error_message = ?,
                       completed_at = COALESCE(completed_at, ?)
                 WHERE job_id = ?
                """,
                (reason, now_iso, job_id),
            )
            log_msg = f"[CANCELLED] Job aborted from {cur_state}: {reason}"
            conn.execute(
                """
                INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message)
                VALUES (?, ?, 'CANCELLED', 'AUDIT', 'STATE_CHANGE', ?)
                """,
                (job_id, caller["device_id"], log_msg),
            )
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            conn.commit()

        if target_dev is not None:
            _notify_node_daemon(
                target_dev,
                f"/local/jobs/{job_id}/cancel",
                {"job_id": job_id, "reason": reason},
            )
            send_safe_ntfy_notification(
                cfg,
                title="[AG-Hub] Job Dibatalkan",
                message=f"Job {job_id} pada node {target_dev['name']} dihentikan oleh operator.",
                priority=3,
                tags=["octagonal_sign"],
                http_opener=app.state.http_opener,
            )

        serialized = _serialize_job_row(updated)
        event_bus.publish_nowait("job_updated", serialized)
        event_bus.publish_nowait(
            "transcript_line",
            {"job_id": job_id, "timestamp": now_iso, "state": "CANCELLED", "message": log_msg},
        )
        return serialized

    @app.delete("/api/jobs/{job_id}")
    def delete_terminal_job(
        job_id: str,
        _caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        """Menghapus job berstatus terminal (CANCELLED, DONE, atau FAILED_INTEGRITY_HALT)."""
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Job not found.")
            cur_state = str(row["state"])
            if cur_state not in ("CANCELLED", "DONE", "FAILED_INTEGRITY_HALT"):
                raise HTTPException(
                    status_code=409,
                    detail=f"Only terminal jobs (CANCELLED/DONE/FAILED_INTEGRITY_HALT) can be deleted (current: {cur_state}).",
                )
            if row["inbox_archive_path"]:
                p = Path(str(row["inbox_archive_path"]))
                p.unlink(missing_ok=True)
                Path(f"{p}.sha256").unlink(missing_ok=True)

            conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
            conn.commit()

        event_bus.publish_nowait("job_deleted", {"job_id": job_id, "previous_state": cur_state})
        return {"deleted": True, "job_id": job_id, "previous_state": cur_state}

    @app.patch("/api/jobs/{job_id}/stack")
    def update_job_resolved_stack(
        job_id: str,
        req_body: UpdateJobStackRequest,
        caller: dict[str, Any] = Depends(require_roles("HUB_AGENT", "LAPTOP_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        """Memperbarui metadata stack & package_manager ketika mode awal adalah `auto`."""
        valid_pairs = {
            "auto": ("auto",),
            "nodejs": ("npm", "pnpm"),
            "python": ("pip", "uv"),
            "flutter": ("dart", "flutter"),
        }
        if req_body.package_manager not in valid_pairs.get(req_body.stack, ()):
            raise HTTPException(
                status_code=422,
                detail=f"Invalid package_manager '{req_body.package_manager}' for stack '{req_body.stack}'.",
            )

        with db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Job not found.")
            try:
                manifest_obj = json.loads(row["manifest_json"] or "{}")
            except json.JSONDecodeError:
                manifest_obj = {}
            manifest_obj.setdefault("stack", {})
            manifest_obj["stack"]["name"] = req_body.stack
            manifest_obj["stack"]["package_manager"] = req_body.package_manager

            conn.execute(
                """
                UPDATE jobs
                   SET stack = ?,
                       package_manager = ?,
                       manifest_json = ?
                 WHERE job_id = ?
                """,
                (req_body.stack, req_body.package_manager, json.dumps(manifest_obj), job_id),
            )
            log_msg = f"[STACK] Agent resolved framework to {req_body.stack}/{req_body.package_manager}"
            conn.execute(
                """
                INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message)
                VALUES (?, ?, ?, 'INFO', 'PLAN_EVENT', ?)
                """,
                (job_id, caller["device_id"], str(row["state"]), log_msg),
            )
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            conn.commit()

        serialized = _serialize_job_row(updated)
        event_bus.publish_nowait("job_updated", serialized)
        event_bus.publish_nowait(
            "transcript_line",
            {"job_id": job_id, "timestamp": utc_now_iso(), "state": serialized["state"], "message": log_msg},
        )
        return serialized

    # WebSocket pendamping SSE untuk live dashboard
    @app.websocket("/ws/jobs")
    async def websocket_jobs_stream(websocket: WebSocket) -> None:
        raw_tok = websocket.query_params.get("token", "")
        auth_hdr = websocket.headers.get("authorization", "")
        if auth_hdr.startswith("Bearer "):
            raw_tok = auth_hdr[len("Bearer ") :].strip()
        if not database.authenticate_token(raw_tok):
            await websocket.close(code=4401)
            return

        await websocket.accept()
        sub = event_bus.subscribe()
        try:
            await websocket.send_json({"event": "connected", "data": {"timestamp": utc_now_iso()}})
            async for evt in sub:
                await websocket.send_json(evt)
        except WebSocketDisconnect:
            pass
        finally:
            await sub.aclose()  # type: ignore[attr-defined]

    # --------------------------------------------------------------------------
    # 3. System Metrics, UX Policy/Switchboard, Wi-Fi (`nmcli`), & Power (5 Gates)
    # --------------------------------------------------------------------------
    def _assemble_system_snapshot(db: HubDatabase) -> dict[str, Any]:
        hub_telem = collect_hub_local_telemetry(cfg, runner=app.state.subprocess_runner)
        gates_info = evaluate_five_shutdown_gates(
            cfg,
            db=db,
            local_telemetry=hub_telem,
            runner=app.state.subprocess_runner,
        )
        with db.connect() as conn:
            db.refresh_stale_devices(conn)
            conn.commit()
            dev_rows = conn.execute("SELECT * FROM devices ORDER BY created_at ASC").fetchall()
            ux_rows = conn.execute(
                "SELECT * FROM ux_sessions ORDER BY updated_at DESC LIMIT 20"
            ).fetchall()

        nodes = [_serialize_device_row(r) for r in dev_rows]
        return {
            "hub": {
                "device_id": cfg.hub_device_id,
                "name": cfg.hub_device_name,
                "tailscale_ip": cfg.tailscale_ip,
                **hub_telem,
            },
            "nodes": nodes,
            "ux_policy": {
                "ux_auto_enabled": bool(db.get_flag("ux_auto_enabled", True)),
                "ux_primary_provider": str(db.get_flag("ux_primary_provider", "stitch")),
                "plan_auto_approve": bool(db.get_flag("plan_auto_approve", False)),
                "switchboard_accounts": db.get_flag("switchboard_accounts", []),
            },
            "ux_sessions": [dict(r) for r in ux_rows],
            "power": gates_info,
            "timestamp": utc_now_iso(),
        }

    @app.get("/api/system/metrics", response_model=None)
    async def get_system_metrics(
        request: Request,
        accept: str | None = Header(default=None),
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> JSONResponse | StreamingResponse:
        if accept and "text/event-stream" in accept.lower():
            async def _sse_metrics() -> AsyncIterator[str]:
                while not await request.is_disconnected():
                    snap = _assemble_system_snapshot(db)
                    yield format_sse_frame("metrics", snap)
                    await asyncio.sleep(5.0)

            return StreamingResponse(_sse_metrics(), media_type="text/event-stream")

        return JSONResponse(_assemble_system_snapshot(db))

    @app.post("/api/ux/settings")
    def update_ux_and_switchboard_settings(
        req_body: UXPolicyUpdateRequest,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        if req_body.ux_auto_enabled is not None:
            db.set_flag("ux_auto_enabled", req_body.ux_auto_enabled, "boolean", updated_by=caller["device_id"])
        if req_body.ux_primary_provider is not None:
            db.set_flag("ux_primary_provider", req_body.ux_primary_provider, "string", updated_by=caller["device_id"])
        if req_body.plan_auto_approve is not None:
            db.set_flag("plan_auto_approve", req_body.plan_auto_approve, "boolean", updated_by=caller["device_id"])
        if req_body.active_account_id is not None:
            accounts = list(db.get_flag("switchboard_accounts", []) or [])
            for acc in accounts:
                acc["active"] = str(acc.get("id")) == req_body.active_account_id
            db.set_flag("switchboard_accounts", accounts, "json", updated_by=caller["device_id"])

        return {
            "ux_auto_enabled": bool(db.get_flag("ux_auto_enabled", True)),
            "ux_primary_provider": str(db.get_flag("ux_primary_provider", "stitch")),
            "plan_auto_approve": bool(db.get_flag("plan_auto_approve", False)),
            "switchboard_accounts": db.get_flag("switchboard_accounts", []),
        }

    @app.get("/api/network/wifi")
    def get_network_wifi(
        target_device_id: str | None = Query(default=None),
        raw_token: str = Depends(extract_bearer_token),
        _caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            target_dev = _lookup_device(conn, target_device_id)
        try:
            return scan_or_proxy_wifi(
                cfg,
                target_device=target_dev,
                node_bearer_token=raw_token,
                runner=app.state.subprocess_runner,
                http_opener=app.state.http_opener,
            )
        except SystemOperationError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/network/wifi")
    def switch_network_wifi(
        req_body: WifiSwitchRequest,
        raw_token: str = Depends(extract_bearer_token),
        _caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            target_dev = _lookup_device(conn, req_body.target_device_id)
        try:
            return switch_or_proxy_wifi(
                cfg,
                ssid=req_body.ssid,
                password=req_body.password,
                priority_slot=req_body.priority_slot,
                target_device=target_dev,
                node_bearer_token=raw_token,
                runner=app.state.subprocess_runner,
                http_opener=app.state.http_opener,
            )
        except SystemOperationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/power/hold")
    def get_power_hold_and_gates(
        _caller: dict[str, Any] = Depends(require_authenticated_device),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        gates = evaluate_five_shutdown_gates(cfg, db=db, runner=app.state.subprocess_runner)
        with db.connect() as conn:
            row = conn.execute(
                "SELECT flag_value, expires_at, updated_at FROM system_flags WHERE flag_key = 'power_hold'"
            ).fetchone()
        return {
            "enabled": gates["power_hold"],
            "expires_at": row["expires_at"] if row else None,
            "updated_at": row["updated_at"] if row else None,
            "safety_gates": gates,
        }

    @app.post("/api/power/hold")
    def set_power_hold(
        req_body: PowerHoldRequest,
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        expires_iso: str | None = None
        cfg.runtime_dir.mkdir(parents=True, exist_ok=True)
        runtime_lock = cfg.runtime_dir / "power_hold.lock"

        if req_body.enabled:
            exp_dt = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=req_body.ttl_minutes)
            expires_iso = exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            runtime_lock.write_text(f"{caller['device_id']}:{expires_iso}:{req_body.reason}\n", encoding="utf-8")
        else:
            runtime_lock.unlink(missing_ok=True)

        db.set_flag(
            key="power_hold",
            value=req_body.enabled,
            value_type="boolean",
            expires_at=expires_iso,
            updated_by=caller["device_id"],
        )
        gates = evaluate_five_shutdown_gates(cfg, db=db, runner=app.state.subprocess_runner)
        event_bus.publish_nowait("power_hold_changed", {"enabled": req_body.enabled, "expires_at": expires_iso})
        return {
            "enabled": req_body.enabled,
            "reason": req_body.reason,
            "expires_at": expires_iso,
            "safety_gates": gates,
        }

    @app.post("/api/power/shutdown")
    def execute_safe_shutdown(
        req_body: PowerShutdownRequest,
        raw_token: str = Depends(extract_bearer_token),
        caller: dict[str, Any] = Depends(require_roles("MAIN_DEVICE", "HUB_AGENT")),
        db: HubDatabase = Depends(get_db),
    ) -> dict[str, Any]:
        gates = evaluate_five_shutdown_gates(cfg, db=db, runner=app.state.subprocess_runner)
        active_job_gate = next((g for g in gates["gates"] if g["id"] == "agent_queue_idle"), None)
        has_active_jobs = active_job_gate is not None and not active_job_gate["clean"]

        if not req_body.force and (gates["power_hold"] or has_active_jobs):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Shutdown ditolak: Hold Shutdown sedang aktif atau masih ada job Agent berjalan. "
                    "Matikan Hold Shutdown atau kirim force=true."
                ),
            )

        with db.connect() as conn:
            target_dev = _lookup_device(conn, req_body.target_device_id)

        target_label = target_dev["name"] if target_dev else cfg.hub_device_name
        send_safe_ntfy_notification(
            cfg,
            title="[AG-Hub] Safe Shutdown Triggered",
            message=f"Operator {caller['name']} memicu Safe Shutdown pada perangkat {target_label}.",
            priority=4,
            tags=["power", "zzz"],
            http_opener=app.state.http_opener,
        )

        try:
            return trigger_system_shutdown(
                cfg,
                target_device=target_dev,
                force=req_body.force,
                node_bearer_token=raw_token,
                runner=app.state.subprocess_runner,
                http_opener=app.state.http_opener,
            )
        except SystemOperationError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    # --------------------------------------------------------------------------
    # 4. Penyajian Build Statis Frontend (`dist/`) sebagai Website di `/`
    # --------------------------------------------------------------------------
    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    def serve_frontend_spa(full_path: str) -> FileResponse | HTMLResponse:
        if full_path.startswith(("api/", "ws/")):
            raise HTTPException(status_code=404, detail="API route not found.")

        dist_root = cfg.frontend_dist_dir.resolve()
        index_html = dist_root / "index.html"
        if not index_html.is_file():
            return HTMLResponse(
                content=(
                    "<!doctype html><html><head><title>Head Control Hub</title></head>"
                    "<body><h1>Head Control API Active (:8765)</h1>"
                    "<p>Build frontend assets (`head-control/frontend/dist/`) to serve Web UI.</p></body></html>"
                ),
                status_code=200,
            )

        if full_path:
            candidate = (dist_root / full_path).resolve()
            if candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(str(candidate))

        return FileResponse(str(index_html))

    return app


def run_cli() -> None:
    import uvicorn

    cfg = HubSettings.from_env()
    uvicorn.run(
        create_app(cfg),
        host=cfg.bind_host,
        port=cfg.bind_port,
        log_level="info",
    )
