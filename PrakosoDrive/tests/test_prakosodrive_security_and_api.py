"""
Unit test & security test lengkap untuk PrakosoDrive (`PrakosoDrive/tests/`):
1. Isolasi user (`users/<username>/`) & pemblokiran path traversal / symlink escape.
2. Upload bebas tipe tersimpan mode `0640` & header `X-Content-Type-Options: nosniff` + `Content-Disposition: attachment`.
3. Verifikasi SHA-256 + `size_bytes` pada Verified Move (manifest folder all-or-nothing) &
   Bidirectional Cross-Node Migration (sumber TIDAK dihapus jika hash/ukuran gagal sebagian).
4. AST static check memastikan nol `shell=True`, `os.system`, `os.popen`, `eval`, dan `exec`.
"""

from __future__ import annotations

import ast
import hashlib
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prakosodrive_backend.app import create_app
from prakosodrive_backend.config import DriveSettings
from prakosodrive_backend.storage import StorageSecurityError, resolve_safe_path

PRAKOSO_ROOT = Path(__file__).resolve().parents[1]


def _build_client(tmp_path: Path) -> tuple[TestClient, DriveSettings]:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text("<html><body>PrakosoDrive SPA</body></html>", encoding="utf-8")
    (dist_dir / "prakosodrive-logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    cfg = DriveSettings(
        bind_host="127.0.0.1",
        bind_port=8484,
        storage_root=tmp_path / "personal",
        db_path=tmp_path / "prakosodrive-state" / "drive.db",
        frontend_dist_dir=dist_dir,
        hub_device_id="hub-k31am-primary",
        hub_device_name="ASUS K31AM-J",
        tailscale_ip="100.64.0.1",
        bootstrap_password="test_family_password",
        hub_bootstrap_token="hub_admin_secret_test",
    )
    app = create_app(cfg)
    return TestClient(app), cfg


def _login(client: TestClient, username: str) -> dict[str, str]:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": "test_family_password"},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_user_isolation_path_traversal_and_symlink_escape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, cfg = _build_client(tmp_path)

    for sub in ("users", "shared", ".trash", ".thumbnails"):
        assert (cfg.storage_root / sub).is_dir()

    conn = sqlite3.connect(str(cfg.db_path))
    mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    conn.close()
    assert str(mode).lower() == "wal"

    budi_hdr = _login(client, "budi.prakoso")
    alya_hdr = _login(client, "alya.prakoso")
    viewer_hdr = _login(client, "rafi.prakoso")

    # 1. File pribadi Alya tidak boleh terlihat atau diakses oleh Budi
    budi_items = client.get("/api/drive/items?tab=my-drive", headers=budi_hdr).json()["items"]
    assert all(i["owner_user_id"] == "u-budi" for i in budi_items)
    assert client.get("/api/drive/items/itm-alya-secret-note/content", headers=budi_hdr).status_code == 403
    assert client.post("/api/drive/items/itm-alya-secret-note/trash", headers=budi_hdr).status_code == 403

    # Viewer (rafi) diblokir dari upload / folder creation
    assert client.post("/api/drive/folders", json={"name": "Nope"}, headers=viewer_hdr).status_code == 403

    # 2. Path traversal pada relative_path / filename / folder wajib ditolak 400
    bad_upload = client.post(
        "/api/drive/files/upload",
        files={"file": ("evil.txt", b"payload", "text/plain")},
        data={"relative_path": "FolderA/../../etc/passwd"},
        headers=alya_hdr,
    )
    assert bad_upload.status_code == 400

    bad_folder = client.post(
        "/api/drive/folders",
        json={"name": "../escape"},
        headers=alya_hdr,
    )
    assert bad_folder.status_code == 400

    # 3. Symlink escape wajib diblokir oleh resolve_safe_path
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    escape_link = cfg.storage_root / "users" / "budi.prakoso" / "evil_link"
    created_real_symlink = False
    try:
        os.symlink(outside_dir, escape_link, target_is_directory=True)
        created_real_symlink = True
    except OSError:
        created_real_symlink = False

    if created_real_symlink:
        with pytest.raises(StorageSecurityError):
            resolve_safe_path(cfg.storage_root, "users/budi.prakoso/evil_link/secret.txt")
    else:
        orig_is_symlink = Path.is_symlink

        def fake_is_symlink(self: Path) -> bool:
            if self.name == "evil_link":
                return True
            return orig_is_symlink(self)

        monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
        with pytest.raises(StorageSecurityError):
            resolve_safe_path(cfg.storage_root, "users/budi.prakoso/evil_link/secret.txt")


