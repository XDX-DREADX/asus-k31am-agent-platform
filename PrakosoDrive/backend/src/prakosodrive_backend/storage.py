"""
Manajemen penyimpanan fisik PrakosoDrive pada `/srv/ag/personal` (atau `C:\\ag-platform\\personal`):
- Menjamin subdirektori `{users,shared,.trash,.thumbnails}`.
- Proteksi path traversal (menolak `..`, null byte, atau symlink keluar root).
- Atomic staging memakai file sementara `*.agpart` + verifikasi SHA-256 sebelum `os.replace`.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import struct
import zlib
from pathlib import Path
from typing import BinaryIO

from .db import DriveDatabase, utc_now_iso


class StorageSecurityError(ValueError):
    """Dilempar saat terdeteksi path traversal atau nama file berbahaya."""


class IntegrityMismatchError(ValueError):
    """Dilempar saat checksum SHA-256 file tidak cocok dengan expected_sha256."""


VAULT_SUBDIRS = ("users", "shared", ".trash", ".thumbnails")


def ensure_vault_layout(storage_root: Path) -> None:
    storage_root.mkdir(parents=True, exist_ok=True)
    for sub in VAULT_SUBDIRS:
        (storage_root / sub).mkdir(parents=True, exist_ok=True)


def sanitize_filename(name: str) -> str:
    cleaned = name.strip().replace("\\", "/").split("/")[-1]
    if not cleaned or cleaned in (".", "..") or "\x00" in cleaned:
        raise StorageSecurityError("Nama file atau folder tidak valid.")
    return cleaned


def resolve_safe_path(storage_root: Path, rel_path: str) -> Path:
    if "\x00" in rel_path or rel_path.startswith("/") or rel_path.startswith("\\"):
        raise StorageSecurityError("Path relatif tidak boleh absolut atau mengandung null byte.")
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise StorageSecurityError("Terdeteksi path traversal ('..').")
    if parts and ":" in parts[0]:
        raise StorageSecurityError("Path tidak boleh memuat prefix drive.")
    root_resolved = storage_root.resolve()
    candidate = (root_resolved.joinpath(*parts)).resolve() if parts else root_resolved
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise StorageSecurityError("Path keluar dari batas root Personal Vault.") from exc
    return candidate


def compute_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        while True:
            chunk = fp.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def write_atomic_via_agpart(
    target_path: Path,
    stream: BinaryIO,
    expected_sha256: str = "",
) -> tuple[int, str]:
    """Menulis stream ke file sementara `*.agpart`, verifikasi SHA-256, lalu rename atomik."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    agpart_path = target_path.parent / f".{target_path.name}.{secrets.token_hex(6)}.agpart"
    h = hashlib.sha256()
    total = 0
    try:
        with agpart_path.open("wb") as out:
            while True:
                buf = stream.read(65536)
                if not buf:
                    break
                out.write(buf)
                h.update(buf)
                total += len(buf)
        digest = h.hexdigest()
        if expected_sha256 and digest.lower() != expected_sha256.strip().lower():
            raise IntegrityMismatchError(
                f"SHA-256 mismatch: expected {expected_sha256.lower()}, got {digest}"
            )
        os.replace(agpart_path, target_path)
        return total, digest
    except Exception:
        agpart_path.unlink(missing_ok=True)
        raise


def finalize_agpart_file(
    agpart_path: Path,
    target_path: Path,
    expected_sha256: str = "",
) -> tuple[int, str]:
    if not agpart_path.is_file():
        raise FileNotFoundError("File staging .agpart tidak ditemukan.")
    try:
        digest = compute_sha256_file(agpart_path)
        size_bytes = agpart_path.stat().st_size
        if expected_sha256 and digest.lower() != expected_sha256.strip().lower():
            raise IntegrityMismatchError(
                f"SHA-256 mismatch: expected {expected_sha256.lower()}, got {digest}"
            )
        target_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(agpart_path, target_path)
        return size_bytes, digest
    except Exception:
        agpart_path.unlink(missing_ok=True)
        raise


def copy_with_agpart_verified(
    src_path: Path,
    dst_path: Path,
    expected_sha256: str = "",
) -> tuple[int, str]:
    with src_path.open("rb") as fp:
        return write_atomic_via_agpart(dst_path, fp, expected_sha256=expected_sha256)


