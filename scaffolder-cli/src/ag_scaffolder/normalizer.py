"""
Mesin Normalisasi & Remapping Path Lintas-OS (Windows 11 <-> Debian 12 Linux).

Mengonversi path absolut mesin sumber ke token kontrak:
  - {{WORKSPACE_ROOT}}
  - {{GEMINI_HOME}}
dan melakukan path remapping balik ke lokasi absolut mesin tujuan saat unpack,
dengan menjaga keabsahan escaping pada file JSON/JSONL.
"""

from __future__ import annotations

from pathlib import Path

from .contract import (
    MANIFEST_FILENAME,
    TOKEN_GEMINI_HOME,
    TOKEN_WORKSPACE_ROOT,
)

# Ekstensi teks konfigurasi/metadata yang dipindai untuk normalisasi path
NORMALIZABLE_TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".json",
        ".jsonl",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".md",
        ".txt",
        ".properties",
        ".code-workspace",
        ".xml",
    }
)

JSON_ESCAPED_EXTENSIONS: frozenset[str] = frozenset({".json", ".jsonl", ".code-workspace"})

MAX_NORMALIZABLE_FILE_BYTES = 8 * 1024 * 1024  # 8 MB batas aman file teks konfigurasi
SQLITE_MAGIC_HEADER = b"SQLite format 3\x00"


def is_candidate_text_file(file_path: Path) -> bool:
    """Memastikan hanya file teks konfigurasi non-biner & bukan DB SQLite yang dinormalisasi."""
    if not file_path.is_file() or file_path.is_symlink():
        return False
    try:
        size = file_path.stat().st_size
    except OSError:
        return False

    if size == 0 or size > MAX_NORMALIZABLE_FILE_BYTES:
        return False

    suffix = file_path.suffix.lower()
    if suffix not in NORMALIZABLE_TEXT_EXTENSIONS and file_path.name != MANIFEST_FILENAME:
        return False

    try:
        with open(file_path, "rb") as fp:
            head = fp.read(512)
    except OSError:
        return False

    if head.startswith(SQLITE_MAGIC_HEADER) or b"\x00" in head:
        return False
    return True


def _path_variants_for_matching(target_path: Path) -> list[str]:
    """
    Menghasilkan varian representasi string path (JSON-escaped backslash,
    raw backslash Windows, forward-slash POSIX, baik canonical resolve() maupun input)
    dari terpanjang ke terpendek.
    """
    candidates: set[str] = set()
    for base_str in {str(target_path.resolve()).rstrip("/\\"), str(target_path).rstrip("/\\")}:
        if not base_str or base_str == ".":
            continue
        posix_str = base_str.replace("\\", "/")
        win_str = base_str.replace("/", "\\")
        candidates.add(base_str)
        candidates.add(posix_str)
        if "\\" in win_str or ":" in win_str:
            candidates.add(win_str)
            candidates.add(win_str.replace("\\", "\\\\"))

    return sorted((c for c in candidates if c), key=len, reverse=True)


def normalize_text_content(
    content: str,
    workspace_root: Path,
    gemini_home: Path,
) -> str:
    """Mengganti kemunculan path absolut workspace_root dan gemini_home dengan token kontrak."""
    pairs: list[tuple[str, str]] = []
    for variant in _path_variants_for_matching(workspace_root):
        pairs.append((variant, TOKEN_WORKSPACE_ROOT))
    for variant in _path_variants_for_matching(gemini_home):
        pairs.append((variant, TOKEN_GEMINI_HOME))

    # Urutkan berdasarkan panjang varian string menurun agar subpath lebih spesifik diganti dulu
    pairs.sort(key=lambda item: len(item[0]), reverse=True)

    updated = content
    for needle, token in pairs:
        if needle in updated:
            updated = updated.replace(needle, token)

    # Rapikan separator backslash langsung setelah token agar konsisten POSIX di dalam arsip
    updated = updated.replace(f"{TOKEN_WORKSPACE_ROOT}\\\\", f"{TOKEN_WORKSPACE_ROOT}/")
    updated = updated.replace(f"{TOKEN_WORKSPACE_ROOT}\\", f"{TOKEN_WORKSPACE_ROOT}/")
    updated = updated.replace(f"{TOKEN_GEMINI_HOME}\\\\", f"{TOKEN_GEMINI_HOME}/")
    updated = updated.replace(f"{TOKEN_GEMINI_HOME}\\", f"{TOKEN_GEMINI_HOME}/")
    return updated