def test_chmod_0640_nosniff_and_content_disposition_attachment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, cfg = _build_client(tmp_path)
    budi_hdr = _login(client, "budi.prakoso")

    recorded_modes: list[tuple[str, int]] = []
    orig_chmod = os.chmod

    def spy_chmod(path: os.PathLike[str] | str, mode: int) -> None:
        recorded_modes.append((str(path), mode))
        orig_chmod(path, mode)

    monkeypatch.setattr(os, "chmod", spy_chmod)

    # Upload file bebas tipe (.html, .svg, .exe) melalui folder relative_path
    html_bytes = b"<html><script>alert(1)</script></html>"
    up_html = client.post(
        "/api/drive/files/upload",
        files={"file": ("poc.html", html_bytes, "text/html")},
        data={"relative_path": "Trip2026/SubDir/poc.html", "target_node_id": "hub-k31am-primary"},
        headers=budi_hdr,
    )
    assert up_html.status_code == 200
    html_item = up_html.json()["item"]
    assert "users/budi.prakoso/Trip2026/SubDir/poc.html" == html_item["rel_path"]

    # Mode non-executable 0o640 wajib diterapkan saat write_atomic_via_agpart
    assert any(mode == 0o640 and "poc.html" in p for p, mode in recorded_modes)
    if os.name == "posix":
        disk_p = cfg.storage_root / html_item["rel_path"]
        assert (disk_p.stat().st_mode & 0o777) == 0o640

    # Non-previewable file (.html) WAJIB Content-Disposition: attachment + nosniff
    dl_html = client.get(f"/api/drive/items/{html_item['item_id']}/content", headers=budi_hdr)
    assert dl_html.status_code == 200
    assert dl_html.headers.get("x-content-type-options") == "nosniff"
    assert dl_html.headers.get("content-disposition", "").startswith("attachment;")

    # Previewable image (.png) diizinkan inline namun tetap membawa nosniff
    dl_png = client.get("/api/drive/items/itm-bali-sunset/content", headers=budi_hdr)
    assert dl_png.status_code == 200
    assert dl_png.headers.get("x-content-type-options") == "nosniff"
    assert dl_png.headers.get("content-disposition", "").startswith("inline;")