def infer_item_type_and_mime(filename: str) -> tuple[str, str, str]:
    ext = Path(filename).suffix.lower()
    if ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".raw", ".dng"):
        mime = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".svg": "image/svg+xml",
        }.get(ext, "image/jpeg")
        badge = "RAW" if ext in (".raw", ".dng") else ("HDR" if ext == ".png" else "12 MP")
        return "photo", mime, badge
    if ext in (".mp4", ".mov", ".mkv", ".webm", ".avi"):
        return "video", "video/mp4", "4K"
    if ext == ".pdf":
        return "doc", "application/pdf", "PDF"
    if ext in (".doc", ".docx", ".txt", ".md", ".csv", ".xlsx"):
        return "doc", "application/octet-stream" if ext == ".docx" else "text/plain", "DOC"
    if ext in (".zip", ".tar", ".zst", ".gz", ".7z"):
        return "archive", "application/zip", "ZIP"
    return "other", "application/octet-stream", "FILE"


def _make_sample_png(color_top: tuple[int, int, int], color_bottom: tuple[int, int, int], width: int = 320, height: int = 200) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    rows = []
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(color_top[0] * (1 - t) + color_bottom[0] * t)
        g = int(color_top[1] * (1 - t) + color_bottom[1] * t)
        b = int(color_top[2] * (1 - t) + color_bottom[2] * t)
        # Subtle warm sun circle near upper right
        row = bytearray([0])
        for x in range(width):
            dx = x - int(width * 0.72)
            dy = y - int(height * 0.32)
            if dx * dx + dy * dy <= 28 * 28:
                row.extend([253, 224, 71, 255])
            else:
                row.extend([r, g, b, 255])
        rows.append(bytes(row))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b"")


def _make_sample_pdf(title: str) -> bytes:
    text = f"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >> endobj\n4 0 obj << /Length 44 >> stream\nBT /F1 18 Tf 72 720 Td ({title}) Tj ET\nendstream endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"
    return text.encode("ascii", errors="ignore")


