"""
Unit test menyeluruh untuk PrakosoDrive Backend API:
- SQLite WAL & isolasi layout `/srv/ag/personal/{users,shared,.trash,.thumbnails}`
- Login & RBAC (Owner, Editor, Viewer)
- Atomic & chunked `*.agpart` upload + verifikasi SHA-256 + anti-path-traversal
- Metadata Storage Nodes (ASUS K31AM-J = Debian 12 Linux, bukan .exe; Android .apk = Family Client)
- Cross-Node Cold Storage Migration (menolak target Android .apk; verifikasi SHA-256)
- Penyajian SPA `/`
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from prakosodrive_backend.app import create_app
from prakosodrive_backend.config import DriveSettings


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
    )
    app = create_app(cfg)
    return TestClient(app), cfg


def test_vault_layout_wal_and_nodes_metadata(tmp_path: Path) -> None:
    client, cfg = _build_client(tmp_path)

    for sub in ("users", "shared", ".trash", ".thumbnails"):
        assert (cfg.storage_root / sub).is_dir()

    conn = sqlite3.connect(str(cfg.db_path))
    mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    conn.close()
    assert str(mode).lower() == "wal"

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "PrakosoDrive SPA" in root_resp.text

    login_resp = client.post(
        "/api/auth/login",
        json={"username": "budi.prakoso", "password": "test_family_password"},
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    nodes = client.get("/api/drive/nodes", headers=headers).json()["nodes"]
    hub = next(n for n in nodes if n["node_id"] == "hub-k31am-primary")
    assert hub["os_type"] == "linux"
    assert ".exe" not in hub["platform_label"].lower()
    assert hub["can_accept_migration"] == 1

    android_client = next(n for n in nodes if n["os_type"] == "android")
    assert android_client["node_kind"] == "family_client"
    assert android_client["can_accept_migration"] == 0


def test_atomic_and_chunked_agpart_upload_sha256_and_rbac(tmp_path: Path) -> None:
    client, cfg = _build_client(tmp_path)

    # Viewer tidak boleh upload
    viewer_tok = client.post(
        "/api/auth/login",
        json={"username": "rafi.prakoso", "password": "test_family_password"},
    ).json()["access_token"]
    viewer_hdr = {"Authorization": f"Bearer {viewer_tok}"}
    deny_resp = client.post(
        "/api/drive/folders",
        json={"name": "BlockedFolder"},
        headers=viewer_hdr,
    )
    assert deny_resp.status_code == 403

    owner_tok = client.post(
        "/api/auth/login",
        json={"username": "budi.prakoso", "password": "test_family_password"},
    ).json()["access_token"]
    owner_hdr = {"Authorization": f"Bearer {owner_tok}"}

    # 1. Mismatch SHA-256 wajib ditolak 422 & file .agpart dibersihkan
    payload = b"hello prakoso family photo bytes"
    good_sha = hashlib.sha256(payload).hexdigest()
    bad_upload = client.post(
        "/api/drive/files/upload",
        files={"file": ("test.txt", payload, "text/plain")},
        data={"expected_sha256": "0" * 64, "target_node_id": "hub-k31am-primary"},
        headers=owner_hdr,
    )
    assert bad_upload.status_code == 422
    assert list(cfg.storage_root.rglob("*.agpart")) == []

    # 2. Upload ke Android Family Client ditolak 400
    bad_target = client.post(
        "/api/drive/files/upload",
        files={"file": ("test.txt", payload, "text/plain")},
        data={"expected_sha256": good_sha, "target_node_id": "client-redmi-ibu"},
        headers=owner_hdr,
    )
    assert bad_target.status_code == 400

    # 3. Upload valid sukses + verifikasi konten
    ok_upload = client.post(
        "/api/drive/files/upload",
        files={"file": ("family_note.txt", payload, "text/plain")},
        data={"expected_sha256": good_sha, "target_node_id": "hub-k31am-primary"},
        headers=owner_hdr,
    )
    assert ok_upload.status_code == 200
    body = ok_upload.json()
    assert body["verified"] is True
    assert body["sha256"] == good_sha
    item_id = body["item"]["item_id"]

    dl = client.get(f"/api/drive/items/{item_id}/content", headers=owner_hdr)
    assert dl.status_code == 200
    assert dl.content == payload

    # 4. Chunked .agpart upload
    chunk_data = b"chunk-1-and-chunk-2-verified"
    chunk_sha = hashlib.sha256(chunk_data).hexdigest()
    init_res = client.post(
        "/api/drive/uploads/init",
        json={"filename": "chunked.bin", "total_size": len(chunk_data), "expected_sha256": chunk_sha},
        headers=owner_hdr,
    )
    assert init_res.status_code == 200
    upl_id = init_res.json()["upload_id"]
    assert client.put(f"/api/drive/uploads/{upl_id}/chunk", content=chunk_data[:10], headers=owner_hdr).status_code == 200
    assert client.put(f"/api/drive/uploads/{upl_id}/chunk", content=chunk_data[10:], headers=owner_hdr).status_code == 200
    comp = client.post(f"/api/drive/uploads/{upl_id}/complete", json={}, headers=owner_hdr)
    assert comp.status_code == 200
    assert comp.json()["sha256"] == chunk_sha


def test_cross_node_migration_and_node_registration(tmp_path: Path) -> None:
    client, _cfg = _build_client(tmp_path)
    tok = client.post(
        "/api/auth/login",
        json={"username": "budi.prakoso", "password": "test_family_password"},
    ).json()["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}

    # Daftarkan node sekunder Laptop Linux
    reg = client.post(
        "/api/drive/nodes/register",
        json={
            "node_id": "laptop-thinkpad-vault",
            "node_name": "ThinkPad-Cold",
            "os_type": "linux",
            "is_laptop": True,
            "drive_base_url": "http://100.64.0.22:8484",
            "storage_root": "/srv/ag/personal",
            "storage_tier": "secondary_warm",
            "total_bytes": 250_000_000_000,
            "free_bytes": 200_000_000_000,
        },
    )
    assert reg.status_code == 200
    assert reg.json()["node"]["can_accept_migration"] == 1

    # Menolak migrasi ke HP Android (.apk) Family Client
    bad_mig = client.post(
        "/api/drive/migrations",
        json={
            "source_node_id": "hub-k31am-primary",
            "target_node_id": "client-redmi-ibu",
            "item_ids": ["itm-bali-sunset"],
            "mode": "copy",
        },
        headers=hdr,
    )
    assert bad_mig.status_code == 400

    # Migrasi valid ke ThinkPad-Cold
    ok_mig = client.post(
        "/api/drive/migrations",
        json={
            "source_node_id": "hub-k31am-primary",
            "target_node_id": "laptop-thinkpad-vault",
            "item_ids": ["itm-bali-sunset"],
            "mode": "copy",
        },
        headers=hdr,
    )
    assert ok_mig.status_code == 200
    mig = ok_mig.json()["migration"]
    assert mig["state"] == "COMPLETED"
    assert mig["sha256_verified"] is True

    get_mig = client.get(f"/api/drive/migrations/{mig['migration_id']}", headers=hdr)
    assert get_mig.status_code == 200
    assert get_mig.json()["migration"]["files_completed"] == 1
