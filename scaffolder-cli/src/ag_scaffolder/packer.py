"""
Orkestrator `ag-pack`:
- Menyaring file proyek menggunakan `.scaffoldignore` default + custom.
- Menarik full context Antigravity (`brain/<conversationId>/`, `conversations/`, `mcp_config.json`)
  dengan SQLite WAL checkpoint (`PRAGMA wal_checkpoint(TRUNCATE);`).
- Menormalisasi path absolut ke `{{WORKSPACE_ROOT}}` & `{{GEMINI_HOME}}`.
- Mendeteksi stack proyek (`nodejs`, `python`, `flutter`).
- Mengompres ke `.agpack.zip`, menguji integritas (`zip -T`), menulis `.sha256`,
  dan mengirim ke Hub / target node.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import socket
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from .archive import create_agpack_zip, verify_zip_integrity, write_sha256_sidecar
from .context import collect_antigravity_context, default_gemini_home
from .contract import (
    CONTEXT_ARCHIVE_DIR,
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    TOKEN_GEMINI_HOME,
    TOKEN_WORKSPACE_ROOT,
    ScaffolderError,
)
from .ignore import ScaffoldIgnoreMatcher
from .normalizer import normalize_directory_in_place
from .stack import detect_project_stack
from .transport import dispatch_archive_to_target


@dataclass
class PackResult:
    archive_path: str
    sha256_path: str
    archive_sha256: str
    file_count: int
    stack_name: str
    package_manager: str
    normalized_files: list[str]
    checkpointed_sqlite_dbs: list[str]
    dispatch_info: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _compute_staging_tree_digest(staging_dir: Path) -> str:
    hasher = hashlib.sha256()
    for file_path in sorted(staging_dir.rglob("*")):
        if not file_path.is_file() or file_path.is_symlink():
            continue
        if file_path.name == MANIFEST_FILENAME and file_path.parent == staging_dir:
            continue
        rel = file_path.relative_to(staging_dir).as_posix()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        with open(file_path, "rb") as fp:
            while chunk := fp.read(262144):
                hasher.update(chunk)
    return hasher.hexdigest()


def _copy_filtered_workspace(
    workspace_root: Path,
    staging_dir: Path,
    matcher: ScaffoldIgnoreMatcher,
    output_archive_resolved: Path,
) -> int:
    copied = 0
    for root_str, dirs, files in os.walk(workspace_root, topdown=True, followlinks=False):
        current_root = Path(root_str)
        rel_root = (
            ""
            if current_root == workspace_root
            else current_root.relative_to(workspace_root).as_posix()
        )

        # Prune direktori yang diabaikan secara in-place agar tidak menelusuri node_modules/.venv
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            dir_full = current_root / d
            if dir_full.is_symlink():
                continue
            rel_dir = f"{rel_root}/{d}" if rel_root else d
            if not matcher.is_ignored(rel_dir, is_dir=True):
                kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fname in sorted(files):
            src_file = current_root / fname
            if src_file.is_symlink():
                continue
            if src_file.resolve() == output_archive_resolved:
                continue
            rel_file = f"{rel_root}/{fname}" if rel_root else fname
            # Abaikan manifest lama jika ada; akan diregenerasi sesuai kontrak terbaru
            if rel_file == MANIFEST_FILENAME:
                continue
            if matcher.is_ignored(rel_file, is_dir=False):
                continue

            dst_file = staging_dir / rel_file
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            copied += 1

    return copied


def pack_project(
    workspace_root: Path,
    output_archive: Path | None = None,
    gemini_home: Path | None = None,
    conversation_id: str | None = None,
    job_id: str | None = None,
    project_name: str | None = None,
    prompt: str = "Execute project task according to Antigravity context.",
    require_plan_approval: bool = True,
    ux_design_enabled: bool = False,
    stitch_reference_dir: str | None = None,
    override_stack: str | None = None,
    override_pm: str | None = None,
    extra_ignore_patterns: Iterable[str] = (),
    source_device_id: str | None = None,
    dest_dir: Path | None = None,
    hub_url: str | None = None,
    bearer_token: str | None = None,
    target_device_id: str | None = None,
    subprocess_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> PackResult:
    """Mengemas proyek beserta full context Antigravity menjadi `.agpack.zip` + `.sha256`."""
    ws_root = workspace_root.expanduser().resolve()
    if not ws_root.is_dir():
        raise ScaffolderError(f"Direktori workspace proyek tidak ditemukan: {ws_root}")

    gh_root = (gemini_home.expanduser().resolve() if gemini_home else default_gemini_home())
    slug = project_name or ws_root.name

    if output_archive is None:
        ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        suffix_id = job_id or ts
        out_zip = (ws_root.parent / f"{slug}-{suffix_id}.agpack.zip").resolve()
    else:
        raw_out = output_archive.expanduser().resolve()
        if not raw_out.name.endswith(".agpack.zip"):
            if raw_out.suffix == ".zip":
                out_zip = raw_out.with_name(raw_out.stem + ".agpack.zip")
            else:
                out_zip = Path(f"{raw_out}.agpack.zip")
        else:
            out_zip = raw_out

    detected_stack = detect_project_stack(
        workspace_root=ws_root,
        override_stack=override_stack,
        override_pm=override_pm,
        allow_auto_fallback=True,
    )
    matcher = ScaffoldIgnoreMatcher.from_workspace(ws_root, extra_patterns=extra_ignore_patterns)

    with tempfile.TemporaryDirectory(prefix="ag-pack-stage-") as tmp_dir_str:
        staging_dir = Path(tmp_dir_str)

        # 1. Salin file proyek dengan filter .scaffoldignore
        _copy_filtered_workspace(
            workspace_root=ws_root,
            staging_dir=staging_dir,
            matcher=matcher,
            output_archive_resolved=out_zip,
        )

        # 2. Tarik konteks Antigravity + wajib PRAGMA wal_checkpoint(TRUNCATE)
        ctx_meta = collect_antigravity_context(
            gemini_home=gh_root,
            staging_context_dir=staging_dir / CONTEXT_ARCHIVE_DIR,
            conversation_id=conversation_id,
        )

        # 3. Normalisasi seluruh path absolut ke {{WORKSPACE_ROOT}} dan {{GEMINI_HOME}}
        normalized_rel_files = normalize_directory_in_place(
            staging_dir=staging_dir,
            source_workspace_root=ws_root,
            source_gemini_home=gh_root,
        )

        # 4. Susun ag-manifest.json sesuai shared/contract.yaml
        tree_sha256 = _compute_staging_tree_digest(staging_dir)
        staged_file_count = sum(
            1 for p in staging_dir.rglob("*") if p.is_file() and not p.is_symlink()
        ) + 1  # termasuk ag-manifest.json

        device_id = (
            source_device_id
            or os.environ.get("AG_DEVICE_ID")
            or socket.gethostname()
        )
        manifest_data: dict[str, Any] = {
            "manifest_version": MANIFEST_VERSION,
            "project_name": slug,
            "job_id": job_id,
            "source_device_id": device_id,
            "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "stack": {
                "name": detected_stack.name,
                "package_manager": detected_stack.package_manager,
                "runtime_version": detected_stack.runtime_version,
            },
            "paths": {
                "workspace_root": TOKEN_WORKSPACE_ROOT,
                "gemini_home": TOKEN_GEMINI_HOME,
                "config_files_normalized": [
                    p for p in normalized_rel_files if not p.startswith(f"{CONTEXT_ARCHIVE_DIR}/")
                ],
                "context_files_normalized": [
                    p for p in normalized_rel_files if p.startswith(f"{CONTEXT_ARCHIVE_DIR}/")
                ],
            },
            "ux_design": {
                "enabled": bool(ux_design_enabled),
                "stitch_reference_dir": stitch_reference_dir,
            },
            "task": {
                "prompt": prompt,
                "require_plan_approval": bool(require_plan_approval),
                "commands": detected_stack.commands,
            },
            "exclude_patterns": matcher.export_patterns(),
            "integrity": {
                "algorithm": "sha256",
                "archive_sha256": tree_sha256,
                "file_count": staged_file_count,
            },
            "antigravity_context": ctx_meta,
        }

        (staging_dir / MANIFEST_FILENAME).write_text(
            json.dumps(manifest_data, indent=2),
            encoding="utf-8",
            newline="\n",
        )

        # 5. Kompres ke .agpack.zip
        total_packed = create_agpack_zip(staging_dir=staging_dir, output_zip_path=out_zip)

    # 6. Jalankan uji integritas arsip (`zip -T` + CRC stream check) & tulis .sha256
    verify_zip_integrity(out_zip, runner=subprocess_runner)
    sidecar_path, archive_sha256 = write_sha256_sidecar(out_zip)

    # Sertakan SHA-256 final arsip pada salinan metadata dispatch ke Hub
    dispatch_manifest = dict(manifest_data)
    dispatch_manifest["integrity"] = {
        **manifest_data["integrity"],
        "archive_sha256": archive_sha256,
        "content_tree_sha256": tree_sha256,
    }

    # 7. Kirim ke Hub / node tujuan bila dikonfigurasi
    dispatch_info = dispatch_archive_to_target(
        archive_path=out_zip,
        sha256_sidecar_path=sidecar_path,
        manifest_data=dispatch_manifest,
        dest_dir=dest_dir.expanduser().resolve() if dest_dir else None,
        hub_url=hub_url,
        bearer_token=bearer_token,
        target_device_id=target_device_id,
        http_opener=http_opener,
    )

    checkpointed_list = list(ctx_meta.get("checkpointed_sqlite_dbs", []))  # type: ignore[arg-type]
    return PackResult(
        archive_path=str(out_zip),
        sha256_path=str(sidecar_path),
        archive_sha256=archive_sha256,
        file_count=total_packed,
        stack_name=detected_stack.name,
        package_manager=detected_stack.package_manager,
        normalized_files=normalized_rel_files,
        checkpointed_sqlite_dbs=checkpointed_list,
        dispatch_info=dispatch_info,
    )
