"""
Suite pengujian komprehensif FastAPI Hub (`head-control/backend`):
- Strict CORS (Tauri, LAN, Tailscale diizinkan; origin publik ditolak).
- Pairing Token 15m + QR Payload + Setup Commands + Single-Use Claim.
- Job Queue Routing, Plan Approval (`implementation_plan.md`), Transcript, & Outbox.
- System Metrics, Wi-Fi (`nmcli` shell=False + proteksi flag injection),
  5 Gerbang Safe-Idle, `Hold Shutdown`, & `Safe Shutdown Now`.
- Penyajian static frontend `dist/` di `/`.
- Audit AST bebas `shell=True` dan `os.system`.
"""

from __future__ import annotations

import ast
import io
import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from head_control_backend.app import create_app
from head_control_backend.config import HubSettings


def _build_test_client(tmp_path: Path) -> tuple[TestClient, list[list[str]], list[dict[str, object]]]:
    dist_dir = tmp_path / "frontend_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body><div id='root'>Head Control SPA</div></body></html>",
        encoding="utf-8",
    )

    recorded_cmds: list[list[str]] = []
    ntfy_messages: list[dict[str, object]] = []

    def fake_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append(list(argv))
        if "list" in argv:
            return subprocess.CompletedProcess(
                argv, 0, stdout="*:LabNet_5G:90:WPA2\n :Backup_2G:70:WPA2\n", stderr=""
            )
        return subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr="")

    class DummyResp(io.BytesIO):
        status = 200

        def __enter__(self) -> "DummyResp":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def fake_opener(req: object, timeout: int = 8) -> DummyResp:
        url = getattr(req, "full_url")
        raw = (getattr(req, "data") or b"{}").decode("utf-8")
        if "ntfy.sh" in url:
            ntfy_messages.append(json.loads(raw))
        return DummyResp(b'{"ok": true}')

    settings = HubSettings(
        hub_device_id="hub-k31am-test",
        hub_device_name="ASUS K31AM-J",
        tailscale_ip="100.84.19.12",
        public_hub_url="http://100.84.19.12:8765",
        bootstrap_token="hub_bootstrap_secret_token_test",
        sqlite_db_path=tmp_path / "ssd-state" / "hub.db",
        frontend_dist_dir=dist_dir,
        workspaces_inbox=tmp_path / "ws" / "inbox",
        workspaces_active=tmp_path / "ws" / "active",
        workspaces_outbox=tmp_path / "ws" / "outbox",
        workspaces_pkg_cache=tmp_path / "ws" / "pkg-cache",
        personal_vault_path=tmp_path / "personal",
        ssd_state_root=tmp_path / "ssd-state",
        ntfy_enabled=True,
        ntfy_topic="ag_hub_test_random_topic_24chars_ok",
    )
    app = create_app(settings, subprocess_runner=fake_runner, http_opener=fake_opener)
    return TestClient(app), recorded_cmds, ntfy_messages


