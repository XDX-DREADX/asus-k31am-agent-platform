"""
Manajemen SQLite WAL untuk PrakosoDrive di `/var/lib/ag-prakosodrive/drive.db`
(terisolasi penuh dari `/srv/ag/ssd-state/hub.db` milik Head Control Hub).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


try:
    from argon2 import PasswordHasher as _Argon2PasswordHasher
    from argon2.exceptions import VerifyMismatchError as _Argon2VerifyMismatchError

    _ARGON2_HASHER: Any = _Argon2PasswordHasher()
except ImportError:  # pragma: no cover
    _ARGON2_HASHER = None
    _Argon2VerifyMismatchError = ValueError  # type: ignore[misc,assignment]


def hash_password(password: str, salt: str | None = None) -> str:
    if _ARGON2_HASHER is not None and salt is None:
        return str(_ARGON2_HASHER.hash(password))
    use_salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=use_salt.encode("utf-8"),
        n=16384,
        r=8,
        p=1,
    )
    return f"scrypt${use_salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if stored_hash.startswith("$argon2"):
        if _ARGON2_HASHER is None:
            return False
        try:
            return bool(_ARGON2_HASHER.verify(stored_hash, password))
        except Exception:
            return False
    if stored_hash.startswith("scrypt$"):
        parts = stored_hash.split("$", 2)
        if len(parts) != 3:
            return False
        _, salt, expected_hex = parts
        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt.encode("utf-8"),
            n=16384,
            r=8,
            p=1,
        ).hex()
        return hmac.compare_digest(candidate, expected_hex)
    if "$" not in stored_hash:
        return False
    salt, expected_hex = stored_hash.split("$", 1)
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
    ).hex()
    return hmac.compare_digest(candidate, expected_hex)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS family_users (
    user_id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    initials TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('owner', 'editor', 'viewer')),
    device_hint TEXT NOT NULL DEFAULT 'Web Browser',
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES family_users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS storage_nodes (
    node_id TEXT PRIMARY KEY,
    node_name TEXT NOT NULL,
    os_type TEXT NOT NULL CHECK (os_type IN ('linux', 'windows', 'android')),
    platform_label TEXT NOT NULL,
    role_badge TEXT NOT NULL,
    storage_tier TEXT NOT NULL CHECK (storage_tier IN ('primary_hot', 'secondary_warm', 'cold_archive', 'client_only')),
    node_kind TEXT NOT NULL CHECK (node_kind IN ('storage_node', 'family_client')),
    can_accept_migration INTEGER NOT NULL DEFAULT 1,
    is_laptop INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('ONLINE', 'OFFLINE', 'SYNCING')),
    drive_base_url TEXT NOT NULL DEFAULT '',
    storage_root TEXT NOT NULL DEFAULT '/srv/ag/personal',
    ip_address TEXT NOT NULL DEFAULT '',
    total_bytes INTEGER NOT NULL DEFAULT 0,
    used_bytes INTEGER NOT NULL DEFAULT 0,
    free_bytes INTEGER NOT NULL DEFAULT 0,
    battery_pct INTEGER,
    subtitle TEXT NOT NULL DEFAULT '',
    footer_status TEXT NOT NULL DEFAULT '',
    last_seen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS drive_items (
    item_id TEXT PRIMARY KEY,
    parent_id TEXT,
    name TEXT NOT NULL,
    item_type TEXT NOT NULL CHECK (item_type IN ('folder', 'photo', 'video', 'doc', 'archive', 'other')),
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    rel_path TEXT NOT NULL,
    orig_rel_path TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    owner_user_id TEXT NOT NULL,
    owner_name TEXT NOT NULL,
    node_id TEXT NOT NULL DEFAULT 'hub-k31am-primary',
    is_shared INTEGER NOT NULL DEFAULT 0,
    is_starred INTEGER NOT NULL DEFAULT 0,
    is_trashed INTEGER NOT NULL DEFAULT 0,
    trashed_at TEXT,
    album_name TEXT NOT NULL DEFAULT '',
    media_badge TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shared_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    permission TEXT NOT NULL CHECK (permission IN ('owner', 'editor', 'viewer')),
    UNIQUE(folder_id, user_id),
    FOREIGN KEY (folder_id) REFERENCES drive_items(item_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES family_users(user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS backup_rules (
    rule_key TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    native_only INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS migrations (
    migration_id TEXT PRIMARY KEY,
    source_node_id TEXT NOT NULL,
    target_node_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('copy', 'move')),
    state TEXT NOT NULL CHECK (state IN ('QUEUED', 'TRANSFERRING', 'VERIFYING_SHA256', 'COMPLETED', 'FAILED', 'CANCELLED')),
    total_files INTEGER NOT NULL DEFAULT 0,
    files_completed INTEGER NOT NULL DEFAULT 0,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    bytes_transferred INTEGER NOT NULL DEFAULT 0,
    sha256_verified INTEGER NOT NULL DEFAULT 0,
    verify_sha256 INTEGER NOT NULL DEFAULT 1,
    delete_source_after_verify INTEGER NOT NULL DEFAULT 0,
    item_ids_json TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS chunked_uploads (
    upload_id TEXT PRIMARY KEY,
    parent_id TEXT,
    relative_path TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL,
    target_node_id TEXT NOT NULL,
    is_shared INTEGER NOT NULL DEFAULT 0,
    total_size INTEGER NOT NULL,
    expected_sha256 TEXT NOT NULL DEFAULT '',
    temp_agpart_path TEXT NOT NULL,
    bytes_received INTEGER NOT NULL DEFAULT 0,
    owner_user_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pairing_codes (
    code TEXT PRIMARY KEY,
    assigned_role TEXT NOT NULL,
    created_by TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
"""


