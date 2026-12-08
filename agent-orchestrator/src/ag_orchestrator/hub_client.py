"""
Klien HTTP REST ke Hub Control Plane (`:8765`, Bearer Token), sinkronisasi
SQLite lokal (bila berjalan pada HUB_AGENT), serta pengiriman notifikasi aman `ntfy.sh`.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .config import ALLOWED_JOB_TRANSITIONS, NTFY_TOPIC_REGEX, NodeConfig

FORBIDDEN_NTFY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"/srv/", re.IGNORECASE),
    re.compile(r"[A-Za-z]:\\"),
    re.compile(r"```"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]+", re.IGNORECASE),
    re.compile(r"\b(?:10|192\.168|100\.64)\.\d{1,3}\.\d{1,3}\b"),
)


class HubClientError(Exception):
    """Kesalahan komunikasi atau validasi kontrak dengan Hub Control Plane."""


class HubClient:
    """Mengelola pairing, heartbeat, transisi state job, dan notifikasi ntfy.sh."""

    def __init__(
        self,
        config: NodeConfig,
        http_opener: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        self._opener = http_opener or urllib.request.urlopen

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        require_auth: bool = True,
        timeout: int = 15,
    ) -> dict[str, Any]:
        url = f"{self.config.hub_base_url}{path}"
        headers: dict[str, str] = {"Accept": "application/json"}
        body_bytes: bytes | None = None

        if payload is not None:
            body_bytes = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        if require_auth and self.config.bearer_token:
            headers["Authorization"] = f"Bearer {self.config.bearer_token}"

        req = urllib.request.Request(url=url, data=body_bytes, method=method, headers=headers)
        try:
            with self._opener(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            raise HubClientError(f"HTTP {method} {url} gagal: {exc}") from exc

    def pair_with_hub(self, pairing_token: str, battery_pct: int | None = None) -> dict[str, Any]:
        """Menukarkan `pairing_token` (TTL 15m) ke `POST /api/devices/pair`."""
        payload = {
            "pairing_token": pairing_token.strip(),
            "name": self.config.device_name,
            "os_type": self.config.os_type,
            "tailscale_ip": self.config.tailscale_ip,
            "is_laptop": self.config.is_laptop,
            "battery_pct": battery_pct if self.config.is_laptop else None,
            "remote_protocol": self.config.remote_protocol,
            "remote_port": self.config.remote_port,
            "remote_desktop_url": self.config.remote_desktop_url or (
                f"ws://{self.config.tailscale_ip}:{self.config.remote_port}/websockify"
                if self.config.tailscale_ip
                else None
            ),
            "rustdesk_id": self.config.rustdesk_id or None,
        }
        resp = self._request_json(
            method="POST",
            path="/api/devices/pair",
            payload=payload,
            require_auth=False,
        )
        device_id = str(resp.get("device_id", "")).strip()
        access_token = str(resp.get("access_token", "")).strip()
        role = str(resp.get("role", self.config.device_role)).strip()
        if not device_id or not access_token:
            raise HubClientError("Respons /api/devices/pair tidak memuat device_id / access_token.")

        self.config.save_paired_credentials(device_id=device_id, access_token=access_token, role=role)
        return resp

    def send_heartbeat(self, heartbeat_payload: dict[str, Any]) -> dict[str, Any]:
        """Mengirim payload heartbeat 30 detik ke `POST /api/devices/heartbeat`."""
        return self._request_json(
            method="POST",
            path="/api/devices/heartbeat",
            payload=heartbeat_payload,
            require_auth=True,
            timeout=10,
        )

    def transition_job_state(
        self,
        job_id: str,
        new_state: str,
        current_state: str | None = None,
        plan_summary: str | None = None,
        outbox_archive_path: str | None = None,
        outbox_sha256: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """
        Memvalidasi transisi terhadap `ALLOWED_JOB_TRANSITIONS` dari `shared/contract.yaml`,
        lalu meng-update SQLite lokal (jika tersedia di Hub) dan memanggil
        `POST /api/jobs/{job_id}/transition`.
        """
        if current_state is not None:
            allowed = ALLOWED_JOB_TRANSITIONS.get(current_state, frozenset())
            if new_state not in allowed:
                raise HubClientError(
                    f"Transisi state job tidak sah menurut kontrak: {current_state} -> {new_state}"
                )

        # Update SQLite lokal secara langsung bila berjalan di HUB_AGENT dan DB sudah ada
        self._update_local_sqlite_job(
            job_id=job_id,
            new_state=new_state,
            plan_summary=plan_summary,
            outbox_archive_path=outbox_archive_path,
            outbox_sha256=outbox_sha256,
            error_code=error_code,
            error_message=error_message,
        )

        payload: dict[str, Any] = {
            "state": new_state,
            "device_id": self.config.device_id,
        }
        if plan_summary is not None:
            payload["plan_summary"] = plan_summary
        if outbox_archive_path is not None:
            payload["outbox_archive_path"] = outbox_archive_path
        if outbox_sha256 is not None:
            payload["outbox_sha256"] = outbox_sha256
        if error_code is not None:
            payload["error_code"] = error_code
        if error_message is not None:
            payload["error_message"] = error_message

        if self.config.hub_base_url:
            try:
                self._request_json(
                    method="POST",
                    path=f"/api/jobs/{job_id}/transition",
                    payload=payload,
                    require_auth=True,
                )
            except HubClientError:
                # Jangan menggagalkan job lokal bila Hub sedang restart singkat; state lokal tercatat
                pass

    def fetch_job_detail(self, job_id: str) -> dict[str, Any]:
        return self._request_json(method="GET", path=f"/api/jobs/{job_id}", require_auth=True)

    def update_job_stack(self, job_id: str, stack_name: str, package_manager: str) -> None:
        """Memperbarui stack & package_manager job (mis. setelah resolved dari mode `auto`)."""
        db_path = self.config.sqlite_db_path
        if db_path.is_file():
            try:
                conn = sqlite3.connect(str(db_path), timeout=5.0)
                try:
                    conn.execute(
                        "UPDATE jobs SET stack = ?, package_manager = ? WHERE job_id = ?",
                        (stack_name, package_manager, job_id),
                    )
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.Error:
                pass

        if self.config.hub_base_url:
            try:
                self._request_json(
                    method="PATCH",
                    path=f"/api/jobs/{job_id}/stack",
                    payload={"stack": stack_name, "package_manager": package_manager},
                    require_auth=True,
                )
            except HubClientError:
                pass

    def _update_local_sqlite_job(
        self,
        job_id: str,
        new_state: str,
        plan_summary: str | None = None,
        outbox_archive_path: str | None = None,
        outbox_sha256: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        db_path = self.config.sqlite_db_path
        if not db_path.is_file():
            return
        try:
            conn = sqlite3.connect(str(db_path), timeout=5.0)
            try:
                conn.execute(
                    """
                    UPDATE jobs
                       SET state = ?,
                           plan_summary = COALESCE(?, plan_summary),
                           outbox_archive_path = COALESCE(?, outbox_archive_path),
                           outbox_sha256 = COALESCE(?, outbox_sha256),
                           error_code = COALESCE(?, error_code),
                           error_message = COALESCE(?, error_message)
                     WHERE job_id = ?
                    """,
                    (
                        new_state,
                        plan_summary,
                        outbox_archive_path,
                        outbox_sha256,
                        error_code,
                        error_message,
                        job_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO job_logs (job_id, device_id, state_at_log, level, event_type, message)
                    SELECT job_id, ?, ?, 'AUDIT', 'STATE_CHANGE', ?
                      FROM jobs
                     WHERE job_id = ?
                    """,
                    (
                        self.config.device_id,
                        new_state,
                        f"Transitioned to {new_state}",
                        job_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    def record_ux_session_sqlite(
        self,
        provider: str,
        status: str,
        details: dict[str, Any],
        job_id: str | None = None,
    ) -> None:
        """
        Menyimpan status kesehatan sesi Chromium UX ke tabel `ux_sessions` pada SQLite Hub
        sesuai CHECK constraint `shared/schema.sql`.
        """
        db_path = self.config.sqlite_db_path
        if not db_path.is_file():
            return

        db_provider = provider if provider in ("stitch", "antigravity_ux", "chromium_ux") else "chromium_ux"
        db_status = status if status in ("IDLE", "ACTIVE", "EXPIRED", "LOCKED", "ERROR") else "ERROR"
        session_id = f"{self.config.device_id}:{db_provider}"
        now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        try:
            conn = sqlite3.connect(str(db_path), timeout=5.0)
            try:
                dev_exists = conn.execute(
                    "SELECT 1 FROM devices WHERE device_id = ?",
                    (self.config.device_id,),
                ).fetchone()
                if not dev_exists:
                    return
                conn.execute(
                    """
                    INSERT INTO ux_sessions (
                        session_id, device_id, job_id, profile_path, provider, status, last_verified_at, details_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        job_id = excluded.job_id,
                        status = excluded.status,
                        last_verified_at = excluded.last_verified_at,
                        details_json = excluded.details_json
                    """,
                    (
                        session_id,
                        self.config.device_id,
                        job_id,
                        str(self.config.chromium_ux_profile),
                        db_provider,
                        db_status,
                        now_utc,
                        json.dumps(details),
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    def send_ntfy_alert(
        self,
        title: str,
        message: str,
        priority: int = 3,
        tags: list[str] | None = None,
    ) -> bool:
        """
        Mengirim push notification ke `ntfy.sh` yang mematuhi guardrail `shared/contract.yaml`:
        - Topik wajib acak >= 24..64 karakter (`^[A-Za-z0-9_-]{24,64}$`).
        - Dilarang memuat secret, token, IP internal, path sistem, atau potongan kode.
        """
        if not self.config.ntfy_enabled:
            return False
        topic = self.config.ntfy_topic.strip()
        if not topic or topic.startswith("CHANGE_ME_") or not NTFY_TOPIC_REGEX.fullmatch(topic):
            return False

        trimmed_msg = message.strip()[:280]
        for pat in FORBIDDEN_NTFY_PATTERNS:
            if pat.search(trimmed_msg) or pat.search(title):
                return False

        payload = {
            "topic": topic,
            "title": title[:80],
            "message": trimmed_msg,
            "priority": max(1, min(5, int(priority))),
            "tags": tags or ["robot"],
        }
        req = urllib.request.Request(
            url=f"{self.config.ntfy_server}/",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with self._opener(req, timeout=10) as resp:
                code = int(getattr(resp, "status", 200))
                return 200 <= code < 300
        except (OSError, urllib.error.URLError):
            return False
