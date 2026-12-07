"""
Manajemen Full Context Antigravity (`~/.gemini/antigravity*/...`):
- Ekstraksi `brain/<conversationId>/`, `conversations/`, dan `mcp_config.json`.
- Wajib SQLite WAL checkpoint (`PRAGMA wal_checkpoint(TRUNCATE);`) sebelum menyalin DB.
- Injeksi balik konteks saat `ag-unpack`.
- Opsi reset key `state.vscdb` di Windows 11 lengkap dengan backup otomatis.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sqlite3
from pathlib import Path
from typing import Iterable

from .contract import CONTEXT_INDEX_FILENAME, ScaffolderError
from .normalizer import SQLITE_MAGIC_HEADER, remap_directory_in_place

SQLITE_SIDE_SUFFIXES: tuple[str, ...] = ("-wal", "-shm", "-journal")
SQLITE_FILE_EXTENSIONS: frozenset[str] = frozenset({".db", ".sqlite", ".sqlite3", ".vscdb"})

DEFAULT_WIN11_VSCDB_RESET_KEYS: tuple[str, ...] = (
    "antigravity.conversationState",
    "antigravity.brainIndex",
    "antigravity.activeConversationId",
    "jetskiStateSync.agentManagerInitState",
)


def default_gemini_home() -> Path:
    env_override = os.environ.get("AG_GEMINI_HOME")
    if env_override:
        return Path(env_override).expanduser().resolve()
    return (Path.home() / ".gemini").resolve()


def default_win11_vscdb_path() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    candidate = Path(appdata) / "Antigravity" / "User" / "globalStorage" / "state.vscdb"
    return candidate


def is_sqlite_database_file(file_path: Path) -> bool:
    """Mendeteksi apakah file adalah database SQLite3 berdasarkan ekstensi atau magic header."""
    if not file_path.is_file() or file_path.is_symlink():
        return False
    if file_path.name.endswith(SQLITE_SIDE_SUFFIXES):
        return False
    try:
        with open(file_path, "rb") as fp:
            header = fp.read(16)
        if header == SQLITE_MAGIC_HEADER:
            return True
        if file_path.stat().st_size == 0 and file_path.suffix.lower() in SQLITE_FILE_EXTENSIONS:
            return True
    except OSError:
        return False
    return False


def checkpoint_sqlite_wal(db_path: Path) -> tuple[int, int, int]:
    """
    Menjalankan `PRAGMA wal_checkpoint(TRUNCATE);` pada database SQLite sebelum disalin,
    sehingga seluruh halaman transaksi di `-wal` digabungkan bersih ke file utama.
    Mengembalikan tuple `(busy, log_frames, checkpointed_frames)`.
    """
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
        conn.commit()
        if row and len(row) >= 3:
            return int(row[0]), int(row[1]), int(row[2])
        return (0, 0, 0)
    finally:
        conn.close()


def _copy_file_with_sqlite_checkpoint(
    src_file: Path,
    dst_file: Path,
    checkpointed_dbs: list[str],
    gemini_home: Path,
) -> None:
    """Menyalin file, dengan menjalankan WAL checkpoint terlebih dahulu jika SQLite DB."""
    if src_file.name.endswith(SQLITE_SIDE_SUFFIXES):
        # File -wal / -shm tidak perlu disalin terpisah setelah TRUNCATE checkpoint pada DB induk
        return

    dst_file.parent.mkdir(parents=True, exist_ok=True)
    if is_sqlite_database_file(src_file):
        checkpoint_sqlite_wal(src_file)
        # Gunakan SQLite backup API agar snapshot dijamin atomik walau ada pembaca lain
        src_conn = sqlite3.connect(str(src_file), timeout=10.0)
        dst_conn = sqlite3.connect(str(dst_file), timeout=10.0)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        try:
            rel_db = src_file.relative_to(gemini_home).as_posix()
        except ValueError:
            rel_db = src_file.name
        checkpointed_dbs.append(rel_db)
    else:
        shutil.copy2(src_file, dst_file)


def _copy_tree_with_checkpoints(
    src_dir: Path,
    dst_dir: Path,
    checkpointed_dbs: list[str],
    gemini_home: Path,
) -> int:
    copied = 0
    if not src_dir.is_dir():
        return 0
    # Pastikan semua SQLite DB di-checkpoint lebih dulu sebelum iterasi file
    for candidate in sorted(src_dir.rglob("*")):
        if is_sqlite_database_file(candidate):
            checkpoint_sqlite_wal(candidate)

    for item in sorted(src_dir.rglob("*")):
        if item.is_symlink() or not item.is_file():
            continue
        if item.name.endswith(SQLITE_SIDE_SUFFIXES):
            continue
        rel = item.relative_to(src_dir)
        _copy_file_with_sqlite_checkpoint(item, dst_dir / rel, checkpointed_dbs, gemini_home)
        copied += 1
    return copied


def collect_antigravity_context(
    gemini_home: Path,
    staging_context_dir: Path,
    conversation_id: str | None = None,
) -> dict[str, object]:
    """
    Menarik full context Antigravity dari `~/.gemini/antigravity*`:
      - `brain/<conversationId>/` (atau seluruh `brain/*/` bila conversation_id tidak dibatasi)
      - `conversations/`
      - `mcp_config.json`
    Menjalankan `PRAGMA wal_checkpoint(TRUNCATE);` pada setiap database SQLite.
    """
    staging_context_dir.mkdir(parents=True, exist_ok=True)
    checkpointed_dbs: list[str] = []
    collected_roots: list[str] = []
    copied_files_count = 0

    if gemini_home.is_dir():
        # Cek mcp_config.json tingkat root ~/.gemini bila ada
        root_mcp = gemini_home / "mcp_config.json"
        if root_mcp.is_file():
            _copy_file_with_sqlite_checkpoint(
                root_mcp,
                staging_context_dir / "mcp_config.json",
                checkpointed_dbs,
                gemini_home,
            )
            copied_files_count += 1

        ag_dirs = sorted(
            d for d in gemini_home.glob("antigravity*") if d.is_dir() and not d.is_symlink()
        )
        for ag_dir in ag_dirs:
            rel_ag = ag_dir.relative_to(gemini_home).as_posix()
            collected_roots.append(rel_ag)
            dst_ag = staging_context_dir / rel_ag

            # 1. brain/<conversationId>/ atau brain/
            brain_dir = ag_dir / "brain"
            if brain_dir.is_dir():
                if conversation_id:
                    conv_brain = brain_dir / conversation_id
                    if conv_brain.is_dir():
                        copied_files_count += _copy_tree_with_checkpoints(
                            conv_brain,
                            dst_ag / "brain" / conversation_id,
                            checkpointed_dbs,
                            gemini_home,
                        )
                else:
                    copied_files_count += _copy_tree_with_checkpoints(
                        brain_dir,
                        dst_ag / "brain",
                        checkpointed_dbs,
                        gemini_home,
                    )

            # 2. conversations/ (wajib WAL checkpoint pada DB percakapan)
            conversations_dir = ag_dir / "conversations"
            if conversations_dir.is_dir():
                copied_files_count += _copy_tree_with_checkpoints(
                    conversations_dir,
                    dst_ag / "conversations",
                    checkpointed_dbs,
                    gemini_home,
                )

            # 3. mcp_config.json di dalam antigravity*/
            ag_mcp = ag_dir / "mcp_config.json"
            if ag_mcp.is_file():
                _copy_file_with_sqlite_checkpoint(
                    ag_mcp,
                    dst_ag / "mcp_config.json",
                    checkpointed_dbs,
                    gemini_home,
                )
                copied_files_count += 1

    index_meta: dict[str, object] = {
        "conversation_id": conversation_id,
        "antigravity_roots": collected_roots,
        "copied_files_count": copied_files_count,
        "checkpointed_sqlite_dbs": sorted(set(checkpointed_dbs)),
    }
    (staging_context_dir / CONTEXT_INDEX_FILENAME).write_text(
        json.dumps(index_meta, indent=2),
        encoding="utf-8",
        newline="\n",
    )
    return index_meta


def inject_antigravity_context(
    extracted_workspace_dir: Path,
    context_subdir_name: str,
    target_workspace_root: Path,
    target_gemini_home: Path,
) -> list[str]:
    """
    Melakukan remapping path pada `.ag-context/`, menyalin balik `brain/`,
    `conversations/`, dan `mcp_config.json` ke `target_gemini_home`, lalu menghapus
    folder staging `.ag-context/` dari workspace proyek.
    """
    staged_ctx = extracted_workspace_dir / context_subdir_name
    if not staged_ctx.is_dir():
        return []

    remap_directory_in_place(
        root_dir=staged_ctx,
        target_workspace_root=target_workspace_root,
        target_gemini_home=target_gemini_home,
    )

    injected_files: list[str] = []
    target_gemini_home.mkdir(parents=True, exist_ok=True)

    for item in sorted(staged_ctx.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        if item.name == CONTEXT_INDEX_FILENAME and item.parent == staged_ctx:
            continue

        rel = item.relative_to(staged_ctx)
        dst = target_gemini_home / rel
        dst.parent.mkdir(parents=True, exist_ok=True)

        # Jika tujuan sudah berupa SQLite DB dengan WAL aktif, checkpoint dulu sebelum ditimpa
        if dst.is_file() and is_sqlite_database_file(dst):
            try:
                checkpoint_sqlite_wal(dst)
            except sqlite3.Error:
                pass

        shutil.copy2(item, dst)
        injected_files.append(rel.as_posix())

    shutil.rmtree(staged_ctx)
    return injected_files


def reset_win11_vscdb_keys(
    vscdb_path: Path,
    keys_to_reset: Iterable[str] | None = None,
) -> dict[str, object]:
    """
    Membuat backup otomatis dari `state.vscdb` di Windows 11, menjalankan WAL checkpoint,
    dan menghapus/mereset key state Antigravity di `ItemTable` agar IDE memuat ulang
    konteks `brain/` & `conversations/` yang baru diinjeksi.
    """
    if not vscdb_path.is_file():
        raise ScaffolderError(f"File state.vscdb tidak ditemukan di: {vscdb_path}")

    checkpoint_sqlite_wal(vscdb_path)

    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = vscdb_path.with_name(f"{vscdb_path.name}.bak.{ts}")

    src_conn = sqlite3.connect(str(vscdb_path), timeout=10.0)
    bak_conn = sqlite3.connect(str(backup_path), timeout=10.0)
    try:
        src_conn.backup(bak_conn)
    finally:
        bak_conn.close()
        src_conn.close()

    target_keys = list(keys_to_reset) if keys_to_reset else list(DEFAULT_WIN11_VSCDB_RESET_KEYS)
    deleted_count = 0

    conn = sqlite3.connect(str(vscdb_path), timeout=10.0)
    try:
        table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ItemTable'"
        ).fetchone()
        if table_exists:
            for key in target_keys:
                if "%" in key:
                    cur = conn.execute("DELETE FROM ItemTable WHERE key LIKE ?", (key,))
                else:
                    cur = conn.execute("DELETE FROM ItemTable WHERE key = ?", (key,))
                deleted_count += max(cur.rowcount, 0)
            conn.commit()
        checkpoint_sqlite_wal(vscdb_path)
    finally:
        conn.close()

    return {
        "vscdb_path": str(vscdb_path),
        "backup_path": str(backup_path),
        "keys_targeted": target_keys,
        "deleted_rows": deleted_count,
    }