class DriveDatabase:
    """Wrapper koneksi SQLite WAL untuk PrakosoDrive."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self, bootstrap_password: str, hub_device_id: str, hub_device_name: str, tailscale_ip: str) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

            # Idempotent schema migrations for existing drive.db
            item_cols = {r[1] for r in conn.execute("PRAGMA table_info(drive_items)").fetchall()}
            if "orig_rel_path" not in item_cols:
                conn.execute("ALTER TABLE drive_items ADD COLUMN orig_rel_path TEXT NOT NULL DEFAULT ''")
            upl_cols = {r[1] for r in conn.execute("PRAGMA table_info(chunked_uploads)").fetchall()}
            if "relative_path" not in upl_cols:
                conn.execute("ALTER TABLE chunked_uploads ADD COLUMN relative_path TEXT NOT NULL DEFAULT ''")
            if "is_shared" not in upl_cols:
                conn.execute("ALTER TABLE chunked_uploads ADD COLUMN is_shared INTEGER NOT NULL DEFAULT 0")

            existing_users = conn.execute("SELECT COUNT(*) FROM family_users").fetchone()[0]
            if existing_users == 0:
                pw_hash = hash_password(bootstrap_password)
                users = [
                    ("u-budi", "budi.prakoso", "Budi Prakoso", "BP", "owner", "ASUS K31AM-J \u00b7 Debian 12 Hub", pw_hash, now),
                    ("u-alya", "alya.prakoso", "Alya K.", "AK", "owner", "Windows Desktop \u00b7 .exe v2.4", pw_hash, now),
                    ("u-siti", "siti.prakoso", "Sari Prakoso", "SP", "editor", "Redmi-Note-Ibu \u00b7 Android .apk", pw_hash, now),
                    ("u-rafi", "rafi.prakoso", "Rafi Prakoso", "RP", "viewer", "Web Browser \u00b7 Home Wi-Fi", pw_hash, now),
                ]
                conn.executemany(
                    """
                    INSERT INTO family_users (user_id, username, display_name, initials, role, device_hint, password_hash, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    users,
                )

            existing_nodes = conn.execute("SELECT COUNT(*) FROM storage_nodes").fetchone()[0]
            if existing_nodes == 0:
                gb = 1024 ** 3
                nodes = [
                    (
                        hub_device_id,
                        hub_device_name,
                        "linux",
                        "Debian 12 \u00b7 Primary Hub",
                        "Primary Hub",
                        "primary_hot",
                        "storage_node",
                        1,
                        0,
                        "ONLINE",
                        f"http://{tailscale_ip}:8484",
                        "/srv/ag/personal",
                        tailscale_ip,
                        150 * gb,
                        int(42.5 * gb),
                        int(107.5 * gb),
                        None,
                        "Always-on Debian 12 family hub \u00b7 SHA-256 active",
                        "SHA-256 OK",
                        now,
                    ),
                    (
                        "laptop-i5-cold",
                        "Laptop-i5",
                        "linux",
                        "Debian 12 / Win11 \u00b7 Vault Node",
                        "Cold Storage",
                        "cold_archive",
                        "storage_node",
                        1,
                        1,
                        "OFFLINE",
                        "",
                        "/srv/ag/personal",
                        "100.64.0.12",
                        500 * gb,
                        180 * gb,
                        320 * gb,
                        88,
                        "Receives mirrored archive snapshots when plugged in",
                        "Standby Cold Archive",
                        now,
                    ),
                    (
                        "client-redmi-ibu",
                        "Redmi-Note-Ibu",
                        "android",
                        "Android \u00b7 .apk v2.4",
                        "Family Client",
                        "client_only",
                        "family_client",
                        0,
                        0,
                        "ONLINE",
                        "",
                        "",
                        "100.64.0.28",
                        64 * gb,
                        18 * gb,
                        46 * gb,
                        92,
                        "Auto-backs up DCIM photos to ASUS K31AM-J on Wi-Fi (Client Only)",
                        "Synced 4m ago",
                        now,
                    ),
                ]
                conn.executemany(
                    """
                    INSERT INTO storage_nodes (
                        node_id, node_name, os_type, platform_label, role_badge, storage_tier,
                        node_kind, can_accept_migration, is_laptop, status, drive_base_url,
                        storage_root, ip_address, total_bytes, used_bytes, free_bytes, battery_pct,
                        subtitle, footer_status, last_seen
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    nodes,
                )

            existing_rules = conn.execute("SELECT COUNT(*) FROM backup_rules").fetchone()[0]
            if existing_rules == 0:
                rules = [
                    (
                        "mandatory_sha256",
                        "Mandatory SHA-256 Integrity Check",
                        "Verify checksums on every chunk and .agpart staging file before marking a transfer or migration complete.",
                        1,
                        0,
                        now,
                    ),
                    (
                        "auto_mirror_cold",
                        "Auto-Mirror Primary to Cold Storage",
                        "Mirror Shared Family and Dokumen_Pajak to Laptop-i5 whenever it joins home Wi-Fi.",
                        1,
                        0,
                        now,
                    ),
                    (
                        "auto_clean_local_source",
                        "Delete original file/folder after verified upload (.exe & .apk only)",
                        "OFF by default. Removes local source files only on Tauri native apps after SHA-256 verification passes on Primary Hub.",
                        0,
                        1,
                        now,
                    ),
                    (
                        "lan_only_transfer",
                        "LAN & Tailscale High-Speed Transfer",
                        "Route device-to-device migrations over local LAN or encrypted Tailscale mesh without internet egress.",
                        1,
                        0,
                        now,
                    ),
                ]
                conn.executemany(
                    """
                    INSERT INTO backup_rules (rule_key, title, description, enabled, native_only, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rules,
                )

    def create_session(self, user_id: str, ttl_hours: int = 168) -> str:
        raw_token = f"pd_tok_{secrets.token_urlsafe(32)}"
        expires = (datetime.now(timezone.utc) + timedelta(hours=ttl_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
                (hash_token(raw_token), user_id, expires, now),
            )
        return raw_token

    def get_user_by_token(self, raw_token: str) -> dict[str, Any] | None:
        if not raw_token:
            return None
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT u.user_id, u.username, u.display_name, u.initials, u.role, u.device_hint
                  FROM sessions s
                  JOIN family_users u ON u.user_id = s.user_id
                 WHERE s.token_hash = ? AND s.expires_at > ?
                """,
                (hash_token(raw_token), now),
            ).fetchone()
            return dict(row) if row else None
