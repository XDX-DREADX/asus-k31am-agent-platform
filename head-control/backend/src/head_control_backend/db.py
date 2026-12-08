"""
Manajer Database SQLite Mode WAL untuk Hub Control Plane (`shared/schema.sql`).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import HEARTBEAT_OFFLINE_SECONDS, HubSettings


def sha256_hex(raw_value: str) -> str:
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class HubDatabase:
    """Wrapper koneksi SQLite mode WAL dengan helper query terstruktur."""

    def __init__(self, settings: HubSettings) -> None:
        self.settings = settings
        self.db_path = settings.sqlite_db_path

    def initialize(self) -> str | None:
        """
        Membuat direktori induk, mengeksekusi `shared/schema.sql` (WAL mode),
        dan melakukan bootstrap record `HUB_AGENT` perdana bila tabel `devices` kosong.
        Mengembalikan bootstrap token awal jika baru saja di-generate otomatis.
        """
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        schema_sql = self.settings.schema_sql_path.read_text(encoding="utf-8")

        with self.connect() as conn:
            conn.executescript(schema_sql)

            # Migrasi idempotent kolom tambahan pada database hub.db yang sudah ada
            existing_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(devices)").fetchall()
            }
            if "os_type" not in existing_cols:
                conn.execute(
                    "ALTER TABLE devices ADD COLUMN os_type TEXT NOT NULL DEFAULT 'linux'"
                )
            if "remote_desktop_url" not in existing_cols:
                conn.execute(
                    "ALTER TABLE devices ADD COLUMN remote_desktop_url TEXT"
                )
            if "remote_protocol" not in existing_cols:
                conn.execute(
                    "ALTER TABLE devices ADD COLUMN remote_protocol TEXT NOT NULL DEFAULT 'novnc'"
                )
            if "remote_port" not in existing_cols:
                conn.execute(
                    "ALTER TABLE devices ADD COLUMN remote_port INTEGER NOT NULL DEFAULT 6080"
                )

            # Migrasi idempotent tabel jobs apabila CHECK constraint lama belum memuat CANCELLED / auto / job_type
            jobs_ddl_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='jobs'"
            ).fetchone()
            jobs_ddl = str(jobs_ddl_row["sql"] or "") if jobs_ddl_row else ""
            if jobs_ddl and (
                "'CANCELLED'" not in jobs_ddl
                or "'auto'" not in jobs_ddl
                or "job_type" not in jobs_ddl
            ):
                job_cols = {
                    str(r["name"]) for r in conn.execute("PRAGMA table_info(jobs)").fetchall()
                }
                jt_expr = "job_type" if "job_type" in job_cols else "'new_project'"
                sc_expr = (
                    "source_conversation_id" if "source_conversation_id" in job_cols else "NULL"
                )
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.executescript(
                    f"""
                    DROP TRIGGER IF EXISTS trg_jobs_updated_at;
                    CREATE TABLE jobs_migrated (
                        job_id                  TEXT PRIMARY KEY,
                        project_name            TEXT NOT NULL,
                        job_type                TEXT NOT NULL DEFAULT 'new_project' CHECK (
                                                    job_type IN ('new_project', 'handoff')
                                                ),
                        source_conversation_id  TEXT,
                        submitted_by_device_id  TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
                        target_device_id        TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
                        stack                   TEXT NOT NULL CHECK (
                                                    stack IN ('auto', 'nodejs', 'python', 'flutter')
                                                ),
                        package_manager         TEXT NOT NULL CHECK (
                                                    package_manager IN ('auto', 'npm', 'pnpm', 'pip', 'uv', 'dart', 'flutter')
                                                ),
                        state                   TEXT NOT NULL DEFAULT 'QUEUED' CHECK (
                                                    state IN (
                                                        'QUEUED', 'UNPACKING', 'UX_DESIGNING',
                                                        'WAITING_PLAN_APPROVAL', 'CODING', 'TESTING',
                                                        'PACKING', 'READY_FOR_PULL', 'DONE',
                                                        'FAILED_INTEGRITY_HALT', 'SESSION_EXPIRED', 'CANCELLED'
                                                    )
                                                ),
                        requires_ux_design      INTEGER NOT NULL DEFAULT 0 CHECK (requires_ux_design IN (0, 1)),
                        manifest_json           TEXT NOT NULL,
                        inbox_archive_path      TEXT,
                        inbox_sha256            TEXT,
                        active_workspace_path   TEXT,
                        outbox_archive_path     TEXT,
                        outbox_sha256           TEXT,
                        plan_summary            TEXT,
                        plan_approved_by        TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
                        plan_approved_at        TEXT,
                        error_code              TEXT,
                        error_message           TEXT,
                        retry_count             INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
                        created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                        started_at              TEXT,
                        completed_at            TEXT,
                        updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                        CHECK (
                            (stack = 'auto'    AND package_manager = 'auto')
                            OR (stack = 'nodejs'  AND package_manager IN ('npm', 'pnpm'))
                            OR (stack = 'python'  AND package_manager IN ('pip', 'uv'))
                            OR (stack = 'flutter' AND package_manager IN ('dart', 'flutter'))
                        )
                    );
                    INSERT INTO jobs_migrated (
                        job_id, project_name, job_type, source_conversation_id,
                        submitted_by_device_id, target_device_id, stack, package_manager,
                        state, requires_ux_design, manifest_json, inbox_archive_path,
                        inbox_sha256, active_workspace_path, outbox_archive_path, outbox_sha256,
                        plan_summary, plan_approved_by, plan_approved_at, error_code, error_message,
                        retry_count, created_at, started_at, completed_at, updated_at
                    )
                    SELECT
                        job_id, project_name, {jt_expr}, {sc_expr},
                        submitted_by_device_id, target_device_id, stack, package_manager,
                        state, requires_ux_design, manifest_json, inbox_archive_path,
                        inbox_sha256, active_workspace_path, outbox_archive_path, outbox_sha256,
                        plan_summary, plan_approved_by, plan_approved_at, error_code, error_message,
                        retry_count, created_at, started_at, completed_at, updated_at
                    FROM jobs;
                    DROP TABLE jobs;
                    ALTER TABLE jobs_migrated RENAME TO jobs;
                    """
                )
                conn.executescript(schema_sql)
                conn.execute("PRAGMA foreign_keys = ON;")

            # Seed system_flags tambahan untuk UI Head Control
            extra_flags = [
                ("ux_auto_enabled", "true", "boolean", "Default Enable Full-Auto UX Designing"),
                ("ux_primary_provider", "stitch", "string", "Primary UX Engine (stitch | ux_pilot)"),
                ("plan_auto_approve", "false", "boolean", "Default Auto-Approve Implementation Plan"),
                (
                    "switchboard_accounts",
                    json.dumps(
                        [
                            {"id": "Account 1", "email": "dev-primary@k31am", "quota_pct": 84, "active": True},
                            {"id": "Account 2", "email": "dev-backup@k31am", "quota_pct": 62, "active": False},
                            {"id": "Account 3", "email": "dev-overflow@k31am", "quota_pct": 18, "active": False},
                        ]
                    ),
                    "json",
                    "Multi-Account Switchboard quota pool",
                ),
            ]
            conn.executemany(
                """
                INSERT OR IGNORE INTO system_flags (flag_key, flag_value, value_type, description)
                VALUES (?, ?, ?, ?)
                """,
                extra_flags,
            )

            row = conn.execute("SELECT COUNT(*) AS cnt FROM devices").fetchone()
            generated_token: str | None = None
            if row and int(row["cnt"]) == 0:
                raw_token = (
                    self.settings.bootstrap_token.strip()
                    if self.settings.bootstrap_token
                    and not self.settings.bootstrap_token.startswith("CHANGE_ME_")
                    else f"ag_hub_{secrets.token_urlsafe(32)}"
                )
                generated_token = raw_token
                conn.execute(
                    """
                    INSERT INTO devices (
                        device_id, name, role, tailscale_ip, is_laptop, battery_pct,
                        status, last_heartbeat, auth_token_hash, capabilities_json
                    )
                    VALUES (?, ?, 'HUB_AGENT', ?, 0, NULL, 'ONLINE', ?, ?, ?)
                    """,
                    (
                        self.settings.hub_device_id,
                        self.settings.hub_device_name,
                        self.settings.tailscale_ip,
                        utc_now_iso(),
                        sha256_hex(raw_token),
                        json.dumps({"worker_state": "IDLE", "cpu_model": "Intel Celeron J1800"}),
                    ),
                )

                # Simpan token bootstrap lokal dengan permission 0600 bila baru dibuat otomatis
                token_file = self.settings.runtime_dir / "hub_admin_bearer.token"
                self.settings.runtime_dir.mkdir(parents=True, exist_ok=True)
                if not token_file.exists():
                    token_file.write_text(raw_token + "\n", encoding="utf-8")
                    try:
                        os.chmod(token_file, 0o600)
                    except OSError:
                        pass

            conn.commit()
            return generated_token

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        try:
            yield conn
        finally:
            conn.close()

    def authenticate_token(self, raw_bearer_token: str) -> dict[str, Any] | None:
        if not raw_bearer_token:
            return None

        # Izinkan bootstrap_token eksplisit dari env sebagai identitas HUB_AGENT
        configured_bs = self.settings.bootstrap_token.strip()
        if (
            configured_bs
            and not configured_bs.startswith("CHANGE_ME_")
            and secrets.compare_digest(raw_bearer_token, configured_bs)
        ):
            return {
                "device_id": self.settings.hub_device_id,
                "name": self.settings.hub_device_name,
                "role": "HUB_AGENT",
            }

        token_hash = sha256_hex(raw_bearer_token)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT device_id, name, role, os_type, status, tailscale_ip, is_laptop FROM devices WHERE auth_token_hash = ?",
                (token_hash,),
            ).fetchone()
            return dict(row) if row else None

    def refresh_stale_devices(self, conn: sqlite3.Connection) -> None:
        """Menandai perangkat tanpa heartbeat > 90 detik menjadi OFFLINE secara otomatis."""
        cutoff = (
            dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=HEARTBEAT_OFFLINE_SECONDS)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            """
            UPDATE devices
               SET status = 'OFFLINE'
             WHERE role IN ('HUB_AGENT', 'LAPTOP_AGENT')
               AND status IN ('ONLINE', 'BUSY')
               AND last_heartbeat IS NOT NULL
               AND last_heartbeat < ?
            """,
            (cutoff,),
        )

    def get_flag(self, key: str, default: Any = None) -> Any:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT flag_value, value_type, expires_at FROM system_flags WHERE flag_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return default
            exp = row["expires_at"]
            if exp and str(exp) < utc_now_iso():
                return False if row["value_type"] == "boolean" else default

            raw_val = str(row["flag_value"])
            vtype = str(row["value_type"])
            if vtype == "boolean":
                return raw_val.lower() in ("1", "true", "yes", "on")
            if vtype == "integer":
                return int(raw_val)
            if vtype == "json":
                return json.loads(raw_val)
            return raw_val

    def set_flag(
        self,
        key: str,
        value: Any,
        value_type: str = "string",
        expires_at: str | None = None,
        updated_by: str | None = None,
        description: str | None = None,
    ) -> None:
        if value_type == "boolean":
            serialized = "true" if bool(value) else "false"
        elif value_type == "json":
            serialized = json.dumps(value)
        else:
            serialized = str(value)

        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO system_flags (flag_key, flag_value, value_type, description, expires_at, updated_by_device_id)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(flag_key) DO UPDATE SET
                    flag_value = excluded.flag_value,
                    value_type = excluded.value_type,
                    expires_at = excluded.expires_at,
                    updated_by_device_id = excluded.updated_by_device_id,
                    description = COALESCE(excluded.description, system_flags.description)
                """,
                (key, serialized, value_type, description, expires_at, updated_by),
            )
            conn.commit()
