"""
Unit test `node_agent.py` (`ag-node-daemon`):
- Pairing `--pair-token` ke Hub `/api/devices/pair`.
- Heartbeat 30 detik (status IDLE/BUSY, CPU, RAM/ZRAM, suhu, baterai laptop, sesi UX).
- Endpoint HTTP lokal terautentikasi Bearer Token (status, Wi-Fi scan/switch via nmcli
  tanpa shell=True, proteksi flag injection, dan graceful shutdown).
"""

from __future__ import annotations

import io
import json
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from ag_orchestrator.config import NodeConfig
from ag_orchestrator.hub_client import HubClient
from ag_orchestrator.node_agent import NodeAgentState, build_agent_http_server


def _create_fake_proc_and_sys(tmp_path: Path) -> tuple[Path, Path]:
    proc_dir = tmp_path / "fake_proc"
    sys_dir = tmp_path / "fake_sys"
    proc_dir.mkdir()
    sys_dir.mkdir()

    (proc_dir / "loadavg").write_text("0.42 0.30 0.25 1/180 1234\n", encoding="utf-8")
    (proc_dir / "stat").write_text("cpu  1000 50 300 8650 0 0 0 0 0 0\n", encoding="utf-8")
    (proc_dir / "meminfo").write_text(
        "MemTotal:        8192000 kB\n"
        "MemAvailable:    6144000 kB\n"
        "SwapTotal:       4096000 kB\n"
        "SwapFree:        3584000 kB\n",
        encoding="utf-8",
    )
    (proc_dir / "swaps").write_text(
        "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
        "/dev/zram0                              partition\t4096000\t\t512000\t\t100\n",
        encoding="utf-8",
    )

    tz0 = sys_dir / "class" / "thermal" / "thermal_zone0"
    tz0.mkdir(parents=True)
    (tz0 / "temp").write_text("51500\n", encoding="utf-8")

    ac0 = sys_dir / "class" / "power_supply" / "AC0"
    bat0 = sys_dir / "class" / "power_supply" / "BAT0"
    ac0.mkdir(parents=True)
    bat0.mkdir(parents=True)
    (ac0 / "type").write_text("Mains\n", encoding="utf-8")
    (ac0 / "online").write_text("1\n", encoding="utf-8")
    (bat0 / "type").write_text("Battery\n", encoding="utf-8")
    (bat0 / "capacity").write_text("78\n", encoding="utf-8")
    (bat0 / "status").write_text("Charging\n", encoding="utf-8")

    return proc_dir, sys_dir


def test_pairing_and_heartbeat_telemetry_payload(tmp_path: Path) -> None:
    proc_dir, sys_dir = _create_fake_proc_and_sys(tmp_path)

    cfg = NodeConfig(
        device_id="unpaired-laptop",
        device_name="ThinkPad Worker 01",
        device_role="LAPTOP_AGENT",
        is_laptop=True,
        tailscale_ip="100.64.0.12",
        hub_base_url="http://100.64.0.1:8765",
        ssd_state_root=tmp_path / "ssd-state",
        workspaces_inbox=tmp_path / "ws" / "inbox",
        workspaces_active=tmp_path / "ws" / "active",
        workspaces_outbox=tmp_path / "ws" / "outbox",
        workspaces_pkg_cache=tmp_path / "ws" / "pkg-cache",
    )
    cfg.runtime_dir.mkdir(parents=True, exist_ok=True)
    cfg.ux_health_file.write_text(
        json.dumps(
            {
                "overall_status": "VALID",
                "stitch": "VALID",
                "ux_pilot": "VALID",
                "checked_at": "2026-12-07T07:05:00Z",
            }
        ),
        encoding="utf-8",
    )

    hub_requests: list[tuple[str, dict[str, object]]] = []

    class DummyResp(io.BytesIO):
        status = 200

        def __enter__(self) -> "DummyResp":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def fake_opener(req: object, timeout: int = 10) -> DummyResp:
        url = getattr(req, "full_url")
        body = json.loads((getattr(req, "data") or b"{}").decode("utf-8"))
        hub_requests.append((url, body))
        if url.endswith("/api/devices/pair"):
            return DummyResp(
                json.dumps(
                    {
                        "device_id": "laptop-tp-01",
                        "role": "LAPTOP_AGENT",
                        "access_token": "issued_bearer_secret_token_01",
                        "heartbeat_interval_seconds": 30,
                    }
                ).encode("utf-8")
            )
        return DummyResp(b'{"ok": true}')

    hub = HubClient(cfg, http_opener=fake_opener)
    state = NodeAgentState(
        config=cfg,
        hub_client=hub,
        proc_root=proc_dir,
        sys_root=sys_dir,
    )

    assert state.bootstrap_pairing_if_needed("pair_tok_15min_valid") is True
    assert cfg.device_id == "laptop-tp-01"
    assert cfg.bearer_token == "issued_bearer_secret_token_01"
    assert cfg.credentials_file.is_file()

    hb = state.send_heartbeat_once()
    assert hb["status"] == "IDLE"
    assert hb["db_status"] == "ONLINE"
    assert hb["battery_pct"] == 78
    assert hb["battery"]["charging"] is True
    assert hb["metrics"]["temperature_c"] == 51.5
    assert hb["metrics"]["memory"]["ram_total_mb"] == 8000
    assert hb["metrics"]["memory"]["zram_total_mb"] == 4000
    assert hb["metrics"]["memory"]["zram_used_mb"] == 500
    assert hb["ux_session"]["overall_status"] == "VALID"


