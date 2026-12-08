"""
Unit test `ag_worker.py` & audit keamanan AST:
- Alur penuh: `ag-unpack` -> UX -> gerbang persetujuan `implementation_plan.md` (+ `ntfy.sh`)
  -> eksekusi Antigravity GUI -> rotasi akun `MultiAccountSwitchboard` saat HTTP 429
  (utamakan URI native, fallback `wmctrl` + `xdotool` bila URI tidak tersedia)
  -> pengujian (khusus Flutter dibatasi ke `flutter analyze` & `flutter test` tanpa emulator)
  -> `ag-pack` ke `outbox/` + alert `READY_FOR_PULL`.
- Audit AST seluruh kode sumber `agent-orchestrator` bebas `shell=True` dan `os.system`.
"""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

# Tambahkan scaffolder-cli/src ke sys.path agar pengujian memakai ag-pack & ag-unpack nyata
REPO_ROOT = Path(__file__).resolve().parents[2]
SCAFFOLDER_SRC = REPO_ROOT / "scaffolder-cli" / "src"
if str(SCAFFOLDER_SRC) not in sys.path:
    sys.path.insert(0, str(SCAFFOLDER_SRC))

from ag_scaffolder.packer import pack_project  # noqa: E402

from ag_orchestrator.ag_worker import (  # noqa: E402
    AntigravityJobWorker,
    JobSpec,
    MultiAccountSwitchboard,
    PlanDecision,
    build_safe_test_and_lint_commands,
)
from ag_orchestrator.config import NodeConfig  # noqa: E402
from ag_orchestrator.hub_client import HubClient  # noqa: E402


def test_flutter_test_commands_strictly_exclude_emulator(tmp_path: Path) -> None:
    fl_ws = tmp_path / "flutter_project"
    (fl_ws / "test").mkdir(parents=True)
    (fl_ws / "pubspec.yaml").write_text(
        "name: client_apk\ndependencies:\n  flutter:\n    sdk: flutter\n",
        encoding="utf-8",
    )

    cmds = build_safe_test_and_lint_commands(fl_ws, "flutter", "flutter")
    assert cmds == [["flutter", "analyze"], ["flutter", "test"]]
    for cmd in cmds:
        assert "emulator" not in " ".join(cmd).lower()
        assert "-d" not in cmd


def test_multi_account_switchboard_prefers_native_uri_and_falls_back_to_wmctrl_xdotool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = NodeConfig(
        device_id="hub-k31am",
        gemini_home=tmp_path / "gemini_home",
        x11_display=":0",
    )
    executed: list[list[str]] = []

    def fake_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        executed.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    # Skenario A: Binary `antigravity` tersedia -> WAJIB pakai native_uri, BUKAN wmctrl/xdotool
    monkeypatch.setattr(
        "ag_orchestrator.ag_worker.shutil.which",
        lambda name: f"/usr/bin/{name}" if name in ("antigravity", "wmctrl", "xdotool") else None,
    )
    sb_native = MultiAccountSwitchboard(
        cfg,
        accounts=["acc-alpha", "acc-beta", "acc-gamma"],
        subprocess_runner=fake_runner,
    )
    rot1 = sb_native.rotate_account()
    assert rot1 == {"account": "acc-beta", "method": "native_uri"}
    assert any("--open-url" in cmd for cmd in executed)
    assert not any("xdotool" in cmd[0] for cmd in executed)

    # Skenario B: URI native tidak tersedia, wmctrl + xdotool tersedia -> fallback aman
    executed.clear()
    monkeypatch.setattr(
        "ag_orchestrator.ag_worker.shutil.which",
        lambda name: f"/usr/bin/{name}" if name in ("wmctrl", "xdotool") else None,
    )
    rot2 = sb_native.rotate_account()
    assert rot2 == {"account": "acc-gamma", "method": "wmctrl_xdotool_fallback"}
    assert executed[0] == ["/usr/bin/wmctrl", "-a", "Antigravity"]
    assert any("ctrl+shift+p" in cmd for cmd in executed)

    # Skenario C: Seluruh 3 akun sudah dicoba dalam job ini -> kembalikan None (cegah infinite loop)
    assert sb_native.rotate_account() is None


