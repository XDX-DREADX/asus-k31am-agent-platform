"""
Pembuatan arsip `.agpack.zip`, verifikasi integritas (`zip -T` & `sha256sum`),
serta ekstraksi aman dengan perlindungan penuh terhadap serangan **Zip Slip**.
Dilarang menggunakan `shell=True` maupun `os.system`.
"""

from __future__ import annotations

import hashlib
import hmac
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable

from .contract import ArchiveVerificationError, ZipSlipError

HASH_CHUNK_BYTES = 1024 * 1024  # 1 MiB


def compute_sha256(file_path: Path) -> str:
    """Menghitung hex digest SHA-256 (64 karakter lowercase) dari sebuah file."""
    if not file_path.is_file():
        raise ArchiveVerificationError(f"File tidak ditemukan untuk perhitungan SHA-256: {file_path}")
    digest = hashlib.sha256()
    with open(file_path, "rb") as fp:
        while chunk := fp.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def write_sha256_sidecar(archive_path: Path, sha256_hex: str | None = None) -> tuple[Path, str]:
    """
    Menulis file `<archive>.sha256` dalam format standar GNU `sha256sum`:
    `<64-hex>  <filename>\\n`
    """
    digest = (sha256_hex or compute_sha256(archive_path)).lower()
    sidecar = Path(f"{archive_path}.sha256")
    sidecar.write_text(f"{digest}  {archive_path.name}\n", encoding="utf-8", newline="\n")
    return sidecar, digest


def parse_sha256_text(raw_text: str) -> str:
    """Mengekstrak 64-hex digest dari isi file `.sha256` atau string hash langsung."""
    token = raw_text.strip().split()[0].lower() if raw_text.strip() else ""
    if len(token) != 64 or any(ch not in "0123456789abcdef" for ch in token):
        raise ArchiveVerificationError(f"Format SHA-256 tidak valid: '{raw_text.strip()[:80]}'")
    return token