def seed_initial_drive_data(db: DriveDatabase, storage_root: Path, hub_device_id: str) -> None:
    ensure_vault_layout(storage_root)
    with db.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM drive_items").fetchone()[0]
        if count > 0:
            return

        now = utc_now_iso()
        folders = [
            ("fld-liburan-2026", None, "Liburan 2026", "users/family/Liburan 2026", "u-alya", "Alya K.", 1, ""),
            ("fld-bali-beach", "fld-liburan-2026", "Bali Beach Photos", "users/family/Liburan 2026/Bali Beach Photos", "u-alya", "Alya K.", 1, "Bali 2026"),
            ("fld-hotel-flights", "fld-liburan-2026", "Hotel & Flights", "users/family/Liburan 2026/Hotel & Flights", "u-alya", "Alya K.", 1, ""),
            ("fld-dokumen-pajak", None, "Dokumen_Pajak", "shared/Dokumen_Pajak", "u-budi", "Budi Prakoso", 1, ""),
            ("fld-liburan-bali", None, "Liburan_Bali", "shared/Liburan_Bali", "u-budi", "Budi Prakoso", 1, "Bali 2026"),
            ("fld-tugas-rafi", None, "Tugas_Sekolah_Rafi", "shared/Tugas_Sekolah_Rafi", "u-budi", "Budi Prakoso", 1, ""),
        ]
        for fid, pid, name, rel_path, uid, uname, is_shared, album in folders:
            resolve_safe_path(storage_root, rel_path).mkdir(parents=True, exist_ok=True)
            conn.execute(
                """
                INSERT INTO drive_items (
                    item_id, parent_id, name, item_type, mime_type, rel_path,
                    size_bytes, sha256, owner_user_id, owner_name, node_id,
                    is_shared, is_starred, is_trashed, album_name, media_badge, created_at, updated_at
                ) VALUES (?, ?, ?, 'folder', 'inode/directory', ?, 0, '', ?, ?, ?, ?, 0, 0, ?, '', ?, ?)
                """,
                (fid, pid, name, rel_path, uid, uname, hub_device_id, is_shared, album, now, now),
            )

        sample_files: list[tuple[str, str | None, str, str, str, bytes, str, str, int, int, str, str]] = [
            (
                "itm-bali-sunset",
                "fld-liburan-2026",
                "Bali_Sunset_2026.png",
                "photo",
                "image/png",
                _make_sample_png((37, 99, 235), (249, 115, 22)),
                "u-alya",
                "Alya K.",
                1,
                0,
                "Bali 2026",
                "HDR",
            ),
            (
                "itm-itinerary-pdf",
                "fld-liburan-2026",
                "Itinerary_Bali_2026.pdf",
                "doc",
                "application/pdf",
                _make_sample_pdf("PrakosoDrive - Itinerary Bali 2026"),
                "u-budi",
                "Budi Prakoso",
                1,
                0,
                "",
                "PDF",
            ),
            (
                "itm-packing-list",
                "fld-liburan-2026",
                "Packing_List.txt",
                "doc",
                "text/plain",
                b"Daftar Perlengkapan Liburan Keluarga Prakoso 2026:\n- Kamera & Tripod\n- Powerbank\n- Dokumen KTP/KK\n",
                "u-alya",
                "Alya K.",
                0,
                0,
                "",
                "DOC",
            ),
            (
                "itm-uluwatu-cliff",
                "fld-bali-beach",
                "Uluwatu_Cliff.png",
                "photo",
                "image/png",
                _make_sample_png((14, 165, 233), (16, 185, 129)),
                "u-alya",
                "Alya K.",
                1,
                0,
                "Bali 2026",
                "RAW",
            ),
            (
                "itm-borobudur-dawn",
                "fld-liburan-bali",
                "Borobudur_Dawn.png",
                "photo",
                "image/png",
                _make_sample_png((99, 102, 241), (245, 158, 11)),
                "u-budi",
                "Budi Prakoso",
                1,
                0,
                "Yogyakarta",
                "12 MP",
            ),
            (
                "itm-makan-malam",
                "fld-liburan-bali",
                "Makan_Malam_Keluarga.png",
                "photo",
                "image/png",
                _make_sample_png((236, 72, 153), (139, 92, 246)),
                "u-siti",
                "Sari Prakoso",
                1,
                0,
                "Family Dinners",
                "HDR",
            ),
            (
                "itm-kk-prakoso",
                "fld-dokumen-pajak",
                "KK_Prakoso_2026.pdf",
                "doc",
                "application/pdf",
                _make_sample_pdf("Kartu Keluarga Prakoso 2026 - Verified"),
                "u-budi",
                "Budi Prakoso",
                1,
                0,
                "",
                "PDF",
            ),
            (
                "itm-old-receipt",
                None,
                "Old_Receipt_2024.pdf",
                "doc",
                "application/pdf",
                _make_sample_pdf("Archived Receipt 2024"),
                "u-budi",
                "Budi Prakoso",
                0,
                1,
                "",
                "PDF",
            ),
        ]

        parent_paths = {f[0]: f[3] for f in folders}
        for iid, pid, name, itype, mime, raw_bytes, uid, uname, is_shared, is_trashed, album, badge in sample_files:
            if is_trashed:
                rel_path = f".trash/{name}"
            elif pid and pid in parent_paths:
                rel_path = f"{parent_paths[pid]}/{name}"
            else:
                rel_path = f"users/family/{name}"
            target = resolve_safe_path(storage_root, rel_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw_bytes)
            digest = hashlib.sha256(raw_bytes).hexdigest()
            conn.execute(
                """
                INSERT INTO drive_items (
                    item_id, parent_id, name, item_type, mime_type, rel_path,
                    size_bytes, sha256, owner_user_id, owner_name, node_id,
                    is_shared, is_starred, is_trashed, trashed_at, album_name, media_badge,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)
                """,
                (
                    iid,
                    pid,
                    name,
                    itype,
                    mime,
                    rel_path,
                    len(raw_bytes),
                    digest,
                    uid,
                    uname,
                    hub_device_id,
                    is_shared,
                    is_trashed,
                    now if is_trashed else None,
                    album,
                    badge,
                    now,
                    now,
                ),
            )

        # Permissions for shared folders
        perms = [
            ("fld-dokumen-pajak", "u-budi", "owner"),
            ("fld-dokumen-pajak", "u-siti", "editor"),
            ("fld-dokumen-pajak", "u-rafi", "viewer"),
            ("fld-liburan-bali", "u-budi", "owner"),
            ("fld-liburan-bali", "u-alya", "editor"),
            ("fld-liburan-bali", "u-siti", "editor"),
            ("fld-liburan-bali", "u-rafi", "viewer"),
            ("fld-tugas-rafi", "u-budi", "owner"),
            ("fld-tugas-rafi", "u-rafi", "editor"),
        ]
        conn.executemany(
            "INSERT INTO shared_permissions (folder_id, user_id, permission) VALUES (?, ?, ?)",
            perms,
        )


def move_file_safely(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
