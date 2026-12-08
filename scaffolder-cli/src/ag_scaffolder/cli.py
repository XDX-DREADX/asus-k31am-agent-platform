"""
CLI Entrypoints untuk `ag-pack` dan `ag-unpack` (Windows 11 & Debian 12 Linux).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .contract import IntegrityHaltError, ScaffolderError, SecurityViolationError
from .packer import pack_project
from .unpacker import unpack_project


def build_pack_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ag-pack",
        description="Kemas proyek + konteks Antigravity ke .agpack.zip terverifikasi sesuai shared/contract.yaml.",
    )
    parser.add_argument(
        "workspace",
        nargs="?",
        default=".",
        help="Path direktori root proyek yang akan dikemas (default: direktori saat ini).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Path file output .agpack.zip.",
    )
    parser.add_argument(
        "--gemini-home",
        type=Path,
        default=None,
        help="Override lokasi ~/.gemini sumber.",
    )
    parser.add_argument(
        "--conversation-id",
        default=None,
        help="ID percakapan Antigravity spesifik di brain/<conversationId>/ yang ingin disertakan.",
    )
    parser.add_argument("--job-id", default=None, help="ID job untuk dicatat pada ag-manifest.json.")
    parser.add_argument("--project-name", default=None, help="Override slug nama proyek.")
    parser.add_argument(
        "--prompt",
        default="Execute project task according to Antigravity context.",
        help="Instruksi utama task pada ag-manifest.json.",
    )
    parser.add_argument(
        "--no-plan-approval",
        action="store_true",
        help="Set require_plan_approval=false pada ag-manifest.json.",
    )
    parser.add_argument(
        "--ux-design",
        action="store_true",
        help="Aktifkan fase UX_DESIGNING pada ag-manifest.json.",
    )
    parser.add_argument(
        "--stitch-dir",
        default=None,
        help="Path relatif referensi desain Stitch terhadap {{WORKSPACE_ROOT}}.",
    )
    parser.add_argument(
        "--stack",
        choices=["auto", "nodejs", "python", "flutter"],
        default=None,
        help="Override deteksi otomatis stack.",
    )
    parser.add_argument(
        "--package-manager",
        choices=["auto", "npm", "pnpm", "pip", "uv", "dart", "flutter"],
        default=None,
        help="Override deteksi otomatis package manager.",
    )
    parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        help="Pola tambahan untuk diabaikan selain .scaffoldignore default (dapat diulang).",
    )
    parser.add_argument(
        "--dest-dir",
        type=Path,
        default=None,
        help="Salin paket hasil (.agpack.zip + .sha256) ke direktori node/inbox lokal.",
    )
    parser.add_argument(
        "--hub-url",
        default=None,
        help="Kirim paket ke endpoint Control Plane Hub (contoh: http://100.64.0.1:8765).",
    )
    parser.add_argument(
        "--bearer-token",
        default=None,
        help="Bearer Token autentikasi Hub API (default membaca AG_DEVICE_BEARER_TOKEN).",
    )
    parser.add_argument(
        "--target-device-id",
        default=None,
        help="ID node eksekutor tujuan (HUB_AGENT / LAPTOP_AGENT) saat mengirim ke Hub.",
    )
    return parser


def build_unpack_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ag-unpack",
        description="Verifikasi, ekstrak anti-Zip-Slip, remap path, inject konteks, & auto-hydrate .agpack.zip.",
    )
    parser.add_argument(
        "archive",
        type=Path,
        help="Path file lokal .agpack.zip yang akan diverifikasi & diekstrak.",
    )
    parser.add_argument(
        "target_dir",
        type=Path,
        help="Direktori tujuan ekstraksi workspace proyek.",
    )
    parser.add_argument(
        "--gemini-home",
        type=Path,
        default=None,
        help="Override lokasi ~/.gemini tujuan untuk injeksi brain/ & conversations/.",
    )
    parser.add_argument(
        "--expected-sha256",
        default=None,
        help="Hex digest SHA-256 yang diharapkan (default: baca dari <archive>.sha256).",
    )
    parser.add_argument(
        "--sha256-file",
        type=Path,
        default=None,
        help="Path eksplisit ke file .sha256.",
    )
    parser.add_argument(
        "--source-url",
        default=None,
        help="URL sumber artifact di Hub untuk diunduh ulang otomatis saat retry integritas.",
    )
    parser.add_argument(
        "--upstream-file",
        type=Path,
        default=None,
        help="Path sumber arsip upstream untuk ditarik ulang otomatis saat retry integritas.",
    )
    parser.add_argument("--job-id", default=None, help="ID job terkait (untuk pelaporan FAILED_INTEGRITY_HALT).")
    parser.add_argument("--device-id", default=None, help="ID perangkat saat ini untuk alert ntfy.sh.")
    parser.add_argument("--hub-url", default=None, help="URL Hub API untuk pelaporan state job.")
    parser.add_argument("--bearer-token", default=None, help="Bearer Token autentikasi Hub API.")
    parser.add_argument(
        "--sqlite-db",
        type=Path,
        default=None,
        help="Path SQLite DB Hub lokal (/srv/ag/ssd-state/hub.db) bila berjalan pada HUB_AGENT.",
    )
    parser.add_argument("--ntfy-topic", default=None, help="Override topik acak ntfy.sh (>=24 karakter).")
    parser.add_argument("--ntfy-server", default=None, help="Override URL server ntfy.sh.")
    parser.add_argument(
        "--skip-hydration",
        action="store_true",
        help="Lewati eksekusi instalasi dependensi otomatis setelah unpack.",
    )
    parser.add_argument(
        "--pkg-cache-root",
        type=Path,
        default=None,
        help="Override direktori cache paket lokal (default: /srv/ag/workspaces/pkg-cache).",
    )
    parser.add_argument(
        "--reset-vscdb",
        action="store_true",
        help="Reset key cache state.vscdb Antigravity di Windows 11 (membuat backup otomatis).",
    )
    parser.add_argument(
        "--vscdb-path",
        type=Path,
        default=None,
        help="Path eksplisit ke file state.vscdb Windows 11.",
    )
    parser.add_argument(
        "--vscdb-key",
        action="append",
        default=None,
        help="Key atau pola SQL LIKE spesifik di ItemTable state.vscdb yang akan di-reset.",
    )
    return parser


def main_pack(argv: Sequence[str] | None = None) -> int:
    parser = build_pack_parser()
    args = parser.parse_args(argv)
    try:
        res = pack_project(
            workspace_root=Path(args.workspace),
            output_archive=args.output,
            gemini_home=args.gemini_home,
            conversation_id=args.conversation_id,
            job_id=args.job_id,
            project_name=args.project_name,
            prompt=args.prompt,
            require_plan_approval=not args.no_plan_approval,
            ux_design_enabled=args.ux_design,
            stitch_reference_dir=args.stitch_dir,
            override_stack=args.stack,
            override_pm=args.package_manager,
            extra_ignore_patterns=args.ignore,
            dest_dir=args.dest_dir,
            hub_url=args.hub_url,
            bearer_token=args.bearer_token,
            target_device_id=args.target_device_id,
        )
        print(json.dumps(res.to_dict(), indent=2))
        return 0
    except SecurityViolationError as exc:
        print(f"[ag-pack][SECURITY_VIOLATION] {exc}", file=sys.stderr)
        return 2
    except ScaffolderError as exc:
        print(f"[ag-pack][ERROR] {exc}", file=sys.stderr)
        return 1


def main_unpack(argv: Sequence[str] | None = None) -> int:
    parser = build_unpack_parser()
    args = parser.parse_args(argv)
    try:
        res = unpack_project(
            archive_path=args.archive,
            target_dir=args.target_dir,
            gemini_home=args.gemini_home,
            expected_sha256=args.expected_sha256,
            sha256_file=args.sha256_file,
            source_url=args.source_url,
            upstream_file=args.upstream_file,
            job_id=args.job_id,
            device_id=args.device_id,
            hub_url=args.hub_url,
            bearer_token=args.bearer_token,
            sqlite_db_path=args.sqlite_db,
            ntfy_topic=args.ntfy_topic,
            ntfy_server=args.ntfy_server,
            skip_hydration=args.skip_hydration,
            pkg_cache_root=args.pkg_cache_root,
            reset_vscdb=args.reset_vscdb,
            vscdb_path=args.vscdb_path,
            vscdb_keys=args.vscdb_key,
        )
        print(json.dumps(res.to_dict(), indent=2))
        return 0
    except (IntegrityHaltError, SecurityViolationError) as exc:
        print(f"[ag-unpack][FAILED_INTEGRITY_HALT] {exc}", file=sys.stderr)
        return 2
    except ScaffolderError as exc:
        print(f"[ag-unpack][ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main_pack())