def verify_sha256(
    archive_path: Path,
    expected_sha256: str,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str:
    """
    Memverifikasi ulang SHA-256 arsip menggunakan hashlib Python dan (bila tersedia
    di sistem seperti Debian Linux) binary `sha256sum` tanpa shell.
    """
    expected = parse_sha256_text(expected_sha256)
    actual_py = compute_sha256(archive_path).lower()
    if not hmac.compare_digest(actual_py, expected):
        raise ArchiveVerificationError(
            f"SHA-256 tidak cocok (expected={expected[:16]}..., actual={actual_py[:16]}...)."
        )

    sha256sum_bin = shutil.which("sha256sum")
    if sha256sum_bin:
        exec_fn = runner or subprocess.run
        proc = exec_fn(
            [sha256sum_bin, str(archive_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise ArchiveVerificationError(
                f"Eksekusi sha256sum gagal (kode={proc.returncode}): {proc.stderr.strip()}"
            )
        cli_digest = parse_sha256_text(proc.stdout)
        if not hmac.compare_digest(cli_digest, expected):
            raise ArchiveVerificationError(
                f"Verifikasi sha256sum CLI gagal (expected={expected[:16]}..., cli={cli_digest[:16]}...)."
            )

    return actual_py


def verify_zip_integrity(
    archive_path: Path,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> None:
    """
    Menjalankan uji integritas struktur & CRC arsip `.agpack.zip`:
    1. Menjalankan `zip -T <archive>` melalui subprocess (tanpa shell=True) apabila
       utilitas `zip` tersedia di PATH (standar pada Debian 12 Hub/Laptop Agent).
    2. Menjalankan uji stream penuh CRC-32 `zipfile.ZipFile.testzip()` lintas-OS
       (menjamin verifikasi identik pada Windows 11 meskipun `zip.exe` tidak terinstal).
    """
    if not archive_path.is_file() or archive_path.stat().st_size == 0:
        raise ArchiveVerificationError(f"Arsip kosong atau tidak ditemukan: {archive_path}")

    zip_bin = shutil.which("zip")
    if zip_bin or runner is not None:
        exec_fn = runner or subprocess.run
        proc = exec_fn(
            [zip_bin or "zip", "-T", str(archive_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise ArchiveVerificationError(
                f"Uji integritas 'zip -T' gagal (kode={proc.returncode}): {detail}"
            )

    try:
        with zipfile.ZipFile(archive_path, mode="r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                raise ArchiveVerificationError(f"CRC-32 korup pada entri arsip: '{bad_member}'")
    except zipfile.BadZipFile as exc:
        raise ArchiveVerificationError(f"Struktur ZIP rusak / bukan file ZIP valid: {exc}") from exc
    except (EOFError, OSError, zlib_error_types()) as exc:
        raise ArchiveVerificationError(f"Stream kompresi ZIP korup: {exc}") from exc


def zlib_error_types() -> type[BaseException]:
    import zlib

    return zlib.error


def create_agpack_zip(staging_dir: Path, output_zip_path: Path) -> int:
    """
    Mengemas seluruh isi `staging_dir` menjadi `.agpack.zip` dengan separator POSIX.
    Mengembalikan jumlah file yang dikemas.
    """
    output_zip_path.parent.mkdir(parents=True, exist_ok=True)
    file_count = 0

    with zipfile.ZipFile(
        output_zip_path,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
    ) as zf:
        for item in sorted(staging_dir.rglob("*")):
            if item.is_symlink() or not item.is_file():
                continue
            rel_posix = item.relative_to(staging_dir).as_posix()
            zf.write(item, arcname=rel_posix)
            file_count += 1

    return file_count


def validate_member_no_zip_slip(info: zipfile.ZipInfo, target_dir: Path) -> Path:
    """
    Memvalidasi satu entri `ZipInfo` terhadap seluruh vektor serangan **Zip Slip**:
    - Null-byte injection
    - Path absolut POSIX (`/etc/passwd`) atau UNC (`\\\\server\\share`, `//server`)
    - Windows drive letter / NTFS stream (`C:\\...`, `C:/...`, `file:stream`)
    - Traversal relatif (`../`, `..\\`, `a/../../b`)
    - Symlink UNIX di dalam ZIP (`S_IFLNK`) yang dapat mengarahkan tulis keluar folder
    - Escape setelah canonical `.resolve()` terhadap `target_dir.resolve()`
    """
    raw_name = info.filename
    if not raw_name or "\x00" in raw_name:
        raise ZipSlipError(f"Entri ZIP tidak valid atau mengandung null byte: {raw_name!r}")

    if raw_name.startswith(("/", "\\")):
        raise ZipSlipError(f"Zip Slip terdeteksi (path absolut/UNC ditolak): '{raw_name}'")

    if ":" in raw_name:
        raise ZipSlipError(f"Zip Slip terdeteksi (drive letter/colon ditolak): '{raw_name}'")

    normalized = raw_name.replace("\\", "/")
    parts = [seg for seg in normalized.split("/") if seg not in ("", ".")]

    # Cek segmen '..' sebelum maupun sesudah pemecahan slash
    raw_segments = normalized.split("/")
    if ".." in raw_segments or any(seg == ".." for seg in parts):
        raise ZipSlipError(f"Zip Slip terdeteksi (path traversal '../' ditolak): '{raw_name}'")

    # Tolak entri bertipe UNIX symbolic link di dalam ZIP
    unix_mode = (info.external_attr >> 16) & 0xFFFF
    if unix_mode and stat.S_ISLNK(unix_mode):
        raise ZipSlipError(f"Zip Slip terdeteksi (symlink di dalam ZIP ditolak): '{raw_name}'")

    resolved_root = target_dir.resolve()
    if not parts:
        return resolved_root

    candidate_dest = (resolved_root / PurePosixPath(*parts)).resolve()
    if not candidate_dest.is_relative_to(resolved_root):
        raise ZipSlipError(
            f"Zip Slip terdeteksi (target '{candidate_dest}' keluar dari '{resolved_root}'): '{raw_name}'"
        )

    return candidate_dest


def safe_extract_zip(archive_path: Path, target_dir: Path) -> list[str]:
    """
    Mengekstrak arsip `.agpack.zip` dengan pemeriksaan **pre-flight Zip Slip** pada
    SELURUH entri terlebih dahulu; jika ada satu pun entri berbahaya, tidak ada satu
    byte pun yang ditulis ke `target_dir`.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    extracted_paths: list[str] = []

    with zipfile.ZipFile(archive_path, mode="r") as zf:
        extraction_plan: list[tuple[zipfile.ZipInfo, Path]] = []
        for info in zf.infolist():
            dest_path = validate_member_no_zip_slip(info, target_dir)
            extraction_plan.append((info, dest_path))

        for info, dest_path in extraction_plan:
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                dest_path.mkdir(parents=True, exist_ok=True)
                continue

            dest_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, mode="r") as src_fp, open(dest_path, mode="wb") as dst_fp:
                shutil.copyfileobj(src_fp, dst_fp, length=HASH_CHUNK_BYTES)
            extracted_paths.append(dest_path.relative_to(target_dir.resolve()).as_posix())

    return extracted_paths
