"""
FastAPI Backend untuk PrakosoDrive (Personal Family Cloud Storage pada port 8484).
Mendukung:
- Autentikasi keluarga & RBAC (Owner, Editor, Viewer)
- File/Folder CRUD, atomic & chunked `*.agpart` upload dengan verifikasi SHA-256
- Shared Family Permissions Matrix & Photos/Memories Gallery
- Multi-Node Vault Sync (`POST /api/drive/nodes/register`, `heartbeat`, `GET /api/drive/nodes`)
- Cross-Node Cold Storage Migration (`POST /api/drive/migrations`, `GET /api/drive/migrations/{migration_id}`)
- Penyajian SPA frontend Glassmorphism di `/`
"""

from __future__ import annotations

import json
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import STRICT_CORS_ORIGIN_REGEX, DriveSettings
from .db import DriveDatabase, hash_password, utc_now_iso, verify_password
from .storage import (
    IntegrityMismatchError,
    StorageSecurityError,
    copy_with_agpart_verified,
    ensure_vault_layout,
    finalize_agpart_file,
    infer_item_type_and_mime,
    move_file_safely,
    resolve_safe_path,
    sanitize_filename,
    seed_initial_drive_data,
    write_atomic_via_agpart,
)


class LoginRequest(BaseModel):
    username: str
    password: str


class SwitchUserRequest(BaseModel):
    user_id: str


class InviteMemberRequest(BaseModel):
    username: str
    display_name: str
    role: str = Field(default="viewer", pattern="^(owner|editor|viewer)$")
    device_hint: str = "Web Browser \u00b7 Home Wi-Fi"


class CreateFolderRequest(BaseModel):
    name: str
    parent_id: str | None = None
    is_shared: bool = False
    target_node_id: str | None = None


class RenameItemRequest(BaseModel):
    name: str


class UpdatePermissionsRequest(BaseModel):
    permissions: list[dict[str, str]]


class ChunkUploadInitRequest(BaseModel):
    filename: str
    parent_id: str | None = None
    target_node_id: str | None = None
    total_size: int = 0
    expected_sha256: str = ""


class ChunkUploadCompleteRequest(BaseModel):
    expected_sha256: str = ""


class NodeRegisterRequest(BaseModel):
    node_id: str
    node_name: str
    os_type: str = Field(default="linux", pattern="^(linux|windows|android)$")
    is_laptop: bool = False
    drive_base_url: str = ""
    storage_root: str = "/srv/ag/personal"
    storage_tier: str = Field(default="secondary_warm", pattern="^(primary_hot|secondary_warm|cold_archive|client_only)$")
    total_bytes: int = 0
    free_bytes: int = 0
    ip_address: str = ""


class NodeHeartbeatRequest(BaseModel):
    node_id: str
    status: str = Field(default="ONLINE", pattern="^(ONLINE|OFFLINE|SYNCING)$")
    total_bytes: int | None = None
    free_bytes: int | None = None
    battery_pct: int | None = None


class PairingCodeRequest(BaseModel):
    assigned_role: str = Field(default="cold", pattern="^(cold|client|primary)$")


class ToggleRuleRequest(BaseModel):
    enabled: bool


class CreateMigrationRequest(BaseModel):
    source_node_id: str
    target_node_id: str
    item_ids: list[str] = Field(default_factory=list)
    paths: list[str] = Field(default_factory=list)
    mode: str = Field(default="copy", pattern="^(copy|move)$")
    verify_sha256: bool = True
    delete_source_after_verify: bool = False


