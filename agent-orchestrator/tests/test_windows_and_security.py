"""
Unit test lintas-OS Windows (`netsh wlan`, `shutdown /s /t 0`, `psutil` telemetri)
serta audit AST monorepo untuk memastikan tidak ada `shell=True`, `os.system`,
atau `os.popen` di seluruh kode Python.
"""

from __future__ import annotations

import ast
import json
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from ag_orchestrator.config import NodeConfig
from ag_orchestrator.node_agent import NodeAgentState, build_agent_http_server
from ag_orchestrator.telemetry import (
    read_battery_status,
    read_cpu_metrics,
    read_memory_and_zram_metrics,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_windows_netsh_wifi_scan_switch_and_shutdown(tmp_path: Path) -> None:
    cfg = NodeConfig(
        device_id="win-worker-01",
        device_name="Win11-Spare-Laptop",
        device_role="LAPTOP_AGENT",
        os_type="windows",
        is_laptop=True,
        bearer_token="win_bearer_token_test_123",
        listen_host="127.0.0.1",
        listen_port=0,
        ssd_state_root=tmp_path / "ssd-state",
    )

    executed_argvs: list[list[str]] = []

    def fake_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        executed_argvs.append(list(argv))
        assert kwargs.get("shell") is not True
        joined = " ".join(argv).lower()
        if "show interfaces" in joined:
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout="    Name                   : Wi-Fi\n    SSID                   : Rumah_Utama_5G\n",
                stderr="",
            )
        if "show networks" in joined:
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout=(
                    "SSID 1 : Rumah_Utama_5G\n"
                    "    Authentication          : WPA2-Personal\n"
                    "    Signal                  : 91%\n"
                    "SSID 2 : Rumah_Cadangan\n"
                    "    Authentication          : WPA2-Personal\n"
                    "    Signal                  : 64%\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr="")

    state = NodeAgentState(
        config=cfg,
        subprocess_runner=fake_runner,
        proc_root=tmp_path / "no_proc",
        sys_root=tmp_path / "no_sys",
    )
    server = build_agent_http_server(state)
    host, port = server.server_address[:2]
    base_url = f"http://{host}:{port}"

    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        auth_headers = {
            "Authorization": "Bearer win_bearer_token_test_123",
            "Content-Type": "application/json",
        }

        # 1. Scan Wi-Fi via netsh wlan
        req_scan = urllib.request.Request(f"{base_url}/agent/v1/network/wifi", headers=auth_headers)
        with urllib.request.urlopen(req_scan, timeout=5) as resp:
            nets = json.loads(resp.read().decode("utf-8"))["networks"]
        assert len(nets) == 2
        assert nets[0] == {
            "in_use": True,
            "ssid": "Rumah_Utama_5G",
            "signal": 91,
            "security": "WPA2-Personal",
        }
        assert nets[1]["in_use"] is False

        # 2. Flag injection tetap ditolak 400
        req_bad = urllib.request.Request(
            f"{base_url}/agent/v1/network/wifi",
            data=json.dumps({"ssid": "--evil", "password": "pw"}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as err_400:
            urllib.request.urlopen(req_bad, timeout=5)
        assert err_400.value.code == 400

        # 3. Switch Wi-Fi dengan password -> add profile XML lalu hapus file XML sementara
        req_sw = urllib.request.Request(
            f"{base_url}/agent/v1/network/wifi",
            data=json.dumps({"ssid": "Rumah_Cadangan", "password": "SecretPass123"}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with urllib.request.urlopen(req_sw, timeout=5) as resp:
            assert json.loads(resp.read().decode("utf-8")) == {
                "connected": True,
                "ssid": "Rumah_Cadangan",
            }
        assert not (cfg.runtime_dir / "tmp_wlan_profile.xml").exists()
        assert any("add" in cmd and "profile" in cmd for cmd in executed_argvs)
        assert any("connect" in cmd and "name=Rumah_Cadangan" in cmd for cmd in executed_argvs)

        # 4. Shutdown Windows via shutdown /s /t 0 (setelah pastikan power_hold tidak aktif)
        req_sd = urllib.request.Request(
            f"{base_url}/agent/v1/power/shutdown",
            data=json.dumps({"force": False}).encode("utf-8"),
            headers=auth_headers,
            method="POST",
        )
        with urllib.request.urlopen(req_sd, timeout=5) as resp:
            assert resp.status == 202
        assert any("/s" in cmd and "/t" in cmd and "0" in cmd for cmd in executed_argvs)
    finally:
        server.shutdown()
        server.server_close()


def test_windows_psutil_telemetry_fallback(tmp_path: Path) -> None:
    cpu = read_cpu_metrics(proc_root=tmp_path / "missing_proc")
    mem = read_memory_and_zram_metrics(
        proc_root=tmp_path / "missing_proc",
        sys_root=tmp_path / "missing_sys",
    )
    bat = read_battery_status(is_laptop=True, sys_root=tmp_path / "missing_sys")

    assert cpu["cores"] >= 1
    assert 0.0 <= cpu["usage_pct"] <= 100.0
    assert mem["ram_total_mb"] >= 0
    assert "present" in bat


def test_monorepo_python_ast_forbids_shell_true_and_os_system() -> None:
    target_dirs = [
        REPO_ROOT / "scaffolder-cli",
        REPO_ROOT / "agent-orchestrator",
        REPO_ROOT / "head-control" / "backend",
        REPO_ROOT / "PrakosoDrive" / "backend",
        REPO_ROOT / "server-provisioning",
    ]
    violations: list[str] = []

    for base_dir in target_dirs:
        if not base_dir.is_dir():
            continue
        for py_file in base_dir.rglob("*.py"):
            if ".venv" in py_file.parts or "venv" in py_file.parts or "__pycache__" in py_file.parts:
                continue
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    # Tolak os.system(...) dan os.popen(...)
                    if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                        if node.func.value.id == "os" and node.func.attr in ("system", "popen"):
                            violations.append(f"{py_file}:{node.lineno} uses os.{node.func.attr}")
                    # Tolak keyword argument shell=True
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            violations.append(f"{py_file}:{node.lineno} passes shell=True")

    assert violations == [], f"Pelanggaran keamanan subprocess terdeteksi: {violations}"
