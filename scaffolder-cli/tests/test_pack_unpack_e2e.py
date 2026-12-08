"""
Unit test End-to-End `ag-pack` -> `ag-unpack`, deteksi stack & hidrasi,
SQLite WAL checkpoint, reset key `state.vscdb` ber-backup di Windows 11,
serta audit AST larangan `shell=True` dan `os.system`.
"""

from __future__ import annotations

import ast
import json
import sqlite3
import subprocess
import zipfile
from pathlib import Path

import pytest

from ag_scaffolder.contract import TOKEN_GEMINI_HOME, TOKEN_WORKSPACE_ROOT
from ag_scaffolder.packer import pack_project
from ag_scaffolder.stack import build_hydration_command_and_env, detect_project_stack
from ag_scaffolder.unpacker import unpack_project


def test_stack_auto_detection_and_hydration_commands(tmp_path: Path) -> None:
    # 1. Node.js pnpm
    p_pnpm = tmp_path / "node_pnpm"
    p_pnpm.mkdir()
    (p_pnpm / "package.json").write_text('{"name": "web"}', encoding="utf-8")
    (p_pnpm / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    st_pnpm = detect_project_stack(p_pnpm)
    assert (st_pnpm.name, st_pnpm.package_manager) == ("nodejs", "pnpm")

    cache_root = tmp_path / "pkg-cache"
    for sub in ("npm", "pnpm-store", "pip", "uv", "pub-cache", "flutter-cache"):
        (cache_root / sub).mkdir(parents=True)

    argv, env = build_hydration_command_and_env(p_pnpm, "nodejs", "pnpm", cache_root)
    assert argv == ["pnpm", "install", "--prefer-offline"]
    assert env["PNPM_STORE_DIR"] == str(cache_root / "pnpm-store")

    # 2. Node.js npm (dengan package-lock.json -> npm ci)
    p_npm = tmp_path / "node_npm"
    p_npm.mkdir()
    (p_npm / "package.json").write_text('{"name": "api"}', encoding="utf-8")
    (p_npm / "package-lock.json").write_text("{}", encoding="utf-8")
    st_npm = detect_project_stack(p_npm)
    assert (st_npm.name, st_npm.package_manager) == ("nodejs", "npm")
    argv_npm, env_npm = build_hydration_command_and_env(p_npm, "nodejs", "npm", cache_root)
    assert argv_npm == ["npm", "ci", "--prefer-offline"]
    assert env_npm["npm_config_cache"] == str(cache_root / "npm")

    # 3. Python uv
    p_uv = tmp_path / "py_uv"
    p_uv.mkdir()
    (p_uv / "pyproject.toml").write_text('[project]\nname="app"\n', encoding="utf-8")
    (p_uv / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    st_uv = detect_project_stack(p_uv)
    assert (st_uv.name, st_uv.package_manager) == ("python", "uv")
    argv_uv, env_uv = build_hydration_command_and_env(p_uv, "python", "uv", cache_root)
    assert argv_uv == ["uv", "sync", "--frozen"]
    assert env_uv["UV_CACHE_DIR"] == str(cache_root / "uv")

    # 4. Flutter
    p_fl = tmp_path / "fl_app"
    p_fl.mkdir()
    (p_fl / "pubspec.yaml").write_text("name: mobile\ndependencies:\n  flutter:\n    sdk: flutter\n", encoding="utf-8")
    st_fl = detect_project_stack(p_fl)
    assert (st_fl.name, st_fl.package_manager) == ("flutter", "flutter")
    argv_fl, env_fl = build_hydration_command_and_env(p_fl, "flutter", "flutter", cache_root)
    assert argv_fl == ["flutter", "pub", "get"]
    assert env_fl["PUB_CACHE"] == str(cache_root / "flutter-cache")


def test_e2e_pack_wal_checkpoint_normalize_and_unpack_remap_vscdb_hydrate(tmp_path: Path) -> None:
    # --- Setup Sumber (Simulasi Main Device Windows 11) ---
    src_ws = tmp_path / "src_project"
    src_ws.mkdir()
    src_gemini = tmp_path / "src_gemini_home"
    conv_id = "conv-44a4eda5"

    # Proyek Node.js pnpm + file konfigurasi dengan path absolut sumber
    (src_ws / "package.json").write_text('{"name": "k31am-demo", "version": "1.0.0"}', encoding="utf-8")
    (src_ws / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    (src_ws / "src").mkdir()
    (src_ws / "src" / "main.ts").write_text("export const ok = true;\n", encoding="utf-8")

    vscode_dir = src_ws / ".vscode"
    vscode_dir.mkdir()
    (vscode_dir / "settings.json").write_text(
        json.dumps(
            {
                "projectRoot": str(src_ws.resolve()),
                "geminiConfig": str((src_gemini / "antigravity" / "mcp_config.json").resolve()),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Buat semua direktori terlarang yang WAJIB disaring oleh .scaffoldignore default
    for ignored_dir in (
        "node_modules",
        ".venv",
        "__pycache__",
        ".next",
        "dist",
        ".dart_tool",
        "build",
    ):
        d = src_ws / ignored_dir
        d.mkdir()
        (d / "junk.bin").write_bytes(b"SHOULD_BE_IGNORED")
    (src_ws / ".env").write_text("SECRET_KEY=DO_NOT_PACK", encoding="utf-8")

    # Buat Full Context Antigravity: brain/<conv_id>/, conversations/ SQLite WAL DB, & mcp_config.json
    ag_dir = src_gemini / "antigravity"
    brain_conv = ag_dir / "brain" / conv_id
    conv_dir = ag_dir / "conversations"
    brain_conv.mkdir(parents=True)
    conv_dir.mkdir(parents=True)

    (brain_conv / "plan.md").write_text(
        f"Workspace berada di {src_ws.resolve()} dengan profil {src_gemini.resolve()}\n",
        encoding="utf-8",
    )
    (ag_dir / "mcp_config.json").write_text(
        json.dumps({"cwd": str(src_ws.resolve()), "home": str(src_gemini.resolve())}),
        encoding="utf-8",
    )

    # Buat SQLite DB percakapan dalam mode WAL dengan transaksi yang ditulis
    conv_db = conv_dir / "sessions.db"
    conn = sqlite3.connect(str(conv_db))
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, body TEXT);")
        conn.execute("INSERT INTO messages (body) VALUES ('hello from main device');")
        conn.commit()
    finally:
        conn.close()

    # --- Jalankan ag-pack ---
    inbox_dir = tmp_path / "node_inbox"
    out_archive = tmp_path / "bundles" / "demo.agpack.zip"
    recorded_cmds: list[list[str]] = []

    def fake_subprocess_runner(
        argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append(list(argv))
        return subprocess.CompletedProcess(args=argv, returncode=0, stdout="OK\n", stderr="")

    pack_res = pack_project(
        workspace_root=src_ws,
        output_archive=out_archive,
        gemini_home=src_gemini,
        conversation_id=conv_id,
        job_id="job_e2e_01",
        dest_dir=inbox_dir,
        subprocess_runner=fake_subprocess_runner,
    )

    assert Path(pack_res.archive_path).is_file()
    assert Path(pack_res.sha256_path).is_file()
    assert (inbox_dir / "demo.agpack.zip").is_file()
    assert (inbox_dir / "demo.agpack.zip.sha256").is_file()
    assert pack_res.stack_name == "nodejs"
    assert pack_res.package_manager == "pnpm"
    assert "antigravity/conversations/sessions.db" in pack_res.checkpointed_sqlite_dbs

    # Pastikan `zip -T` dipanggil tanpa shell
    assert any(cmd[1:2] == ["-T"] for cmd in recorded_cmds)

    # Inspeksi isi arsip: pastikan direktori ignore tidak masuk & path telah menjadi token
    with zipfile.ZipFile(out_archive, "r") as zf:
        names = set(zf.namelist())
        for forbidden in (
            "node_modules/junk.bin",
            ".venv/junk.bin",
            "__pycache__/junk.bin",
            ".next/junk.bin",
            "dist/junk.bin",
            ".dart_tool/junk.bin",
            "build/junk.bin",
            ".env",
        ):
            assert forbidden not in names

        packed_settings = zf.read(".vscode/settings.json").decode("utf-8")
        assert TOKEN_WORKSPACE_ROOT in packed_settings
        assert TOKEN_GEMINI_HOME in packed_settings
        assert str(src_ws.resolve()) not in packed_settings

        packed_mcp = zf.read(f".ag-context/antigravity/mcp_config.json").decode("utf-8")
        assert TOKEN_WORKSPACE_ROOT in packed_mcp
        assert TOKEN_GEMINI_HOME in packed_mcp

    # --- Siapkan state.vscdb simulasi Windows 11 untuk menguji backup + reset key ---
    vscdb_file = tmp_path / "win11_appdata" / "state.vscdb"
    vscdb_file.parent.mkdir(parents=True)
    vconn = sqlite3.connect(str(vscdb_file))
    try:
        vconn.execute("PRAGMA journal_mode = WAL;")
        vconn.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT);")
        vconn.execute(
            "INSERT INTO ItemTable (key, value) VALUES ('antigravity.conversationState', 'stale_cache');"
        )
        vconn.execute(
            "INSERT INTO ItemTable (key, value) VALUES ('workbench.colorTheme', 'Default Dark+');"
        )
        vconn.commit()
    finally:
        vconn.close()

    # --- Jalankan ag-unpack ke lokasi baru ---
    dst_ws = tmp_path / "dst_active_workspace"
    dst_gemini = tmp_path / "dst_gemini_home"
    recorded_cmds.clear()

    unpack_res = unpack_project(
        archive_path=inbox_dir / "demo.agpack.zip",
        target_dir=dst_ws,
        gemini_home=dst_gemini,
        reset_vscdb=True,
        vscdb_path=vscdb_file,
        subprocess_runner=fake_subprocess_runner,
    )

    # 1. Staging .ag-context wajib sudah terangkat bersih dari workspace
    assert not (dst_ws / ".ag-context").exists()
    assert (dst_ws / "src" / "main.ts").is_file()

    # 2. Path pada workspace & mcp_config.json telah di-remap ke dst_ws & dst_gemini (dan tetap valid JSON!)
    remapped_settings = json.loads((dst_ws / ".vscode" / "settings.json").read_text(encoding="utf-8"))
    assert Path(remapped_settings["projectRoot"]).resolve() == dst_ws.resolve()

    injected_mcp_file = dst_gemini / "antigravity" / "mcp_config.json"
    assert injected_mcp_file.is_file()
    remapped_mcp = json.loads(injected_mcp_file.read_text(encoding="utf-8"))
    assert Path(remapped_mcp["cwd"]).resolve() == dst_ws.resolve()
    assert Path(remapped_mcp["home"]).resolve() == dst_gemini.resolve()

    # 3. Brain & database SQLite percakapan ter-inject utuh
    injected_plan = (dst_gemini / "antigravity" / "brain" / conv_id / "plan.md").read_text(encoding="utf-8")
    assert str(dst_ws.resolve()) in injected_plan

    injected_db = dst_gemini / "antigravity" / "conversations" / "sessions.db"
    assert injected_db.is_file()
    dconn = sqlite3.connect(str(injected_db))
    try:
        msg_row = dconn.execute("SELECT body FROM messages WHERE id = 1").fetchone()
    finally:
        dconn.close()
    assert msg_row == ("hello from main device",)

    # 4. Verifikasi backup otomatis state.vscdb & reset key spesifik
    assert unpack_res.vscdb_reset_info is not None
    backup_path = Path(unpack_res.vscdb_reset_info["backup_path"])
    assert backup_path.is_file()

    vconn2 = sqlite3.connect(str(vscdb_file))
    try:
        remaining = dict(vconn2.execute("SELECT key, value FROM ItemTable").fetchall())
    finally:
        vconn2.close()
    assert "antigravity.conversationState" not in remaining
    assert remaining.get("workbench.colorTheme") == "Default Dark+"

    # 5. Verifikasi auto-hydration pnpm dipanggil tanpa shell
    assert any("pnpm" in Path(cmd[0]).name.lower() and "--prefer-offline" in cmd for cmd in recorded_cmds)


def test_pack_and_unpack_auto_stack_choose_the_best(tmp_path: Path) -> None:
    empty_ws = tmp_path / "auto_ws"
    empty_ws.mkdir()
    (empty_ws / "README.md").write_text("# New Idea\n", encoding="utf-8")

    st = detect_project_stack(empty_ws, allow_auto_fallback=True)
    assert (st.name, st.package_manager) == ("auto", "auto")

    packed = pack_project(
        workspace_root=empty_ws,
        output_archive=tmp_path / "auto.agpack.zip",
        gemini_home=tmp_path / "g_src",
        override_stack="auto",
        override_pm="auto",
    )
    assert (packed.stack_name, packed.package_manager) == ("auto", "auto")

    dst_ws = tmp_path / "auto_dst"
    unpacked = unpack_project(
        archive_path=Path(packed.archive_path),
        target_dir=dst_ws,
        gemini_home=tmp_path / "g_dst",
    )
    assert unpacked.hydration_command == []
    assert (dst_ws / "README.md").is_file()


def test_security_audit_no_shell_true_or_os_system_in_source() -> None:
    """
    Memindai Abstract Syntax Tree (AST) seluruh file sumber `ag_scaffolder` untuk
    memastikan larangan mutlak penggunaan `shell=True` dan `os.system` / `os.popen`.
    """
    pkg_dir = Path(__file__).resolve().parents[1] / "src" / "ag_scaffolder"
    py_files = list(pkg_dir.rglob("*.py"))
    assert len(py_files) >= 8

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                # Cek larangan os.system(...) dan os.popen(...)
                if isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen"}:
                    if isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                        pytest.fail(f"Terdeteksi pemanggilan terlarang os.{node.func.attr} di {py_file}")

                # Cek larangan keyword shell=True
                for kw in node.keywords:
                    if kw.arg == "shell":
                        if isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            pytest.fail(f"Terdeteksi argumen terlarang shell=True di {py_file}")
