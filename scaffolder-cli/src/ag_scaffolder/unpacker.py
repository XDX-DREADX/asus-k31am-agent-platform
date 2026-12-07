"""
Orkestrator `ag-unpack`:
- Memverifikasi `sha256sum` dan `zip -T`. Bila gagal, menghapus file korup dan
  melakukan auto-retry maksimal 3x dengan jeda berturut-turut 5s, 15s, 45s.
  Bila gagal pada retry ke-3, mengeset state `FAILED_INTEGRITY_HALT` dan mengirim
  alert aman `ntfy.sh`.
- Menerapkan perlindungan **Zip Slip** sebelum satu byte pun diekstrak ke disk.
- Melakukan path remapping (`{{WORKSPACE_ROOT}}` & `{{GEMINI_HOME}}`), menginjeksi
  ulang `brain/` & `conversations/` (+ opsi reset key `state.vscdb` di Windows 11
  dengan backup otomatis), serta menjalankan auto-hydration dari cache lokal.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from .archive import (
    parse_sha256_text,
    safe_extract_zip,
    verify_sha256,
    verify_zip_integrity,
)
from .context import (
    default_gemini_home,
    default_win11_vscdb_path,
    inject_antigravity_context,
    reset_win11_vscdb_keys,
)
from .contract import (
    CONTEXT_ARCHIVE_DIR,
    MANIFEST_FILENAME,
    UNPACK_RETRY_DELAYS_SECONDS,
    ArchiveVerificationError,
    IntegrityHaltError,
    ScaffolderError,
    ZipSlipError,
)
from .normalizer import remap_directory_in_place
from .stack import detect_project_stack, run_auto_hydration
from .transport import (
    download_or_copy_archive,
    report_job_integrity_halt,
    send_ntfy_integrity_alert,
)


@dataclass
class UnpackResult:
    target_dir: str
    verified_sha256: str
    retry_attempts_used: int
    extracted_files_count: int
    remapped_files: list[str]
    injected_context_files: list[str]
    vscdb_reset_info: dict[str, Any] | None
    hydration_command: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve_expected_sha256(
    archive_path: Path,
    expected_sha256: str | None,
    sha256_file: Path | None,
    upstream_file: Path | None,
) -> str:
    if expected_sha256:
        return parse_sha256_text(expected_sha256)

    candidates: list[Path] = []
    if sha256_file is not None:
        candidates.append(sha256_file)
    candidates.append(Path(f"{archive_path}.sha256"))
    if upstream_file is not None:
        candidates.append(Path(f"{upstream_file}.sha256"))

    for sidecar in candidates:
        if sidecar.is_file():
            return parse_sha256_text(sidecar.read_text(encoding="utf-8"))

    raise ArchiveVerificationError(
        f"Checksum referensi (.sha256 atau --expected-sha256) tidak ditemukan untuk '{archive_path.name}'."
    )


def unpack_project(
    archive_path: Path,
    target_dir: Path,
    gemini_home: Path | None = None,
    expected_sha256: str | None = None,
    sha256_file: Path | None = None,
    source_url: str | None = None,
    upstream_file: Path | None = None,
    fetcher: Callable[[Path], None] | None = None,
    job_id: str | None = None,
    device_id: str | None = None,
    hub_url: str | None = None,
    bearer_token: str | None = None,
    sqlite_db_path: Path | None = None,
    ntfy_topic: str | None = None,
    ntfy_server: str | None = None,
    skip_hydration: bool = False,
    pkg_cache_root: Path | None = None,
    reset_vscdb: bool = False,
    vscdb_path: Path | None = None,
    vscdb_keys: Iterable[str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    subprocess_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> UnpackResult:
    """
    Membongkar `.agpack.zip` dengan verifikasi berlapis, retry otomatis 3x (5s, 15s, 45s),
    proteksi Zip Slip, remapping path, injeksi konteks Antigravity, dan auto-hydration.
    """
    local_archive = archive_path.expanduser().resolve()
    dest_root = target_dir.expanduser().resolve()
    gh_root = gemini_home.expanduser().resolve() if gemini_home else default_gemini_home()
    resolved_upstream = upstream_file.expanduser().resolve() if upstream_file else None

    def _pull_archive(dst: Path) -> None:
        if fetcher is not None:
            fetcher(dst)
        elif source_url or resolved_upstream is not None:
            download_or_copy_archive(
                destination_archive=dst,
                source_url=source_url,
                upstream_file=resolved_upstream,
                bearer_token=bearer_token,
                http_opener=http_opener,
            )

    # Tarik arsip awal apabila belum tersedia secara lokal namun sumber telah dispesifikasikan
    if not local_archive.is_file() and (
        fetcher is not None or source_url is not None or resolved_upstream is not None
    ):
        try:
            _pull_archive(local_archive)
        except ScaffolderError:
            pass  # Akan masuk ke mekanisme verifikasi & retry standar di bawah

    verified_digest = ""
    retries_used = 0
    last_error_msg = ""
    max_retries = len(UNPACK_RETRY_DELAYS_SECONDS)  # 3 retries (5s, 15s, 45s)

    for attempt in range(max_retries + 1):
        try:
            if not local_archive.is_file():
                raise ArchiveVerificationError(f"File arsip tidak ditemukan: {local_archive}")

            ref_sha = _resolve_expected_sha256(
                archive_path=local_archive,
                expected_sha256=expected_sha256,
                sha256_file=sha256_file.expanduser().resolve() if sha256_file else None,
                upstream_file=resolved_upstream,
            )
            verified_digest = verify_sha256(
                archive_path=local_archive,
                expected_sha256=ref_sha,
                runner=subprocess_runner,
            )
            verify_zip_integrity(
                archive_path=local_archive,
                runner=subprocess_runner,
            )
            break
        except (ArchiveVerificationError, ScaffolderError) as exc:
            last_error_msg = str(exc)
            # Wajib hapus file korup sebelum retry atau halt
            local_archive.unlink(missing_ok=True)

            if attempt < max_retries:
                delay_sec = UNPACK_RETRY_DELAYS_SECONDS[attempt]
                retries_used = attempt + 1
                sleep_fn(delay_sec)
                try:
                    _pull_archive(local_archive)
                except ScaffolderError as fetch_exc:
                    last_error_msg = f"{last_error_msg} | re-fetch gagal: {fetch_exc}"
                continue

            # Kegagalan pada retry ke-3 -> set FAILED_INTEGRITY_HALT & kirim alert ntfy.sh
            report_job_integrity_halt(
                reason=last_error_msg,
                job_id=job_id,
                hub_url=hub_url,
                bearer_token=bearer_token,
                sqlite_db_path=sqlite_db_path,
                http_opener=http_opener,
            )
            send_ntfy_integrity_alert(
                job_id=job_id,
                device_id=device_id,
                ntfy_topic=ntfy_topic,
                ntfy_server=ntfy_server,
                http_opener=http_opener,
            )
            raise IntegrityHaltError(
                f"Verifikasi arsip gagal setelah {max_retries}x retry (5s, 15s, 45s): {last_error_msg}",
                job_id=job_id,
            ) from exc

    # 2. Ekstraksi dengan perlindungan keras terhadap Zip Slip
    try:
        extracted_files = safe_extract_zip(archive_path=local_archive, target_dir=dest_root)
    except ZipSlipError as exc:
        report_job_integrity_halt(
            reason=f"Zip Slip security violation: {exc}",
            job_id=job_id,
            hub_url=hub_url,
            bearer_token=bearer_token,
            sqlite_db_path=sqlite_db_path,
            http_opener=http_opener,
        )
        send_ntfy_integrity_alert(
            job_id=job_id,
            device_id=device_id,
            ntfy_topic=ntfy_topic,
            ntfy_server=ntfy_server,
            http_opener=http_opener,
        )
        raise

    # 3. Inject ulang brain/, conversations/, & mcp_config.json ke Gemini Home target
    injected_ctx_files = inject_antigravity_context(
        extracted_workspace_dir=dest_root,
        context_subdir_name=CONTEXT_ARCHIVE_DIR,
        target_workspace_root=dest_root,
        target_gemini_home=gh_root,
    )

    # 4. Path remapping pada workspace proyek ({{WORKSPACE_ROOT}} & {{GEMINI_HOME}})
    remapped_project_files = remap_directory_in_place(
        root_dir=dest_root,
        target_workspace_root=dest_root,
        target_gemini_home=gh_root,
    )

    # 5. Opsi reset key state.vscdb di Windows 11 dengan backup otomatis
    vscdb_info: dict[str, Any] | None = None
    if reset_vscdb:
        resolved_vscdb = (
            vscdb_path.expanduser().resolve() if vscdb_path else default_win11_vscdb_path()
        )
        if resolved_vscdb is None:
            raise ScaffolderError(
                "Tidak dapat menemukan lokasi default state.vscdb; berikan --vscdb-path secara eksplisit."
            )
        vscdb_info = reset_win11_vscdb_keys(
            vscdb_path=resolved_vscdb,
            keys_to_reset=vscdb_keys,
        )

    # 6. Auto-hydration dependensi dari cache lokal
    hydration_cmd: list[str] = []
    if not skip_hydration:
        manifest_file = dest_root / MANIFEST_FILENAME
        stack_name: str | None = None
        package_manager: str | None = None
        if manifest_file.is_file():
            try:
                manifest_obj = json.loads(manifest_file.read_text(encoding="utf-8"))
                stack_section = manifest_obj.get("stack", {})
                stack_name = stack_section.get("name")
                package_manager = stack_section.get("package_manager")
            except (OSError, json.JSONDecodeError):
                pass

        if not stack_name or not package_manager:
            detected = detect_project_stack(dest_root)
            stack_name = detected.name
            package_manager = detected.package_manager

        hydration_cmd = run_auto_hydration(
            workspace_root=dest_root,
            stack_name=stack_name,
            package_manager=package_manager,
            pkg_cache_root=pkg_cache_root,
            runner=subprocess_runner,
        )

    return UnpackResult(
        target_dir=str(dest_root),
        verified_sha256=verified_digest,
        retry_attempts_used=retries_used,
        extracted_files_count=len(extracted_files),
        remapped_files=remapped_project_files,
        injected_context_files=injected_ctx_files,
        vscdb_reset_info=vscdb_info,
        hydration_command=hydration_cmd,
    )