def test_verified_move_manifest_and_bidirectional_migration_all_or_nothing(tmp_path: Path) -> None:
    client, cfg = _build_client(tmp_path)
    budi_hdr = _login(client, "budi.prakoso")

    # 1. Upload 2 file dalam folder via relative_path & uji verify-manifest all-or-nothing
    f1 = b"file-one-contents"
    f2 = b"file-two-contents"
    sha1 = hashlib.sha256(f1).hexdigest()
    sha2 = hashlib.sha256(f2).hexdigest()

    assert (
        client.post(
            "/api/drive/files/upload",
            files={"file": ("a.bin", f1, "application/octet-stream")},
            data={"relative_path": "BackupFolder/a.bin", "expected_sha256": sha1},
            headers=budi_hdr,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/drive/files/upload",
            files={"file": ("b.bin", f2, "application/octet-stream")},
            data={"relative_path": "BackupFolder/b.bin", "expected_sha256": sha2},
            headers=budi_hdr,
        ).status_code
        == 200
    )

    ok_manifest = client.post(
        "/api/drive/uploads/verify-manifest",
        json={
            "entries": [
                {"relative_path": "BackupFolder/a.bin", "sha256": sha1, "size_bytes": len(f1)},
                {"relative_path": "BackupFolder/b.bin", "sha256": sha2, "size_bytes": len(f2)},
            ]
        },
        headers=budi_hdr,
    )
    assert ok_manifest.status_code == 200
    assert ok_manifest.json()["safe_to_delete_local_source"] is True

    # Jika 1 file gagal hash -> safe_to_delete_local_source WAJIB False
    bad_manifest = client.post(
        "/api/drive/uploads/verify-manifest",
        json={
            "entries": [
                {"relative_path": "BackupFolder/a.bin", "sha256": sha1, "size_bytes": len(f1)},
                {"relative_path": "BackupFolder/b.bin", "sha256": "f" * 64, "size_bytes": len(f2)},
            ]
        },
        headers=budi_hdr,
    )
    assert bad_manifest.status_code == 200
    assert bad_manifest.json()["all_verified"] is False
    assert bad_manifest.json()["safe_to_delete_local_source"] is False

    # 2. Offline Cold Storage catalog tetap bisa dibaca meski laptop-i5-cold OFFLINE
    cold_items = client.get("/api/drive/items?node_id=laptop-i5-cold", headers=budi_hdr).json()["items"]
    assert any(i["item_id"] == "itm-cold-archive-zip" for i in cold_items)

    # 3. Cross-Node Migration ke Android Family Client ditolak 400
    bad_target = client.post(
        "/api/drive/migrations",
        json={
            "source_node_id": "hub-k31am-primary",
            "target_node_id": "client-redmi-ibu",
            "item_ids": ["itm-bali-sunset"],
            "mode": "move",
        },
        headers=budi_hdr,
    )
    assert bad_target.status_code == 400

    # 4. All-or-Nothing Move Migration: korupsi 1 file pada DB -> gagal 422 & file sumber TETAP ADA
    b_item = next(
        i for i in client.get("/api/drive/items?search=b.bin", headers=budi_hdr).json()["items"]
    )
    conn = sqlite3.connect(str(cfg.db_path))
    conn.execute("UPDATE drive_items SET sha256 = ? WHERE item_id = ?", ("0" * 64, b_item["item_id"]))
    conn.commit()
    conn.close()

    backup_folder = next(
        i for i in client.get("/api/drive/items?tab=my-drive", headers=budi_hdr).json()["items"]
        if i["name"] == "BackupFolder"
    )
    failed_mig = client.post(
        "/api/drive/migrations",
        json={
            "source_node_id": "hub-k31am-primary",
            "target_node_id": "laptop-i5-cold",
            "item_ids": [backup_folder["item_id"]],
            "mode": "move",
        },
        headers=budi_hdr,
    )
    assert failed_mig.status_code == 422
    assert (cfg.storage_root / "users/budi.prakoso/BackupFolder/a.bin").is_file()
    assert (cfg.storage_root / "users/budi.prakoso/BackupFolder/b.bin").is_file()

    # Kembalikan sha256 -> Move Hub -> Cold Storage lalu Move balik Cold Storage -> Hub (dua arah!)
    conn = sqlite3.connect(str(cfg.db_path))
    conn.execute("UPDATE drive_items SET sha256 = ? WHERE item_id = ?", (sha2, b_item["item_id"]))
    conn.commit()
    conn.close()

    mig_to_cold = client.post(
        "/api/drive/migrations",
        json={
            "source_node_id": "hub-k31am-primary",
            "target_node_id": "laptop-i5-cold",
            "item_ids": [backup_folder["item_id"]],
            "mode": "move",
        },
        headers=budi_hdr,
    )
    assert mig_to_cold.status_code == 200
    assert mig_to_cold.json()["migration"]["sha256_verified"] is True
    assert not (cfg.storage_root / "users/budi.prakoso/BackupFolder/a.bin").exists()
    assert (cfg.storage_root / ".cold-nodes/laptop-i5-cold/users/budi.prakoso/BackupFolder/a.bin").is_file()

    mig_back_hub = client.post(
        "/api/drive/migrations",
        json={
            "source_node_id": "laptop-i5-cold",
            "target_node_id": "hub-k31am-primary",
            "item_ids": [backup_folder["item_id"]],
            "mode": "move",
        },
        headers=budi_hdr,
    )
    assert mig_back_hub.status_code == 200
    assert (cfg.storage_root / "users/budi.prakoso/BackupFolder/a.bin").is_file()

    # 5. Activity endpoint Gate 3 mendeteksi chunked .agpart aktif
    init_res = client.post(
        "/api/drive/uploads/init",
        json={"filename": "gate3.bin", "total_size": 5},
        headers=budi_hdr,
    )
    assert init_res.status_code == 200
    act_busy = client.get("/api/activity").json()
    assert act_busy["busy"] is True
    assert act_busy["safe_to_shutdown"] is False


def test_prakosodrive_ast_forbids_shell_true_os_system_eval_and_exec() -> None:
    violations: list[str] = []
    for py_file in PRAKOSO_ROOT.rglob("*.py"):
        if ".venv" in py_file.parts or "venv" in py_file.parts or "__pycache__" in py_file.parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                    violations.append(f"{py_file}:{node.lineno} calls {node.func.id}()")
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    if node.func.value.id == "os" and node.func.attr in ("system", "popen"):
                        violations.append(f"{py_file}:{node.lineno} uses os.{node.func.attr}")
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        violations.append(f"{py_file}:{node.lineno} passes shell=True")

    assert violations == [], f"Pelanggaran keamanan AST terdeteksi: {violations}"