def test_full_ag_worker_pipeline_with_plan_approval_429_rotation_and_outbox_pack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Buat proyek Flutter sumber & kemas dengan `ag-pack` asli ke inbox/
    src_proj = tmp_path / "src_flutter_app"
    (src_proj / "lib").mkdir(parents=True)
    (src_proj / "test").mkdir(parents=True)
    (src_proj / "pubspec.yaml").write_text(
        "name: ag_mobile_demo\ndependencies:\n  flutter:\n    sdk: flutter\n",
        encoding="utf-8",
    )
    (src_proj / "lib" / "main.dart").write_text("void main() {}\n", encoding="utf-8")
    (src_proj / "test" / "widget_test.dart").write_text("void main() {}\n", encoding="utf-8")

    inbox_dir = tmp_path / "srv_ag" / "workspaces" / "inbox"
    active_dir = tmp_path / "srv_ag" / "workspaces" / "active"
    outbox_dir = tmp_path / "srv_ag" / "workspaces" / "outbox"
    pkg_cache_dir = tmp_path / "srv_ag" / "workspaces" / "pkg-cache"
    ssd_dir = tmp_path / "srv_ag" / "ssd-state"

    def noop_proc_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr="")

    packed = pack_project(
        workspace_root=src_proj,
        output_archive=inbox_dir / "job_fl_01.agpack.zip",
        gemini_home=tmp_path / "src_gemini",
        job_id="job_fl_01",
        require_plan_approval=True,
        ux_design_enabled=False,
        subprocess_runner=noop_proc_runner,
    )

    cfg = NodeConfig(
        device_id="laptop-worker-02",
        device_role="LAPTOP_AGENT",
        is_laptop=True,
        hub_base_url="http://100.64.0.1:8765",
        bearer_token="worker_bearer_tok",
        workspaces_inbox=inbox_dir,
        workspaces_active=active_dir,
        workspaces_outbox=outbox_dir,
        workspaces_pkg_cache=pkg_cache_dir,
        ssd_state_root=ssd_dir,
        gemini_home=tmp_path / "node_gemini",
        ntfy_enabled=True,
        ntfy_topic="ag_worker_topic_random_24chars_minimum_ok",
    )

    transitions_recorded: list[str] = []
    ntfy_titles: list[str] = []

    class DummyHTTPResp(io.BytesIO):
        status = 200

        def __enter__(self) -> "DummyHTTPResp":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def fake_opener(req: object, timeout: int = 10) -> DummyHTTPResp:
        url = getattr(req, "full_url")
        raw = (getattr(req, "data") or b"{}").decode("utf-8")
        data = json.loads(raw) if raw.strip() else {}
        if "/transition" in url:
            transitions_recorded.append(str(data["state"]))
        elif "ntfy.sh" in url:
            ntfy_titles.append(str(data["title"]))
        return DummyHTTPResp(b'{"ok": true}')

    monkeypatch.setattr(
        "ag_orchestrator.ag_worker.shutil.which",
        lambda name: f"/usr/bin/{name}" if name in ("antigravity", "flutter") else None,
    )

    hub = HubClient(cfg, http_opener=fake_opener)
    switchboard = MultiAccountSwitchboard(
        cfg,
        accounts=["acc-primary", "acc-backup"],
        subprocess_runner=noop_proc_runner,
    )

    coding_attempts = 0

    def fake_ag_gui_runner(
        ws_dir: Path, prompt: str, phase: str
    ) -> subprocess.CompletedProcess[str]:
        nonlocal coding_attempts
        if phase == "planning":
            (ws_dir / "implementation_plan.md").write_text(
                "# Implementation Plan\n- Build clean Flutter widgets\n",
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(["antigravity"], 0, stdout="Plan ready", stderr="")

        coding_attempts += 1
        if coding_attempts == 1:
            # Simulasikan error kuota HTTP 429 pada akun pertama!
            return subprocess.CompletedProcess(
                ["antigravity"],
                1,
                stdout="",
                stderr="Error 429: RESOURCE_EXHAUSTED - Quota exceeded for current account",
            )

        # Setelah rotasi ke acc-backup, coding sukses
        (ws_dir / "lib" / "feature.dart").write_text("class Feature {}\n", encoding="utf-8")
        return subprocess.CompletedProcess(["antigravity"], 0, stdout="Coding done", stderr="")

    worker = AntigravityJobWorker(
        config=cfg,
        hub_client=hub,
        switchboard=switchboard,
        ag_gui_runner=fake_ag_gui_runner,
        subprocess_runner=noop_proc_runner,
        plan_poll_interval_sec=0.05,
    )

    # Setujui implementation_plan.md secara asinkron begitu job menyentuh WAITING_PLAN_APPROVAL
    def _auto_approver() -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if "WAITING_PLAN_APPROVAL" in transitions_recorded:
                worker.submit_plan_decision("job_fl_01", PlanDecision(approved=True, action="approve"))
                return
            time.sleep(0.02)

    approver_thread = threading.Thread(target=_auto_approver, daemon=True)
    approver_thread.start()

    summary = worker.execute_job(
        JobSpec(
            job_id="job_fl_01",
            archive_path=Path(packed.archive_path),
            expected_sha256=packed.archive_sha256,
        )
    )
    approver_thread.join(timeout=2.0)

    # Verifikasi urutan penuh state machine sesuai shared/contract.yaml
    assert transitions_recorded == [
        "UNPACKING",
        "WAITING_PLAN_APPROVAL",
        "CODING",
        "TESTING",
        "PACKING",
        "READY_FOR_PULL",
    ]
    assert summary.final_state == "READY_FOR_PULL"

    # Verifikasi rotasi akun 429 terjadi tepat 1x via native_uri ke acc-backup
    assert summary.account_rotations == [{"account": "acc-backup", "method": "native_uri"}]

    # Verifikasi pengujian Flutter hanya flutter analyze & flutter test tanpa emulator
    assert summary.executed_test_commands == [["flutter", "analyze"], ["flutter", "test"]]

    # Verifikasi paket outbox & .sha256 terbentuk dan alert ntfy terkirim
    assert summary.outbox_archive is not None
    assert Path(summary.outbox_archive).is_file()
    assert Path(f"{summary.outbox_archive}.sha256").is_file()
    assert "[AG-Job] Persetujuan Plan Diperlukan" in ntfy_titles
    assert "[AG-Job] READY_FOR_PULL" in ntfy_titles


def test_ag_worker_handoff_resume_and_auto_stack_resolution(tmp_path: Path) -> None:
    src_ws = tmp_path / "handoff_src"
    src_ws.mkdir()
    (src_ws / "notes.md").write_text("Build REST API with pytest.\n", encoding="utf-8")

    src_gemini = tmp_path / "handoff_gemini"
    conv_id = "conv-handoff-01"
    brain_dir = src_gemini / "antigravity" / "brain" / conv_id
    brain_dir.mkdir(parents=True)
    (brain_dir / "task.md").write_text("- [x] Setup repo\n- [ ] Build endpoints\n", encoding="utf-8")
    (brain_dir / "implementation_plan.md").write_text(
        "# Plan\nSelected Stack: python/uv\n", encoding="utf-8"
    )

    packed = pack_project(
        workspace_root=src_ws,
        output_archive=tmp_path / "handoff.agpack.zip",
        gemini_home=src_gemini,
        conversation_id=conv_id,
        job_id="job_handoff_01",
        override_stack="auto",
        override_pm="auto",
        require_plan_approval=False,
    )

    cfg = NodeConfig(
        device_id="hub-k31am",
        device_role="HUB_AGENT",
        bearer_token="tok_handoff",
        workspaces_inbox=tmp_path / "ws" / "inbox",
        workspaces_active=tmp_path / "ws" / "active",
        workspaces_outbox=tmp_path / "ws" / "outbox",
        workspaces_pkg_cache=tmp_path / "ws" / "pkg-cache",
        ssd_state_root=tmp_path / "ssd-state",
        gemini_home=tmp_path / "worker_gemini",
        ntfy_enabled=False,
    )

    stack_updates: list[tuple[str, str]] = []
    prompts_seen: list[str] = []

    class DummyHub(HubClient):
        def transition_job_state(self, job_id: str, new_state: str, current_state: str | None = None, **kwargs: object) -> None:
            return

        def update_job_stack(self, job_id: str, stack: str, package_manager: str) -> None:
            stack_updates.append((stack, package_manager))

        def send_ntfy_alert(self, title: str, message: str, priority: int = 3, tags: list[str] | None = None) -> bool:
            return True

    def fake_gui(ws: Path, prompt: str, phase: str) -> subprocess.CompletedProcess[str]:
        prompts_seen.append(prompt)
        (ws / "pyproject.toml").write_text('[project]\nname="app"\n', encoding="utf-8")
        return subprocess.CompletedProcess(["antigravity"], 0, stdout="OK", stderr="")

    def fake_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, stdout="OK", stderr="")

    worker = AntigravityJobWorker(
        config=cfg,
        hub_client=DummyHub(cfg),
        ag_gui_runner=fake_gui,
        subprocess_runner=fake_runner,
    )
    summary = worker.execute_job(
        JobSpec(
            job_id="job_handoff_01",
            archive_path=Path(packed.archive_path),
            expected_sha256=packed.archive_sha256,
            job_type="handoff",
            resume_prompt="Finish endpoint tests",
            require_plan_approval_override=False,
        )
    )

    assert summary.final_state == "READY_FOR_PULL"
    assert stack_updates == [("python", "uv")]
    assert any("HANDOFF RESUME" in p and "Finish endpoint tests" in p for p in prompts_seen)
    manifest_after = json.loads((Path(summary.active_workspace) / "ag-manifest.json").read_text(encoding="utf-8"))
    assert manifest_after["stack"]["name"] == "python"
    assert manifest_after["stack"]["package_manager"] == "uv"


def test_security_audit_no_shell_true_or_os_system_in_agent_orchestrator() -> None:
    """Audit AST: pastikan 0 penggunaan `shell=True` maupun `os.system` / `os.popen`."""
    src_dir = Path(__file__).resolve().parents[1] / "src" / "ag_orchestrator"
    py_files = list(src_dir.rglob("*.py"))
    assert len(py_files) >= 7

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