def test_strict_cors_allows_tauri_lan_tailscale_and_blocks_public_origins(tmp_path: Path) -> None:
    client, _, _ = _build_test_client(tmp_path)

    for allowed_origin in (
        "tauri://localhost",
        "http://tauri.localhost",
        "http://100.84.19.18:8765",
        "http://192.168.1.25:5173",
        "https://asus-k31am-j.tailnet-01.ts.net",
    ):
        resp = client.options(
            "/api/devices",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert resp.headers.get("access-control-allow-origin") == allowed_origin

    # Origin publik luar wajib ditolak
    blocked = client.options(
        "/api/devices",
        headers={
            "Origin": "https://malicious-site.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in blocked.headers


def test_device_pairing_qr_flow_job_lifecycle_plan_approval_and_outbox(tmp_path: Path) -> None:
    client, _, ntfy_messages = _build_test_client(tmp_path)
    hub_auth = {"Authorization": "Bearer hub_bootstrap_secret_token_test"}

    # 1. Tanpa token -> 401
    assert client.get("/api/devices").status_code == 401

    # 2. Buat Pairing Token 15m untuk MAIN_DEVICE (Android APK) dan LAPTOP_AGENT
    pt_main = client.post(
        "/api/devices/pair/token",
        json={"intended_role": "MAIN_DEVICE", "device_label": "Pixel-9-Controller"},
        headers=hub_auth,
    )
    assert pt_main.status_code == 200
    pt_main_data = pt_main.json()
    assert pt_main_data["ttl_seconds"] == 900
    assert pt_main_data["qr_payload"]["hub_url"] == "http://100.84.19.12:8765"

    claim_main = client.post(
        "/api/devices/pair",
        json={
            "pairing_token": pt_main_data["pairing_token"],
            "name": "Pixel-9-Controller",
            "tailscale_ip": "100.84.19.18",
            "is_laptop": False,
        },
    )
    assert claim_main.status_code == 200
    main_token = claim_main.json()["access_token"]
    main_headers = {"Authorization": f"Bearer {main_token}"}

    # Single-use enforcement: klaim ulang token yang sama wajib 409
    reuse = client.post(
        "/api/devices/pair",
        json={"pairing_token": pt_main_data["pairing_token"], "name": "Duplicate"},
    )
    assert reuse.status_code == 409

    # Pair sebuah LAPTOP_AGENT
    pt_laptop = client.post(
        "/api/devices/pair/token",
        json={"intended_role": "LAPTOP_AGENT", "device_label": "ThinkPad-T480"},
        headers=main_headers,
    ).json()
    assert "--os linux --device laptop --roles agent" in pt_laptop["setup_commands"]["linux_provisioning"]
    assert "setup_windows_agent.ps1" in pt_laptop["setup_commands"]["windows_provisioning"]

    claim_laptop = client.post(
        "/api/devices/pair",
        json={
            "pairing_token": pt_laptop["pairing_token"],
            "name": "ThinkPad-T480",
            "tailscale_ip": "100.84.19.34",
            "is_laptop": True,
            "battery_pct": 82,
        },
    ).json()
    laptop_id = claim_laptop["device_id"]
    laptop_headers = {"Authorization": f"Bearer {claim_laptop['access_token']}"}

    # Kirim heartbeat dari LAPTOP_AGENT
    hb_resp = client.post(
        "/api/devices/heartbeat",
        json={
            "status": "IDLE",
            "tailscale_ip": "100.84.19.34",
            "is_laptop": True,
            "battery_pct": 80,
            "metrics": {"cpu": {"usage_pct": 14.0}, "memory": {"ram_pct": 42.0}},
        },
        headers=laptop_headers,
    )
    assert hb_resp.status_code == 200

    fleet = client.get("/api/devices", headers=main_headers).json()
    assert fleet["total"] == 3  # HUB_AGENT + MAIN_DEVICE + LAPTOP_AGENT

    # 3. Kirim Job dari MAIN_DEVICE ke LAPTOP_AGENT
    job_resp = client.post(
        "/api/jobs",
        json={
            "project_name": "pulse-cli-sync",
            "target_device_id": laptop_id,
            "stack": "nodejs",
            "package_manager": "pnpm",
            "prompt": "Add atomic SHA-256 verification gate",
            "ux_enabled": True,
            "ux_provider": "stitch",
            "auto_approve": False,
        },
        headers=main_headers,
    )
    assert job_resp.status_code == 201
    job_id = job_resp.json()["job_id"]

    # 4. Worker menjalankan transisi hingga WAITING_PLAN_APPROVAL
    for next_st in ("UNPACKING", "UX_DESIGNING"):
        r = client.post(f"/api/jobs/{job_id}/transition", json={"state": next_st}, headers=laptop_headers)
        assert r.status_code == 200

    r_wait = client.post(
        f"/api/jobs/{job_id}/transition",
        json={
            "state": "WAITING_PLAN_APPROVAL",
            "plan_summary": "## Phase 2: SHA-256 Gate\n- Verify manifest before unpack",
        },
        headers=laptop_headers,
    )
    assert r_wait.status_code == 200
    assert any(m.get("title") == "[AG-Hub] Persetujuan Plan Diperlukan" for m in ntfy_messages)

    plan_view = client.get(f"/api/jobs/{job_id}/plan", headers=main_headers).json()
    assert "SHA-256 Gate" in plan_view["markdown"]

    # 5. MAIN_DEVICE menyetujui implementation_plan.md -> CODING
    r_app = client.post(
        f"/api/jobs/{job_id}/approve",
        json={"approved": True, "action": "approve"},
        headers=main_headers,
    )
    assert r_app.status_code == 200
    assert r_app.json()["state"] == "CODING"

    # Worker menambah log transcript.jsonl
    client.post(
        f"/api/jobs/{job_id}/logs",
        json={"level": "INFO", "event_type": "STDOUT", "message": "[CODE] Generated manifest verifier"},
        headers=laptop_headers,
    )
    tr_data = client.get(f"/api/jobs/{job_id}/transcript", headers=main_headers).json()
    assert any("Generated manifest verifier" in e["message"] for e in tr_data["entries"])

    # 6. TESTING -> PACKING -> READY_FOR_PULL -> Outbox -> Ack Pull -> DONE
    outbox_file = tmp_path / "ws" / "outbox" / f"{job_id}-outbox.agpack.zip"
    outbox_file.parent.mkdir(parents=True, exist_ok=True)
    outbox_file.write_bytes(b"PK_FAKE_ZIP_CONTENT")
    fake_sha = "a" * 64

    for st in ("TESTING", "PACKING"):
        assert client.post(f"/api/jobs/{job_id}/transition", json={"state": st}, headers=laptop_headers).status_code == 200

    assert (
        client.post(
            f"/api/jobs/{job_id}/transition",
            json={
                "state": "READY_FOR_PULL",
                "outbox_archive_path": str(outbox_file),
                "outbox_sha256": fake_sha,
            },
            headers=laptop_headers,
        ).status_code
        == 200
    )

    outbox_list = client.get("/api/jobs/outbox", headers=main_headers).json()
    assert outbox_list["count"] >= 1

    done_resp = client.post(
        f"/api/jobs/{job_id}/ack-pull",
        json={"verified_sha256": fake_sha},
        headers=main_headers,
    )
    assert done_resp.status_code == 200
    assert done_resp.json()["state"] == "DONE"


def test_wifi_strict_validation_power_hold_gates_shutdown_and_spa_root(tmp_path: Path) -> None:
    client, recorded_cmds, _ = _build_test_client(tmp_path)
    hub_auth = {"Authorization": "Bearer hub_bootstrap_secret_token_test"}

    # 1. Website SPA disajikan langsung di `/`
    root_html = client.get("/")
    assert root_html.status_code == 200
    assert "Head Control SPA" in root_html.text

    # 2. System metrics + 5 gates + Personal Vault SSD fallback status
    metrics = client.get("/api/system/metrics", headers=hub_auth).json()
    assert metrics["hub"]["storage"]["personal_vault"]["mode"] == "ssd_fallback_loopback"
    assert metrics["power"]["total_gates"] == 5

    # 3. Wi-Fi scan & flag-injection protection
    wifi_list = client.get("/api/network/wifi", headers=hub_auth).json()
    assert wifi_list["lan_priority"] == 100
    assert wifi_list["networks"][0]["ssid"] == "LabNet_5G"

    bad_wifi = client.post(
        "/api/network/wifi",
        json={"ssid": "--exploit-flag", "password": "pass"},
        headers=hub_auth,
    )
    assert bad_wifi.status_code == 400

    ok_wifi = client.post(
        "/api/network/wifi",
        json={"ssid": "Backup_2G", "password": "SafePassword123", "priority_slot": 2},
        headers=hub_auth,
    )
    assert ok_wifi.status_code == 200
    assert ok_wifi.json()["priority"] == 40

    # 4. Aktifkan Hold Shutdown -> Safe Shutdown Now wajib ditolak 409!
    hold_on = client.post(
        "/api/power/hold",
        json={"enabled": True, "reason": "Nightly compile"},
        headers=hub_auth,
    )
    assert hold_on.status_code == 200
    assert hold_on.json()["enabled"] is True

    sd_blocked = client.post("/api/power/shutdown", json={"force": False}, headers=hub_auth)
    assert sd_blocked.status_code == 409

    # Matikan Hold Shutdown -> Safe Shutdown Now diterima & memanggil systemctl poweroff
    client.post("/api/power/hold", json={"enabled": False}, headers=hub_auth)
    sd_ok = client.post("/api/power/shutdown", json={"force": False}, headers=hub_auth)
    assert sd_ok.status_code == 200
    assert any("poweroff" in cmd for cmd in recorded_cmds)


def test_remote_desktop_session_endpoint_and_ws_token_enforcement(tmp_path: Path) -> None:
    client, _, _ = _build_test_client(tmp_path)
    hub_auth = {"Authorization": "Bearer hub_bootstrap_secret_token_test"}

    # Tanpa token -> 401
    assert client.get("/api/devices/hub-k31am-test/remote-session").status_code == 401

    # Terbitkan sesi Remote Desktop jangka pendek untuk HUB_AGENT
    sess_resp = client.get("/api/devices/hub-k31am-test/remote-session", headers=hub_auth)
    assert sess_resp.status_code == 200
    sess_data = sess_resp.json()
    assert sess_data["device_id"] == "hub-k31am-test"
    assert sess_data["ttl_seconds"] == 300
    assert sess_data["session_token"].startswith("rds_")
    assert "/ws/remote/hub-k31am-test?session_token=" in sess_data["hub_proxy_ws_path"]

    # WebSocket proxy tanpa token valid wajib ditolak (close 4401)
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect) as ws_err:
        with client.websocket_connect("/ws/remote/hub-k31am-test?session_token=invalid_tok"):
            pass
    assert ws_err.value.code == 4401


def test_cancel_delete_handoff_zip_slip_and_auto_stack(tmp_path: Path) -> None:
    import hashlib
    import io
    import zipfile

    client, _, ntfy_messages = _build_test_client(tmp_path)
    hub_auth = {"Authorization": "Bearer hub_bootstrap_secret_token_test"}

    # 1. Buat job dengan stack='auto' ("Choose the Best") lalu cancel QUEUED -> CANCELLED -> DELETE
    j_auto = client.post(
        "/api/jobs",
        json={
            "project_name": "auto-choice-app",
            "target_device_id": "hub-k31am-test",
            "stack": "auto",
            "package_manager": "auto",
            "prompt": "Build optimal dashboard",
        },
        headers=hub_auth,
    )
    assert j_auto.status_code == 201
    auto_id = j_auto.json()["job_id"]
    assert j_auto.json()["stack"] == "auto"

    # PATCH /api/jobs/{job_id}/stack oleh Agent
    patch_st = client.patch(
        f"/api/jobs/{auto_id}/stack",
        json={"stack": "nodejs", "package_manager": "pnpm"},
        headers=hub_auth,
    )
    assert patch_st.status_code == 200
    assert patch_st.json()["stack"] == "nodejs"

    # Tidak boleh DELETE job yang masih QUEUED (wajib 409)
    assert client.delete(f"/api/jobs/{auto_id}", headers=hub_auth).status_code == 409

    # Cancel queue -> CANCELLED -> DELETE 200
    cancel_q = client.post(
        f"/api/jobs/{auto_id}/cancel",
        json={"reason": "No longer needed"},
        headers=hub_auth,
    )
    assert cancel_q.status_code == 200
    assert cancel_q.json()["state"] == "CANCELLED"
    assert client.delete(f"/api/jobs/{auto_id}", headers=hub_auth).status_code == 200

    # 2. Handoff upload: tolak Zip Slip & SHA-256 korup sebelum menyentuh inbox
    bad_zip_buf = io.BytesIO()
    with zipfile.ZipFile(bad_zip_buf, "w") as zf:
        zf.writestr("../evil.sh", "echo hacked\n")
    bad_zip_bytes = bad_zip_buf.getvalue()
    bad_zip_sha = hashlib.sha256(bad_zip_bytes).hexdigest()

    r_slip = client.post(
        "/api/jobs/handoff",
        data={"target_device_id": "hub-k31am-test", "archive_sha256": bad_zip_sha},
        files={"archive": ("slip.agpack.zip", bad_zip_bytes, "application/zip")},
        headers=hub_auth,
    )
    assert r_slip.status_code == 400
    assert "Zip Slip" in r_slip.json()["detail"]

    # Handoff upload valid
    good_buf = io.BytesIO()
    with zipfile.ZipFile(good_buf, "w") as zf:
        zf.writestr(
            "ag-manifest.json",
            json.dumps(
                {
                    "project_name": "halfway-app",
                    "stack": {"name": "auto", "package_manager": "auto"},
                    "antigravity_context": {"conversation_id": "conv-mid-123"},
                }
            ),
        )
        zf.writestr("README.md", "# Halfway\n")
    good_bytes = good_buf.getvalue()
    good_sha = hashlib.sha256(good_bytes).hexdigest()

    r_mismatch = client.post(
        "/api/jobs/handoff",
        data={"target_device_id": "hub-k31am-test", "archive_sha256": "0" * 64},
        files={"archive": ("ok.agpack.zip", good_bytes, "application/zip")},
        headers=hub_auth,
    )
    assert r_mismatch.status_code == 400

    r_handoff = client.post(
        "/api/jobs/handoff",
        data={
            "target_device_id": "hub-k31am-test",
            "archive_sha256": good_sha,
            "resume_prompt": "Resume task 3",
        },
        files={"archive": ("halfway.agpack.zip", good_bytes, "application/zip")},
        headers=hub_auth,
    )
    assert r_handoff.status_code == 201
    h_data = r_handoff.json()
    assert h_data["job_type"] == "handoff"
    assert h_data["source_conversation_id"] == "conv-mid-123"
    assert h_data["state"] == "QUEUED"

    # Transisi aktif -> Abort Job aktif -> memicu CANCELLED + notifikasi ntfy.sh
    assert client.post(
        f"/api/jobs/{h_data['job_id']}/transition",
        json={"state": "UNPACKING"},
        headers=hub_auth,
    ).status_code == 200
    abort_res = client.post(
        f"/api/jobs/{h_data['job_id']}/cancel",
        json={"reason": "Abort active job"},
        headers=hub_auth,
    )
    assert abort_res.status_code == 200
    assert abort_res.json()["state"] == "CANCELLED"
    assert any("Dibatalkan" in str(m.get("title", "")) for m in ntfy_messages)


def test_security_audit_no_shell_true_or_os_system_in_backend() -> None:
    src_dir = Path(__file__).resolve().parents[1] / "src" / "head_control_backend"
    py_files = list(src_dir.rglob("*.py"))
    assert len(py_files) >= 6

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen"}:
                    if isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                        pytest.fail(f"Terdeteksi os.{node.func.attr} terlarang di {py_file}")
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        pytest.fail(f"Terdeteksi shell=True terlarang di {py_file}")