def test_authenticated_local_http_endpoints_wifi_and_shutdown(tmp_path: Path) -> None:
    proc_dir, sys_dir = _create_fake_proc_and_sys(tmp_path)
    cfg = NodeConfig(
        device_id="hub-k31am",
        device_role="HUB_AGENT",
        is_laptop=False,
        bearer_token="valid_node_bearer_token_123",
        listen_host="127.0.0.1",
        listen_port=0,  # ephemeral port
        ssd_state_root=tmp_path / "ssd-state",
    )

    executed_argvs: list[list[str]] = []

    def fake_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        executed_argvs.append(list(argv))
        if "list" in argv:
            stdout = "*:Rumah_Utama_5G:88:WPA2\n :Tetangga\\:Net:42:WPA2\n"
            return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr="")

    state = NodeAgentState(
        config=cfg,
        subprocess_runner=fake_runner,
        proc_root=proc_dir,
        sys_root=sys_dir,
    )
    server = build_agent_http_server(state)
    host, port = server.server_address[:2]
    base_url = f"http://{host}:{port}"

    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    try:
        # 1. Request tanpa Bearer token wajib ditolak 401
        req_unauth = urllib.request.Request(f"{base_url}/agent/v1/status")
        with pytest.raises(urllib.error.HTTPError) as err_401:
            urllib.request.urlopen(req_unauth, timeout=5)
        assert err_401.value.code == 401

        auth_headers = {
            "Authorization": "Bearer valid_node_bearer_token_123",
            "Content-Type": "application/json",
        }

        # 2. Scan Wi-Fi via nmcli
        req_scan = urllib.request.Request(
            f"{base_url}/agent/v1/network/wifi",
            headers=auth_headers,
            method="GET",
        )
        with urllib.request.urlopen(req_scan, timeout=5) as resp:
            wifi_data = json.loads(resp.read().decode("utf-8"))
        assert len(wifi_data["networks"]) == 2
        assert wifi_data["networks"][0] == {
            "in_use": True,
            "ssid": "Rumah_Utama_5G",
            "signal": 88,
            "security": "WPA2",
        }
        assert wifi_data["networks"][1]["ssid"] == "Tetangga:Net"

        # 3. Proteksi argument/flag injection pada switch Wi-Fi
        req_bad_wifi = urllib.request.Request(
            f"{base_url}/agent/v1/network/wifi",
            data=json.dumps({"ssid": "--malicious-flag", "password": "secret"}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as err_400:
            urllib.request.urlopen(req_bad_wifi, timeout=5)
        assert err_400.value.code == 400

        # 4. Switch Wi-Fi valid
        req_switch = urllib.request.Request(
            f"{base_url}/agent/v1/network/wifi",
            data=json.dumps({"ssid": "Rumah_Cadangan", "password": "StrongPassword99"}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with urllib.request.urlopen(req_switch, timeout=5) as resp:
            sw_res = json.loads(resp.read().decode("utf-8"))
        assert sw_res == {"connected": True, "ssid": "Rumah_Cadangan"}

        # 5. Shutdown ditolak (409 Conflict) ketika power_hold aktif
        cfg.runtime_dir.mkdir(parents=True, exist_ok=True)
        hold_file = cfg.runtime_dir / "power_hold.lock"
        hold_file.write_text("active", encoding="utf-8")

        req_sd_blocked = urllib.request.Request(
            f"{base_url}/agent/v1/power/shutdown",
            data=json.dumps({"force": False}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as err_409:
            urllib.request.urlopen(req_sd_blocked, timeout=5)
        assert err_409.value.code == 409

        # Lepas power_hold -> shutdown diterima (202 Accepted) dan memanggil systemctl poweroff
        hold_file.unlink()
        req_sd_ok = urllib.request.Request(
            f"{base_url}/agent/v1/power/shutdown",
            data=json.dumps({"force": False}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with urllib.request.urlopen(req_sd_ok, timeout=5) as resp:
            assert resp.status == 202
        assert any("poweroff" in cmd for cmd in executed_argvs)

        # 6. POST /local/jobs/{job_id}/cancel membebaskan worker ke IDLE
        req_cancel = urllib.request.Request(
            f"{base_url}/local/jobs/job_cancel_99/cancel",
            data=json.dumps({"reason": "Operator aborted"}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with urllib.request.urlopen(req_cancel, timeout=5) as resp:
            cancel_data = json.loads(resp.read().decode("utf-8"))
        assert cancel_data["cancelled"] is True
        assert cancel_data["job_id"] == "job_cancel_99"
        assert state.worker_status == "IDLE"
    finally:
        server.shutdown()
        server.server_close()
