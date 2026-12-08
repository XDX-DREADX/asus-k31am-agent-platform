"""
Auto-deteksi stack proyek (Node.js, Python, Flutter) & eksekutor Auto-Hydration
lintas-OS yang aman (tanpa shell=True maupun os.system).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .contract import (
    NODE_PKG_CACHE_ROOT,
    PKG_CACHE_SUBDIRS,
    SUPPORTED_STACKS,
    ScaffolderError,
)


@dataclass(frozen=True)
class DetectedStack:
    name: str  # "nodejs" | "python" | "flutter"
    package_manager: str  # "npm" | "pnpm" | "pip" | "uv" | "dart" | "flutter"
    runtime_version: str
    commands: dict[str, str | None]


def detect_project_stack(
    workspace_root: Path,
    override_stack: str | None = None,
    override_pm: str | None = None,
    allow_auto_fallback: bool = False,
) -> DetectedStack:
    """
    Mendeteksi stack proyek secara otomatis sesuai urutan indikator proyek:
    1. Flutter (`pubspec.yaml`) -> `flutter` atau `dart`
    2. Node.js (`package.json`) -> `pnpm` (`pnpm-lock.yaml`) atau `npm`
    3. Python (`pyproject.toml` / `uv.lock` / `requirements.txt` / `setup.py`) -> `uv` atau `pip`
    Jika `override_stack == 'auto'` atau `allow_auto_fallback=True` saat indikator belum ada,
    mengembalikan `auto/auto` (Choose the Best — Let Agent Decide).
    """
    if override_stack:
        if override_stack not in SUPPORTED_STACKS:
            raise ScaffolderError(
                f"Stack '{override_stack}' tidak didukung oleh kontrak: {list(SUPPORTED_STACKS)}"
            )
        if override_stack == "auto":
            return _build_stack_spec(workspace_root, "auto", "auto")
        allowed_pms = SUPPORTED_STACKS[override_stack]
        pm = override_pm or allowed_pms[0]
        if pm not in allowed_pms:
            raise ScaffolderError(
                f"Package manager '{pm}' tidak cocok untuk stack '{override_stack}' ({allowed_pms})."
            )
        return _build_stack_spec(workspace_root, override_stack, pm)

    pubspec = workspace_root / "pubspec.yaml"
    package_json = workspace_root / "package.json"
    pyproject = workspace_root / "pyproject.toml"
    uv_lock = workspace_root / "uv.lock"
    requirements_txt = workspace_root / "requirements.txt"
    setup_py = workspace_root / "setup.py"

    # 1. Flutter / Dart
    if pubspec.is_file():
        pubspec_text = pubspec.read_text(encoding="utf-8", errors="replace")
        uses_flutter_sdk = "sdk: flutter" in pubspec_text or "flutter:" in pubspec_text
        pm = override_pm or ("flutter" if uses_flutter_sdk else "dart")
        return _build_stack_spec(workspace_root, "flutter", pm)

    # 2. Node.js (pnpm / npm)
    if package_json.is_file() or (workspace_root / "pnpm-lock.yaml").is_file():
        pm = "npm"
        if (workspace_root / "pnpm-lock.yaml").is_file():
            pm = "pnpm"
        elif package_json.is_file():
            try:
                pkg_data = json.loads(package_json.read_text(encoding="utf-8"))
                pkg_mgr_field = str(pkg_data.get("packageManager", ""))
                if pkg_mgr_field.startswith("pnpm"):
                    pm = "pnpm"
            except (OSError, json.JSONDecodeError):
                pass
        if override_pm:
            pm = override_pm
        return _build_stack_spec(workspace_root, "nodejs", pm)

    # 3. Python (uv / pip)
    if uv_lock.is_file() or pyproject.is_file() or requirements_txt.is_file() or setup_py.is_file():
        pm = "pip"
        if uv_lock.is_file():
            pm = "uv"
        elif pyproject.is_file():
            py_text = pyproject.read_text(encoding="utf-8", errors="replace")
            if "[tool.uv]" in py_text:
                pm = "uv"
        if override_pm:
            pm = override_pm
        return _build_stack_spec(workspace_root, "python", pm)

    if allow_auto_fallback:
        return _build_stack_spec(workspace_root, "auto", "auto")

    raise ScaffolderError(
        f"Tidak dapat mendeteksi stack proyek di '{workspace_root}'. "
        "Sediakan package.json, pyproject.toml/requirements.txt, pubspec.yaml, atau --stack."
    )


def _build_stack_spec(workspace_root: Path, stack_name: str, pm: str) -> DetectedStack:
    if stack_name not in SUPPORTED_STACKS or pm not in SUPPORTED_STACKS[stack_name]:
        raise ScaffolderError(f"Kombinasi stack='{stack_name}' & pm='{pm}' melanggar kontrak.")

    if stack_name == "auto":
        return DetectedStack(
            "auto",
            "auto",
            "auto",
            {"install": None, "lint": None, "test": None, "build": None},
        )

    if stack_name == "nodejs":
        if pm == "pnpm":
            cmds = {
                "install": "pnpm install --prefer-offline",
                "lint": "pnpm run lint --if-present",
                "test": "pnpm test",
                "build": "pnpm run build --if-present",
            }
        else:
            has_lock = (workspace_root / "package-lock.json").is_file()
            cmds = {
                "install": "npm ci --prefer-offline" if has_lock else "npm install --prefer-offline",
                "lint": "npm run lint --if-present",
                "test": "npm test",
                "build": "npm run build --if-present",
            }
        return DetectedStack("nodejs", pm, ">=20", cmds)

    if stack_name == "python":
        if pm == "uv":
            cmds = {
                "install": "uv sync --frozen" if (workspace_root / "uv.lock").is_file() else "uv sync",
                "lint": None,
                "test": "uv run pytest",
                "build": None,
            }
        else:
            install_cmd = (
                "pip install -r requirements.txt"
                if (workspace_root / "requirements.txt").is_file()
                else "pip install -e ."
            )
            cmds = {
                "install": install_cmd,
                "lint": None,
                "test": "pytest",
                "build": None,
            }
        return DetectedStack("python", pm, ">=3.11", cmds)

    # flutter
    bin_cmd = "flutter" if pm == "flutter" else "dart"
    cmds = {
        "install": f"{bin_cmd} pub get",
        "lint": f"{bin_cmd} analyze",
        "test": f"{bin_cmd} test",
        "build": "flutter build" if pm == "flutter" else None,
    }
    return DetectedStack("flutter", pm, ">=3.0", cmds)


def build_hydration_command_and_env(
    workspace_root: Path,
    stack_name: str,
    package_manager: str,
    pkg_cache_root: Path | None = None,
) -> tuple[list[str], dict[str, str]]:
    """
    Menyusun daftar argumen argv (untuk subprocess tanpa shell) dan variabel
    lingkungan cache lokal bagi fase auto-hydration saat `ag-unpack`.
    """
    cache_root = pkg_cache_root if pkg_cache_root is not None else NODE_PKG_CACHE_ROOT
    env = dict(os.environ)

    cache_subdir_name = PKG_CACHE_SUBDIRS.get(package_manager)
    cache_dir = (cache_root / cache_subdir_name) if (cache_subdir_name and cache_root.is_dir()) else None

    if stack_name == "auto":
        try:
            detected = detect_project_stack(workspace_root)
            stack_name = detected.name
            package_manager = detected.package_manager
        except ScaffolderError:
            return [], env

    if stack_name == "nodejs":
        if package_manager == "pnpm":
            argv = ["pnpm", "install", "--prefer-offline"]
            if cache_dir:
                env["PNPM_STORE_DIR"] = str(cache_dir)
            return argv, env

        has_lock = (workspace_root / "package-lock.json").is_file()
        argv = ["npm", "ci", "--prefer-offline"] if has_lock else ["npm", "install", "--prefer-offline"]
        if cache_dir:
            env["npm_config_cache"] = str(cache_dir)
        return argv, env

    if stack_name == "python":
        if package_manager == "uv":
            has_uv_lock = (workspace_root / "uv.lock").is_file()
            argv = ["uv", "sync", "--frozen"] if has_uv_lock else ["uv", "sync"]
            if cache_dir:
                env["UV_CACHE_DIR"] = str(cache_dir)
            return argv, env

        if (workspace_root / "requirements.txt").is_file():
            argv = ["pip", "install", "-r", "requirements.txt"]
        elif (workspace_root / "pyproject.toml").is_file() or (workspace_root / "setup.py").is_file():
            argv = ["pip", "install", "-e", "."]
        else:
            return [], env
        if cache_dir:
            env["PIP_CACHE_DIR"] = str(cache_dir)
            argv.extend(["--cache-dir", str(cache_dir)])
        return argv, env

    if stack_name == "flutter":
        bin_name = "flutter" if package_manager == "flutter" else "dart"
        argv = [bin_name, "pub", "get"]
        if cache_dir:
            env["PUB_CACHE"] = str(cache_dir)
        return argv, env

    raise ScaffolderError(f"Stack tidak dikenal untuk auto-hydration: {stack_name}/{package_manager}")


def run_auto_hydration(
    workspace_root: Path,
    stack_name: str,
    package_manager: str,
    pkg_cache_root: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> list[str]:
    """
    Menjalankan perintah auto-hydration secara aman tanpa shell.
    Mengembalikan command argv aktual yang dieksekusi (atau list kosong jika tidak ada).
    """
    argv, env = build_hydration_command_and_env(
        workspace_root=workspace_root,
        stack_name=stack_name,
        package_manager=package_manager,
        pkg_cache_root=pkg_cache_root,
    )
    if not argv:
        return []

    exec_fn = runner or subprocess.run
    resolved_exe = shutil.which(argv[0])
    if resolved_exe is None and runner is None:
        raise ScaffolderError(
            f"Binary package manager '{argv[0]}' tidak ditemukan di PATH untuk auto-hydration."
        )

    final_argv = [resolved_exe or argv[0], *argv[1:]]
    proc = exec_fn(
        final_argv,
        cwd=str(workspace_root),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        stderr_tail = (proc.stderr or proc.stdout or "").strip()[-500:]
        raise ScaffolderError(
            f"Auto-hydration gagal ({' '.join(argv)}, kode={proc.returncode}): {stderr_tail}"
        )
    return final_argv