def remap_text_content(
    content: str,
    target_workspace_root: Path,
    target_gemini_home: Path,
    is_json_like: bool = False,
) -> str:
    """
    Me-resolve token {{WORKSPACE_ROOT}} dan {{GEMINI_HOME}} kembali ke path
    absolut mesin target saat `ag-unpack`.
    Menggunakan POSIX forward-slash pada subpath setelah token atau JSON-safe escaping
    agar file JSON di Windows 11 tidak pernah mengalami `Invalid \\escape`.
    """
    if TOKEN_WORKSPACE_ROOT not in content and TOKEN_GEMINI_HOME not in content:
        return content

    ws_resolved = str(target_workspace_root.resolve()).rstrip("/\\")
    gh_resolved = str(target_gemini_home.resolve()).rstrip("/\\")

    if is_json_like:
        # Forward-slash valid di Windows 11 maupun Debian Linux dan 100% aman di JSON
        ws_rep = ws_resolved.replace("\\", "/")
        gh_rep = gh_resolved.replace("\\", "/")
    else:
        ws_rep = ws_resolved
        gh_rep = gh_resolved

    return content.replace(TOKEN_WORKSPACE_ROOT, ws_rep).replace(TOKEN_GEMINI_HOME, gh_rep)


def normalize_directory_in_place(
    staging_dir: Path,
    source_workspace_root: Path,
    source_gemini_home: Path,
) -> list[str]:
    """
    Menormalisasi seluruh file teks kandidat di dalam `staging_dir` secara in-place.
    Mengembalikan daftar path relatif POSIX file yang termodifikasi.
    """
    modified_rel_paths: list[str] = []

    for file_path in sorted(staging_dir.rglob("*")):
        if not is_candidate_text_file(file_path):
            continue
        try:
            raw_text = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        normalized = normalize_text_content(
            raw_text,
            workspace_root=source_workspace_root,
            gemini_home=source_gemini_home,
        )
        if normalized != raw_text:
            file_path.write_text(normalized, encoding="utf-8", newline="\n")
            rel_posix = file_path.relative_to(staging_dir).as_posix()
            modified_rel_paths.append(rel_posix)

    return modified_rel_paths


def remap_directory_in_place(
    root_dir: Path,
    target_workspace_root: Path,
    target_gemini_home: Path,
) -> list[str]:
    """
    Melakukan path remapping ({{WORKSPACE_ROOT}} & {{GEMINI_HOME}} -> path lokal target)
    pada seluruh file teks kandidat di dalam `root_dir`.
    """
    remapped_rel_paths: list[str] = []

    for file_path in sorted(root_dir.rglob("*")):
        if not is_candidate_text_file(file_path):
            continue
        try:
            raw_text = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        is_json_like = (
            file_path.suffix.lower() in JSON_ESCAPED_EXTENSIONS
            or file_path.name == MANIFEST_FILENAME
        )
        remapped = remap_text_content(
            raw_text,
            target_workspace_root=target_workspace_root,
            target_gemini_home=target_gemini_home,
            is_json_like=is_json_like,
        )
        if remapped != raw_text:
            file_path.write_text(remapped, encoding="utf-8")
            remapped_rel_paths.append(file_path.relative_to(root_dir).as_posix())

    return remapped_rel_paths