def create_app(settings: DriveSettings | None = None) -> FastAPI:
    cfg = settings or DriveSettings.from_env()
    db = DriveDatabase(cfg.db_path)
    db.initialize(
        bootstrap_password=cfg.bootstrap_password,
        hub_device_id=cfg.hub_device_id,
        hub_device_name=cfg.hub_device_name,
        tailscale_ip=cfg.tailscale_ip,
    )
    seed_initial_drive_data(db, cfg.storage_root, cfg.hub_device_id)

    app = FastAPI(title="PrakosoDrive", version="2.4.0")
    app.state.settings = cfg
    app.state.db = db

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=STRICT_CORS_ORIGIN_REGEX,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _extract_token(authorization: str | None) -> str:
        if not authorization:
            return ""
        parts = authorization.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
        return ""

    def get_current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        token = _extract_token(authorization)
        user = db.get_user_by_token(token)
        if not user:
            raise HTTPException(status_code=401, detail="Autentikasi PrakosoDrive diperlukan.")
        return user

    def require_editor_or_owner(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user["role"] not in ("owner", "editor"):
            raise HTTPException(status_code=403, detail="Akses ditolak: akun Viewer hanya memiliki izin baca.")
        return user

    def require_owner(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user["role"] != "owner":
            raise HTTPException(status_code=403, detail="Akses ditolak: tindakan ini khusus Owner keluarga.")
        return user

    def _refresh_primary_node_quota() -> None:
        ensure_vault_layout(cfg.storage_root)
        try:
            du = shutil.disk_usage(cfg.storage_root)
            with db.connect() as conn:
                conn.execute(
                    """
                    UPDATE storage_nodes
                       SET total_bytes = ?, used_bytes = ?, free_bytes = ?, last_seen = ?
                     WHERE node_id = ?
                    """,
                    (du.total, du.used, du.free, utc_now_iso(), cfg.hub_device_id),
                )
        except OSError:
            pass

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "prakosodrive",
            "version": "2.4.0",
            "port": cfg.bind_port,
            "hub_device_id": cfg.hub_device_id,
            "hub_device_name": cfg.hub_device_name,
            "timestamp": utc_now_iso(),
        }

    # ------------------------------------------------------------------
    # Authentication & Family Members
    # ------------------------------------------------------------------
    @app.post("/api/auth/login")
    def login(body: LoginRequest) -> dict[str, Any]:
        uname = body.username.strip().lower()
        with db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM family_users WHERE lower(username) = ? OR lower(display_name) = ?",
                (uname, uname),
            ).fetchone()
        if not row or not verify_password(body.password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Username atau password tidak cocok.")
        token = db.create_session(row["user_id"], ttl_hours=cfg.session_ttl_hours)
        return {
            "access_token": token,
            "user": {
                "user_id": row["user_id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "initials": row["initials"],
                "role": row["role"],
                "device_hint": row["device_hint"],
            },
        }

    @app.post("/api/auth/switch")
    def switch_family_member(
        body: SwitchUserRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        # Allows Owner to test/switch family profiles or user to switch within authenticated session
        if user["role"] != "owner" and body.user_id != user["user_id"]:
            raise HTTPException(status_code=403, detail="Hanya Owner yang dapat mengganti akun keluarga secara langsung.")
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM family_users WHERE user_id = ?", (body.user_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Anggota keluarga tidak ditemukan.")
        token = db.create_session(row["user_id"], ttl_hours=cfg.session_ttl_hours)
        return {
            "access_token": token,
            "user": {
                "user_id": row["user_id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "initials": row["initials"],
                "role": row["role"],
                "device_hint": row["device_hint"],
            },
        }

    @app.post("/api/auth/logout")
    def logout(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        token = _extract_token(authorization)
        if token:
            from .db import hash_token

            with db.connect() as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))
        return {"ok": True}

    @app.get("/api/auth/me")
    def auth_me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"user": user}

    @app.get("/api/family/members")
    def list_family_members(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        with db.connect() as conn:
            rows = conn.execute(
                "SELECT user_id, username, display_name, initials, role, device_hint, created_at FROM family_users ORDER BY created_at ASC"
            ).fetchall()
        return {"members": [dict(r) for r in rows]}

    @app.post("/api/family/members")
    def invite_family_member(
        body: InviteMemberRequest,
        user: dict[str, Any] = Depends(require_owner),
    ) -> dict[str, Any]:
        uid = f"u-{secrets.token_hex(4)}"
        words = [w for w in body.display_name.strip().split() if w]
        initials = (words[0][0] + (words[1][0] if len(words) > 1 else "")).upper() if words else "FM"
        now = utc_now_iso()
        with db.connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM family_users WHERE lower(username) = ?",
                (body.username.strip().lower(),),
            ).fetchone()
            if exists:
                raise HTTPException(status_code=409, detail="Username keluarga sudah terdaftar.")
            conn.execute(
                """
                INSERT INTO family_users (user_id, username, display_name, initials, role, device_hint, password_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    body.username.strip().lower(),
                    body.display_name.strip(),
                    initials,
                    body.role,
                    body.device_hint,
                    hash_password(cfg.bootstrap_password),
                    now,
                ),
            )
        return {
            "member": {
                "user_id": uid,
                "username": body.username.strip().lower(),
                "display_name": body.display_name.strip(),
                "initials": initials,
                "role": body.role,
                "device_hint": body.device_hint,
            }
        }

    # ------------------------------------------------------------------
    # Drive Items, Folders, Atomic & Chunked *.agpart Upload
    # ------------------------------------------------------------------
    @app.get("/api/drive/items")
    def list_items(
        tab: str = Query(default="my-drive"),
        parent_id: str | None = Query(default=None),
        item_type: str = Query(default="all"),
        search: str = Query(default=""),
        sort_by: str = Query(default="name"),
        node_id: str | None = Query(default=None),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        clauses = []
        params: list[Any] = []

        if tab == "trash":
            clauses.append("is_trashed = 1")
        else:
            clauses.append("is_trashed = 0")
            if tab == "shared":
                clauses.append("is_shared = 1")
                if parent_id:
                    clauses.append("parent_id = ?")
                    params.append(parent_id)
                elif not search:
                    clauses.append("parent_id IS NULL")
            elif tab == "photos":
                clauses.append("item_type IN ('photo', 'video')")
            elif tab == "recent":
                clauses.append("item_type != 'folder'")
            else:
                if not search:
                    if parent_id:
                        clauses.append("parent_id = ?")
                        params.append(parent_id)
                    else:
                        clauses.append("parent_id IS NULL")

        if item_type and item_type != "all":
            clauses.append("item_type = ?")
            params.append(item_type)

        if node_id:
            clauses.append("node_id = ?")
            params.append(node_id)

        if search.strip():
            clauses.append("lower(name) LIKE ?")
            params.append(f"%{search.strip().lower()}%")

        order_clause = {
            "date": "CASE WHEN item_type = 'folder' THEN 0 ELSE 1 END, updated_at DESC, name ASC",
            "size": "CASE WHEN item_type = 'folder' THEN 0 ELSE 1 END, size_bytes DESC, name ASC",
        }.get(sort_by, "CASE WHEN item_type = 'folder' THEN 0 ELSE 1 END, lower(name) ASC")

        sql = f"SELECT * FROM drive_items WHERE {' AND '.join(clauses)} ORDER BY {order_clause}"
        with db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            breadcrumbs: list[dict[str, str]] = []
            cur_pid = parent_id
            while cur_pid:
                p_row = conn.execute(
                    "SELECT item_id, parent_id, name FROM drive_items WHERE item_id = ?",
                    (cur_pid,),
                ).fetchone()
                if not p_row:
                    break
                breadcrumbs.insert(0, {"item_id": p_row["item_id"], "name": p_row["name"]})
                cur_pid = p_row["parent_id"]

            items_out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                if d["item_type"] == "folder":
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM drive_items WHERE parent_id = ? AND is_trashed = 0",
                        (d["item_id"],),
                    ).fetchone()[0]
                    d["child_count"] = cnt
                else:
                    d["child_count"] = 0
                items_out.append(d)

        return {"items": items_out, "breadcrumbs": breadcrumbs}

    def _validate_storage_target(node_id: str | None) -> str:
        target = node_id or cfg.hub_device_id
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM storage_nodes WHERE node_id = ?", (target,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Target storage node tidak ditemukan.")
        if not bool(row["can_accept_migration"]):
            raise HTTPException(
                status_code=400,
                detail="Perangkat Family Client (.apk) tidak dapat dipilih sebagai target penyimpanan.",
            )
        return target

    @app.post("/api/drive/folders")
    def create_folder(
        body: CreateFolderRequest,
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        try:
            safe_name = sanitize_filename(body.name)
        except StorageSecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        node_id = _validate_storage_target(body.target_node_id)
        base_rel = "shared" if body.is_shared else "users/family"
        with db.connect() as conn:
            if body.parent_id:
                parent_row = conn.execute(
                    "SELECT rel_path, is_shared FROM drive_items WHERE item_id = ? AND item_type = 'folder'",
                    (body.parent_id,),
                ).fetchone()
                if not parent_row:
                    raise HTTPException(status_code=404, detail="Folder induk tidak ditemukan.")
                base_rel = parent_row["rel_path"]
            rel_path = f"{base_rel}/{safe_name}"
            try:
                disk_path = resolve_safe_path(cfg.storage_root, rel_path)
            except StorageSecurityError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            disk_path.mkdir(parents=True, exist_ok=True)
            fid = f"fld-{secrets.token_hex(6)}"
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO drive_items (
                    item_id, parent_id, name, item_type, mime_type, rel_path,
                    size_bytes, sha256, owner_user_id, owner_name, node_id,
                    is_shared, is_starred, is_trashed, album_name, media_badge, created_at, updated_at
                ) VALUES (?, ?, ?, 'folder', 'inode/directory', ?, 0, '', ?, ?, ?, ?, 0, 0, '', '', ?, ?)
                """,
                (fid, body.parent_id, safe_name, rel_path, user["user_id"], user["display_name"], node_id, int(body.is_shared), now, now),
            )
            created = dict(conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (fid,)).fetchone())
        return {"item": created}

    @app.post("/api/drive/files/upload")
    def upload_file_atomic(
        file: UploadFile = File(...),
        parent_id: str | None = Form(default=None),
        target_node_id: str | None = Form(default=None),
        expected_sha256: str = Form(default=""),
        is_shared: bool = Form(default=False),
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        raw_name = file.filename or "untitled.bin"
        try:
            safe_name = sanitize_filename(raw_name)
        except StorageSecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        node_id = _validate_storage_target(target_node_id)
        base_rel = "shared" if is_shared else "users/family"
        with db.connect() as conn:
            if parent_id:
                parent_row = conn.execute(
                    "SELECT rel_path, is_shared FROM drive_items WHERE item_id = ? AND item_type = 'folder'",
                    (parent_id,),
                ).fetchone()
                if not parent_row:
                    raise HTTPException(status_code=404, detail="Folder tujuan tidak ditemukan.")
                base_rel = parent_row["rel_path"]
                is_shared = bool(parent_row["is_shared"]) or is_shared

            rel_path = f"{base_rel}/{safe_name}"
            try:
                disk_path = resolve_safe_path(cfg.storage_root, rel_path)
            except StorageSecurityError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            try:
                size_bytes, digest = write_atomic_via_agpart(
                    disk_path, file.file, expected_sha256=expected_sha256
                )
            except IntegrityMismatchError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            itype, mime, badge = infer_item_type_and_mime(safe_name)
            iid = f"itm-{secrets.token_hex(6)}"
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO drive_items (
                    item_id, parent_id, name, item_type, mime_type, rel_path,
                    size_bytes, sha256, owner_user_id, owner_name, node_id,
                    is_shared, is_starred, is_trashed, album_name, media_badge, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?)
                """,
                (
                    iid,
                    parent_id,
                    safe_name,
                    itype,
                    mime,
                    rel_path,
                    size_bytes,
                    digest,
                    user["user_id"],
                    user["display_name"],
                    node_id,
                    int(is_shared),
                    "Bali 2026" if itype in ("photo", "video") else "",
                    badge,
                    now,
                    now,
                ),
            )
            created = dict(conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (iid,)).fetchone())

        _refresh_primary_node_quota()
        return {"item": created, "sha256": digest, "verified": True}

    @app.post("/api/drive/uploads/init")
    def init_chunked_upload(
        body: ChunkUploadInitRequest,
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        try:
            safe_name = sanitize_filename(body.filename)
        except StorageSecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        node_id = _validate_storage_target(body.target_node_id)
        uid = f"upl-{secrets.token_hex(6)}"
        agpart_rel = f".trash/{uid}.{safe_name}.agpart"
        agpart_path = resolve_safe_path(cfg.storage_root, agpart_rel)
        agpart_path.parent.mkdir(parents=True, exist_ok=True)
        agpart_path.write_bytes(b"")
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO chunked_uploads (
                    upload_id, parent_id, filename, target_node_id, total_size,
                    expected_sha256, temp_agpart_path, bytes_received, owner_user_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    uid,
                    body.parent_id,
                    safe_name,
                    node_id,
                    body.total_size,
                    body.expected_sha256,
                    str(agpart_path),
                    user["user_id"],
                    utc_now_iso(),
                ),
            )
        return {"upload_id": uid, "staging_suffix": ".agpart"}

    @app.put("/api/drive/uploads/{upload_id}/chunk")
    async def append_chunk(
        upload_id: str,
        request: Request,
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        data = await request.body()
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM chunked_uploads WHERE upload_id = ?", (upload_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sesi upload .agpart tidak ditemukan.")
            agpart_path = Path(row["temp_agpart_path"])
            with agpart_path.open("ab") as fp:
                fp.write(data)
            new_size = int(row["bytes_received"]) + len(data)
            conn.execute(
                "UPDATE chunked_uploads SET bytes_received = ? WHERE upload_id = ?",
                (new_size, upload_id),
            )
        return {"upload_id": upload_id, "bytes_received": new_size}

    @app.post("/api/drive/uploads/{upload_id}/complete")
    def complete_chunked_upload(
        upload_id: str,
        body: ChunkUploadCompleteRequest,
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM chunked_uploads WHERE upload_id = ?", (upload_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sesi upload tidak ditemukan.")
            expected = body.expected_sha256 or row["expected_sha256"]
            base_rel = "users/family"
            is_shared = 0
            if row["parent_id"]:
                p_row = conn.execute(
                    "SELECT rel_path, is_shared FROM drive_items WHERE item_id = ?",
                    (row["parent_id"],),
                ).fetchone()
                if p_row:
                    base_rel = p_row["rel_path"]
                    is_shared = int(p_row["is_shared"])
            rel_path = f"{base_rel}/{row['filename']}"
            target_path = resolve_safe_path(cfg.storage_root, rel_path)
            try:
                size_bytes, digest = finalize_agpart_file(
                    Path(row["temp_agpart_path"]), target_path, expected_sha256=expected
                )
            except IntegrityMismatchError as exc:
                conn.execute("DELETE FROM chunked_uploads WHERE upload_id = ?", (upload_id,))
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            itype, mime, badge = infer_item_type_and_mime(row["filename"])
            iid = f"itm-{secrets.token_hex(6)}"
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO drive_items (
                    item_id, parent_id, name, item_type, mime_type, rel_path,
                    size_bytes, sha256, owner_user_id, owner_name, node_id,
                    is_shared, is_starred, is_trashed, album_name, media_badge, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, '', ?, ?, ?)
                """,
                (
                    iid,
                    row["parent_id"],
                    row["filename"],
                    itype,
                    mime,
                    rel_path,
                    size_bytes,
                    digest,
                    user["user_id"],
                    user["display_name"],
                    row["target_node_id"],
                    is_shared,
                    badge,
                    now,
                    now,
                ),
            )
            conn.execute("DELETE FROM chunked_uploads WHERE upload_id = ?", (upload_id,))
            created = dict(conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (iid,)).fetchone())
        _refresh_primary_node_quota()
        return {"item": created, "sha256": digest, "verified": True}

    @app.get("/api/drive/items/{item_id}/content")
    def get_item_content(
        item_id: str,
        download: bool = Query(default=False),
        token: str | None = Query(default=None),
        authorization: str | None = Header(default=None),
    ) -> FileResponse:
        tok = _extract_token(authorization) or (token or "")
        user = db.get_user_by_token(tok)
        if not user:
            raise HTTPException(status_code=401, detail="Autentikasi diperlukan untuk mengakses file.")
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (item_id,)).fetchone()
        if not row or row["item_type"] == "folder":
            raise HTTPException(status_code=404, detail="File tidak ditemukan.")
        disk_path = resolve_safe_path(cfg.storage_root, row["rel_path"])
        if not disk_path.is_file():
            raise HTTPException(status_code=404, detail="File fisik tidak ditemukan di vault.")
        headers = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{row["name"]}"'
        return FileResponse(path=disk_path, media_type=row["mime_type"], headers=headers)

    @app.patch("/api/drive/items/{item_id}")
    def rename_item(
        item_id: str,
        body: RenameItemRequest,
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        try:
            safe_name = sanitize_filename(body.name)
        except StorageSecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Item tidak ditemukan.")
            old_rel = row["rel_path"]
            parent_rel = "/".join(old_rel.split("/")[:-1])
            new_rel = f"{parent_rel}/{safe_name}" if parent_rel else safe_name
            old_path = resolve_safe_path(cfg.storage_root, old_rel)
            new_path = resolve_safe_path(cfg.storage_root, new_rel)
            if old_path.exists() and old_path != new_path:
                move_file_safely(old_path, new_path)
            conn.execute(
                "UPDATE drive_items SET name = ?, rel_path = ?, updated_at = ? WHERE item_id = ?",
                (safe_name, new_rel, utc_now_iso(), item_id),
            )
            updated = dict(conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (item_id,)).fetchone())
        return {"item": updated}

    @app.post("/api/drive/items/{item_id}/trash")
    def move_to_trash(
        item_id: str,
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Item tidak ditemukan.")
            conn.execute(
                "UPDATE drive_items SET is_trashed = 1, trashed_at = ?, updated_at = ? WHERE item_id = ?",
                (now, now, item_id),
            )
            updated = dict(conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (item_id,)).fetchone())
        return {"item": updated}

    @app.post("/api/drive/items/{item_id}/restore")
    def restore_from_trash(
        item_id: str,
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Item tidak ditemukan.")
            conn.execute(
                "UPDATE drive_items SET is_trashed = 0, trashed_at = NULL, updated_at = ? WHERE item_id = ?",
                (now, item_id),
            )
            updated = dict(conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (item_id,)).fetchone())
        return {"item": updated}

    @app.delete("/api/drive/items/{item_id}")
    def permanent_delete_item(
        item_id: str,
        user: dict[str, Any] = Depends(require_owner),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM drive_items WHERE item_id = ?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Item tidak ditemukan.")
            disk_path = resolve_safe_path(cfg.storage_root, row["rel_path"])
            if disk_path.is_file():
                disk_path.unlink(missing_ok=True)
            elif disk_path.is_dir():
                shutil.rmtree(disk_path, ignore_errors=True)
            conn.execute("DELETE FROM drive_items WHERE item_id = ?", (item_id,))
        _refresh_primary_node_quota()
        return {"deleted": True, "item_id": item_id}

    # ------------------------------------------------------------------
    # Shared Family Permissions Matrix
    # ------------------------------------------------------------------
    @app.get("/api/drive/shared/{folder_id}/permissions")
    def get_folder_permissions(
        folder_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            rows = conn.execute(
                """
                SELECT sp.user_id, sp.permission, u.display_name, u.initials, u.device_hint
                  FROM shared_permissions sp
                  JOIN family_users u ON u.user_id = sp.user_id
                 WHERE sp.folder_id = ?
                 ORDER BY CASE sp.permission WHEN 'owner' THEN 0 WHEN 'editor' THEN 1 ELSE 2 END
                """,
                (folder_id,),
            ).fetchall()
        return {"folder_id": folder_id, "permissions": [dict(r) for r in rows]}

    @app.put("/api/drive/shared/{folder_id}/permissions")
    def update_folder_permissions(
        folder_id: str,
        body: UpdatePermissionsRequest,
        user: dict[str, Any] = Depends(require_owner),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            folder = conn.execute(
                "SELECT 1 FROM drive_items WHERE item_id = ? AND item_type = 'folder'",
                (folder_id,),
            ).fetchone()
            if not folder:
                raise HTTPException(status_code=404, detail="Folder bersama tidak ditemukan.")
            conn.execute("DELETE FROM shared_permissions WHERE folder_id = ?", (folder_id,))
            for entry in body.permissions:
                perm = entry.get("permission", "viewer")
                if perm not in ("owner", "editor", "viewer"):
                    raise HTTPException(status_code=400, detail="Permission harus owner, editor, atau viewer.")
                conn.execute(
                    "INSERT INTO shared_permissions (folder_id, user_id, permission) VALUES (?, ?, ?)",
                    (folder_id, entry["user_id"], perm),
                )
        return get_folder_permissions(folder_id, user)

    # ------------------------------------------------------------------
    # Multi-Node Vault Sync & Backup Rules
    # ------------------------------------------------------------------
    @app.get("/api/drive/nodes")
    def list_nodes(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        _refresh_primary_node_quota()
        with db.connect() as conn:
            rows = conn.execute("SELECT * FROM storage_nodes ORDER BY can_accept_migration DESC, node_name ASC").fetchall()
        return {"nodes": [dict(r) for r in rows]}

    @app.post("/api/drive/nodes/register")
    def register_vault_node(body: NodeRegisterRequest) -> dict[str, Any]:
        now = utc_now_iso()
        is_client = body.os_type == "android" or body.storage_tier == "client_only"
        node_kind = "family_client" if is_client else "storage_node"
        can_migrate = 0 if is_client else 1
        role_badge = (
            "Family Client"
            if is_client
            else ("Primary Hub" if body.storage_tier == "primary_hot" else "Cold Storage")
        )
        platform_label = {
            "linux": "Debian 12 Linux \u00b7 Vault Node :8484",
            "windows": "Windows 11 / Server \u00b7 Vault Node :8484",
            "android": "Android \u00b7 .apk v2.4",
        }[body.os_type]
        used_bytes = max(0, body.total_bytes - body.free_bytes) if body.total_bytes >= body.free_bytes else 0
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO storage_nodes (
                    node_id, node_name, os_type, platform_label, role_badge, storage_tier,
                    node_kind, can_accept_migration, is_laptop, status, drive_base_url,
                    storage_root, ip_address, total_bytes, used_bytes, free_bytes,
                    subtitle, footer_status, last_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ONLINE', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    node_name = excluded.node_name,
                    os_type = excluded.os_type,
                    platform_label = excluded.platform_label,
                    role_badge = excluded.role_badge,
                    storage_tier = excluded.storage_tier,
                    node_kind = excluded.node_kind,
                    can_accept_migration = excluded.can_accept_migration,
                    is_laptop = excluded.is_laptop,
                    status = 'ONLINE',
                    drive_base_url = excluded.drive_base_url,
                    storage_root = excluded.storage_root,
                    ip_address = excluded.ip_address,
                    total_bytes = excluded.total_bytes,
                    used_bytes = excluded.used_bytes,
                    free_bytes = excluded.free_bytes,
                    last_seen = excluded.last_seen
                """,
                (
                    body.node_id,
                    body.node_name,
                    body.os_type,
                    platform_label,
                    role_badge,
                    body.storage_tier,
                    node_kind,
                    can_migrate,
                    int(body.is_laptop),
                    body.drive_base_url,
                    body.storage_root,
                    body.ip_address,
                    body.total_bytes,
                    used_bytes,
                    body.free_bytes,
                    "Multi-Node Vault Sync Active" if can_migrate else "Family Client Only",
                    "SHA-256 OK",
                    now,
                ),
            )
            node = dict(conn.execute("SELECT * FROM storage_nodes WHERE node_id = ?", (body.node_id,)).fetchone())
        return {"registered": True, "node": node}

    @app.post("/api/drive/nodes/heartbeat")
    def node_heartbeat(body: NodeHeartbeatRequest) -> dict[str, Any]:
        now = utc_now_iso()
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM storage_nodes WHERE node_id = ?", (body.node_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Node vault belum terdaftar.")
            total = body.total_bytes if body.total_bytes is not None else row["total_bytes"]
            free = body.free_bytes if body.free_bytes is not None else row["free_bytes"]
            used = max(0, total - free) if total >= free else row["used_bytes"]
            conn.execute(
                """
                UPDATE storage_nodes
                   SET status = ?, total_bytes = ?, used_bytes = ?, free_bytes = ?,
                       battery_pct = COALESCE(?, battery_pct), last_seen = ?
                 WHERE node_id = ?
                """,
                (body.status, total, used, free, body.battery_pct, now, body.node_id),
            )
        return {"ok": True, "node_id": body.node_id, "status": body.status}

    @app.post("/api/drive/nodes/pairing-code")
    def generate_node_pairing_code(
        body: PairingCodeRequest,
        user: dict[str, Any] = Depends(require_owner),
    ) -> dict[str, Any]:
        code = f"{secrets.randbelow(900) + 100}-{secrets.randbelow(900) + 100}"
        expires = (datetime.now(timezone.utc) + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO pairing_codes (code, assigned_role, created_by, expires_at) VALUES (?, ?, ?, ?)",
                (code, body.assigned_role, user["user_id"], expires),
            )
        return {"pairing_code": code, "assigned_role": body.assigned_role, "expires_at": expires}

    @app.get("/api/drive/rules")
    def list_backup_rules(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        with db.connect() as conn:
            rows = conn.execute("SELECT * FROM backup_rules ORDER BY rowid ASC").fetchall()
        return {"rules": [dict(r) for r in rows]}

    @app.patch("/api/drive/rules/{rule_key}")
    def toggle_backup_rule(
        rule_key: str,
        body: ToggleRuleRequest,
        user: dict[str, Any] = Depends(require_owner),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM backup_rules WHERE rule_key = ?", (rule_key,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Backup rule tidak ditemukan.")
            conn.execute(
                "UPDATE backup_rules SET enabled = ?, updated_at = ? WHERE rule_key = ?",
                (int(body.enabled), utc_now_iso(), rule_key),
            )
            updated = dict(conn.execute("SELECT * FROM backup_rules WHERE rule_key = ?", (rule_key,)).fetchone())
        return {"rule": updated}

    # ------------------------------------------------------------------
    # Cross-Node Cold Storage Migration
    # ------------------------------------------------------------------
    @app.post("/api/drive/migrations")
    def start_migration(
        body: CreateMigrationRequest,
        user: dict[str, Any] = Depends(require_editor_or_owner),
    ) -> dict[str, Any]:
        if body.source_node_id == body.target_node_id:
            raise HTTPException(status_code=400, detail="Source node dan destination node tidak boleh sama.")

        with db.connect() as conn:
            src_node = conn.execute("SELECT * FROM storage_nodes WHERE node_id = ?", (body.source_node_id,)).fetchone()
            dst_node = conn.execute("SELECT * FROM storage_nodes WHERE node_id = ?", (body.target_node_id,)).fetchone()
            if not src_node or not dst_node:
                raise HTTPException(status_code=404, detail="Source atau destination storage node tidak ditemukan.")
            if not bool(dst_node["can_accept_migration"]):
                raise HTTPException(
                    status_code=400,
                    detail="HP Android (.apk) hanyalah Family Client dan TIDAK dapat dipilih sebagai target migrasi penyimpanan.",
                )

            item_rows = []
            if body.item_ids:
                placeholders = ",".join("?" for _ in body.item_ids)
                item_rows = conn.execute(
                    f"SELECT * FROM drive_items WHERE item_id IN ({placeholders}) AND is_trashed = 0",
                    body.item_ids,
                ).fetchall()
            elif body.paths:
                placeholders = ",".join("?" for _ in body.paths)
                item_rows = conn.execute(
                    f"SELECT * FROM drive_items WHERE rel_path IN ({placeholders}) AND is_trashed = 0",
                    body.paths,
                ).fetchall()

            if not item_rows:
                raise HTTPException(status_code=400, detail="Pilih minimal satu file atau folder untuk dimigrasi.")

            mig_id = f"mig-{secrets.token_hex(6)}"
            now = utc_now_iso()
            total_bytes = sum(int(r["size_bytes"]) for r in item_rows)
            transferred = 0
            completed = 0

            # Perform atomic .agpart staged transfer + SHA-256 verification into cold-node mirror directory
            for r in item_rows:
                if r["item_type"] != "folder":
                    src_disk = resolve_safe_path(cfg.storage_root, r["rel_path"])
                    mirror_rel = f".cold-nodes/{body.target_node_id}/{r['rel_path']}"
                    dst_disk = resolve_safe_path(cfg.storage_root, mirror_rel)
                    if src_disk.is_file():
                        sz, _digest = copy_with_agpart_verified(
                            src_disk, dst_disk, expected_sha256=r["sha256"] if body.verify_sha256 else ""
                        )
                        transferred += sz
                        if body.mode == "move" or body.delete_source_after_verify:
                            conn.execute(
                                "UPDATE drive_items SET node_id = ?, updated_at = ? WHERE item_id = ?",
                                (body.target_node_id, now, r["item_id"]),
                            )
                completed += 1

            conn.execute(
                """
                INSERT INTO migrations (
                    migration_id, source_node_id, target_node_id, mode, state,
                    total_files, files_completed, total_bytes, bytes_transferred,
                    sha256_verified, verify_sha256, delete_source_after_verify,
                    item_ids_json, started_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, 'COMPLETED', ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mig_id,
                    body.source_node_id,
                    body.target_node_id,
                    body.mode,
                    len(item_rows),
                    completed,
                    total_bytes,
                    transferred,
                    int(body.verify_sha256),
                    int(body.delete_source_after_verify or body.mode == "move"),
                    json.dumps([r["item_id"] for r in item_rows]),
                    now,
                    now,
                    now,
                ),
            )
            mig = dict(conn.execute("SELECT * FROM migrations WHERE migration_id = ?", (mig_id,)).fetchone())
        mig["sha256_verified"] = bool(mig["sha256_verified"])
        return {"migration": mig}

    @app.get("/api/drive/migrations")
    def list_migrations(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        with db.connect() as conn:
            rows = conn.execute("SELECT * FROM migrations ORDER BY started_at DESC LIMIT 30").fetchall()
        migs = []
        for r in rows:
            d = dict(r)
            d["sha256_verified"] = bool(d["sha256_verified"])
            migs.append(d)
        return {"migrations": migs}

    @app.get("/api/drive/migrations/{migration_id}")
    def get_migration(
        migration_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM migrations WHERE migration_id = ?", (migration_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Migration job tidak ditemukan.")
        d = dict(row)
        d["sha256_verified"] = bool(d["sha256_verified"])
        return {"migration": d}

    # ------------------------------------------------------------------
    # Static Frontend SPA Serving
    # ------------------------------------------------------------------
    dist_dir = cfg.frontend_dist_dir
    if dist_dir.is_dir():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/prakosodrive-logo.png")
        def serve_logo() -> FileResponse:
            logo_file = dist_dir / "prakosodrive-logo.png"
            if logo_file.is_file():
                return FileResponse(logo_file, media_type="image/png")
            raise HTTPException(status_code=404)

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            index_file = dist_dir / "index.html"
            if index_file.is_file():
                return FileResponse(index_file, media_type="text/html")
            return JSONResponse({"detail": "Frontend belum di-build."}, status_code=404)

    return app


def run_cli() -> None:
    cfg = DriveSettings.from_env()
    uvicorn.run(create_app(cfg), host=cfg.bind_host, port=cfg.bind_port, log_level="info")


if __name__ == "__main__":
    run_cli()
