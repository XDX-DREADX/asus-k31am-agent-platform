"""
ag_worker.py — Orkestrator Siklus Job Antigravity GUI & Multi-Account Switchboard.

Alur Eksekusi Sekuensial:
1. `UNPACKING`             : `ag-unpack` (anti-Zip-Slip, verifikasi SHA-256 & zip -T, auto-hydration).
2. `UX_DESIGNING` (ops.)   : `ux_runner` (Google Stitch / UX Pilot) -> pastikan Playwright tertutup 100%.
3. `WAITING_PLAN_APPROVAL` : Gerbang persetujuan `implementation_plan.md` (+ alert `ntfy.sh`).
4. `CODING`                : Eksekusi Antigravity GUI pada X11 (`DISPLAY=:0`) dengan pemantauan
                             error kuota / HTTP 429 -> rotasi akun `ag-multi-account-switchboard`
                             (utamakan URI/konfigurasi native; fallback `wmctrl` + `xdotool` aman).
5. `TESTING`               : Menjalankan lint & unit test (khusus Flutter dibatasi ketat ke
                             `flutter analyze` & `flutter test` tanpa emulator!).
6. `PACKING` -> `READY_FOR_PULL`: `ag-pack` ke `/srv/ag/workspaces/outbox/` + alert `ntfy.sh`.

Dilarang menggunakan `shell=True` maupun `os.system`.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import NodeConfig
from .hub_client import HubClient
from .ux_healthcheck import find_lingering_chromium_profile_pids
from .ux_runner import UX_COMPLETE_MARKER_REL, UXSessionExpiredError, run_ux_design

QUOTA_429_REGEX = re.compile(
    r"(?:\bHTTP[/\s]*1\.[01]\s+429\b|\bstatus[=:\s]+429\b|\bError\s+429\b|"
    r"Too Many Requests|RESOURCE_EXHAUSTED|Quota exceeded|rateLimitExceeded)",
    re.IGNORECASE,
)

SAFE_ACCOUNT_ID_REGEX = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")


class WorkerExecutionError(Exception):
    """Kesalahan fatal selama eksekusi pipeline worker."""


class JobCancelledError(WorkerExecutionError):
    """Job dihentikan oleh operator melalui endpoint cancel/abort."""


@dataclass
class PlanDecision:
    approved: bool
    action: str = "approve"  # "approve" | "revise_ux" | "abort" | "cancel"
    feedback: str = ""


@dataclass
class JobSpec:
    job_id: str
    archive_path: Path
    expected_sha256: str | None = None
    source_url: str | None = None
    ux_provider: str = "stitch"
    ux_enabled_override: bool | None = None
    require_plan_approval_override: bool | None = None
    conversation_id: str | None = None
    job_type: str = "new_project"
    resume_prompt: str | None = None


@dataclass
class WorkerRunSummary:
    job_id: str
    final_state: str
    active_workspace: str
    outbox_archive: str | None = None
    outbox_sha256: str | None = None
    ux_bypassed: bool = True
    account_rotations: list[dict[str, str]] = field(default_factory=list)
    executed_test_commands: list[list[str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


# ------------------------------------------------------------------------------
# Multi-Account Switchboard (Rotasi Akun saat Kuota Habis / Error 429)
# ------------------------------------------------------------------------------
class MultiAccountSwitchboard:
    """
    Mengelola rotasi akun `ag-multi-account-switchboard` saat kuota habis / HTTP 429:
    1. Utamakan URI command / pembaruan file konfigurasi native tanpa menyentuh X11 input.
    2. Gunakan fallback `wmctrl` + `xdotool` yang tervalidasi ketat HANYA jika URI handler
       native tidak tersedia atau gagal dieksekusi.
    """

    def __init__(
        self,
        config: NodeConfig,
        accounts: list[str] | None = None,
        subprocess_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.config = config
        self._runner = subprocess_runner or subprocess.run
        self.state_file = config.gemini_home / "antigravity" / "switchboard_accounts.json"
        self.accounts: list[str] = self._load_accounts(accounts)
        self.active_index: int = self._load_active_index()
        self._rotations_in_current_job = 0

    def _load_accounts(self, explicit: list[str] | None) -> list[str]:
        raw_list: list[str] = []
        if explicit:
            raw_list = list(explicit)
        elif os.environ.get("AG_SWITCHBOARD_ACCOUNTS"):
            raw_list = [
                x.strip()
                for x in os.environ["AG_SWITCHBOARD_ACCOUNTS"].split(",")
                if x.strip()
            ]
        elif self.state_file.is_file():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                raw_list = [str(a).strip() for a in data.get("accounts", []) if str(a).strip()]
            except (OSError, json.JSONDecodeError):
                raw_list = []

        validated = [acc for acc in raw_list if SAFE_ACCOUNT_ID_REGEX.fullmatch(acc)]
        return validated

    def _load_active_index(self) -> int:
        if not self.accounts or not self.state_file.is_file():
            return 0
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            idx = int(data.get("active_index", 0))
            return idx % len(self.accounts)
        except (OSError, ValueError, json.JSONDecodeError):
            return 0

    def _persist_active_account(self, account_id: str, index: int) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "accounts": self.accounts,
            "active_index": index,
            "active_account": account_id,
        }
        self.state_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @staticmethod
    def is_quota_or_429_error(output_text: str, returncode: int | None = None) -> bool:
        if returncode == 429:
            return True
        return bool(QUOTA_429_REGEX.search(output_text or ""))

    def rotate_account(self) -> dict[str, str] | None:
        """
        Berpindah ke akun berikutnya. Mengembalikan metadata rotasi `{"account": ..., "method": ...}`
        atau `None` apabila tidak ada akun cadangan tersisa (seluruh pool sudah dicoba).
        """
        if len(self.accounts) <= 1:
            return None
        if self._rotations_in_current_job >= (len(self.accounts) - 1):
            return None

        next_idx = (self.active_index + 1) % len(self.accounts)
        next_account = self.accounts[next_idx]
        if not SAFE_ACCOUNT_ID_REGEX.fullmatch(next_account):
            raise WorkerExecutionError(f"ID akun switchboard tidak aman: {next_account!r}")

        self._persist_active_account(next_account, next_idx)
        self.active_index = next_idx
        self._rotations_in_current_job += 1

        # 1. UTAMAKAN URI Command / CLI Konfigurasi Native
        uri = f"vscode://ag-multi-account-switchboard/switch?account={next_account}"
        env = {**os.environ, "DISPLAY": self.config.x11_display}

        for candidate_bin, args_prefix in (
            ("antigravity", ["--open-url", uri]),
            ("xdg-open", [uri]),
        ):
            resolved_bin = shutil.which(candidate_bin)
            if resolved_bin:
                proc = self._runner(
                    [resolved_bin, *args_prefix],
                    env=env,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                if proc.returncode == 0:
                    return {"account": next_account, "method": "native_uri"}

        # 2. FALLBACK AMAN: wmctrl + xdotool (HANYA jika URI native tidak tersedia/gagal)
        wmctrl_bin = shutil.which("wmctrl")
        xdotool_bin = shutil.which("xdotool")
        if wmctrl_bin and xdotool_bin:
            focus_proc = self._runner(
                [wmctrl_bin, "-a", "Antigravity"],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            if focus_proc.returncode == 0:
                palette_cmd = f"AG Switchboard: Switch Account {next_account}"
                for step_argv in (
                    [xdotool_bin, "key", "--clearmodifiers", "ctrl+shift+p"],
                    [xdotool_bin, "type", "--clearmodifiers", "--delay", "20", palette_cmd],
                    [xdotool_bin, "key", "--clearmodifiers", "Return"],
                ):
                    self._runner(
                        step_argv,
                        env=env,
                        text=True,
                        capture_output=True,
                        check=False,
                    )
                return {"account": next_account, "method": "wmctrl_xdotool_fallback"}

        # 3. Jika GUI belum terbuka (akan membaca switchboard_accounts.json saat launch berikutnya)
        return {"account": next_account, "method": "native_config_file"}


# ------------------------------------------------------------------------------
# Bridge ke Scaffolder CLI (`ag-unpack` & `ag-pack`)
# ------------------------------------------------------------------------------
def _import_scaffolder_package() -> tuple[Callable[..., Any], Callable[..., Any]] | None:
    try:
        from ag_scaffolder.packer import pack_project  # type: ignore
        from ag_scaffolder.unpacker import unpack_project  # type: ignore

        return unpack_project, pack_project
    except ImportError:
        sibling_src = Path(__file__).resolve().parents[3] / "scaffolder-cli" / "src"
        if sibling_src.is_dir() and str(sibling_src) not in sys.path:
            sys.path.insert(0, str(sibling_src))
            try:
                from ag_scaffolder.packer import pack_project  # type: ignore
                from ag_scaffolder.unpacker import unpack_project  # type: ignore

                return unpack_project, pack_project
            except ImportError:
                return None
    return None


def invoke_ag_unpack(
    spec: JobSpec,
    active_workspace: Path,
    config: NodeConfig,
    subprocess_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    funcs = _import_scaffolder_package()
    if funcs is not None:
        unpack_fn, _ = funcs
        res = unpack_fn(
            archive_path=spec.archive_path,
            target_dir=active_workspace,
            gemini_home=config.gemini_home,
            expected_sha256=spec.expected_sha256,
            source_url=spec.source_url,
            job_id=spec.job_id,
            device_id=config.device_id,
            hub_url=config.hub_base_url,
            bearer_token=config.bearer_token,
            sqlite_db_path=config.sqlite_db_path if config.sqlite_db_path.is_file() else None,
            ntfy_topic=config.ntfy_topic,
            ntfy_server=config.ntfy_server,
            pkg_cache_root=config.workspaces_pkg_cache,
            subprocess_runner=subprocess_runner,
        )
        return res.to_dict()

    unpack_bin = shutil.which("ag-unpack")
    if not unpack_bin:
        raise WorkerExecutionError("Modul ag_scaffolder maupun binary 'ag-unpack' tidak ditemukan.")

    argv = [
        unpack_bin,
        str(spec.archive_path),
        str(active_workspace),
        "--gemini-home",
        str(config.gemini_home),
        "--job-id",
        spec.job_id,
        "--device-id",
        config.device_id,
        "--pkg-cache-root",
        str(config.workspaces_pkg_cache),
    ]
    if spec.expected_sha256:
        argv.extend(["--expected-sha256", spec.expected_sha256])
    if spec.source_url:
        argv.extend(["--source-url", spec.source_url])

    run_fn = subprocess_runner or subprocess.run
    proc = run_fn(argv, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise WorkerExecutionError(f"ag-unpack gagal (kode={proc.returncode}): {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def invoke_ag_pack(
    job_id: str,
    active_workspace: Path,
    outbox_archive: Path,
    config: NodeConfig,
    conversation_id: str | None = None,
    subprocess_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    funcs = _import_scaffolder_package()
    if funcs is not None:
        _, pack_fn = funcs
        res = pack_fn(
            workspace_root=active_workspace,
            output_archive=outbox_archive,
            gemini_home=config.gemini_home,
            conversation_id=conversation_id,
            job_id=job_id,
            source_device_id=config.device_id,
            subprocess_runner=subprocess_runner,
        )
        return res.to_dict()

    pack_bin = shutil.which("ag-pack")
    if not pack_bin:
        raise WorkerExecutionError("Modul ag_scaffolder maupun binary 'ag-pack' tidak ditemukan.")

    argv = [
        pack_bin,
        str(active_workspace),
        "--output",
        str(outbox_archive),
        "--gemini-home",
        str(config.gemini_home),
        "--job-id",
        job_id,
    ]
    if conversation_id:
        argv.extend(["--conversation-id", conversation_id])

    run_fn = subprocess_runner or subprocess.run
    proc = run_fn(argv, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise WorkerExecutionError(f"ag-pack gagal (kode={proc.returncode}): {proc.stderr.strip()}")
    return json.loads(proc.stdout)


# ------------------------------------------------------------------------------
#Penyusun Perintah Lint & Test (Flutter dikunci ketat TANPA Emulator!)
# ------------------------------------------------------------------------------
def build_safe_test_and_lint_commands(
    workspace_dir: Path,
    stack_name: str,
    package_manager: str,
) -> list[list[str]]:
    """
    Menghasilkan barisan perintah argv untuk fase `TESTING`:
    - Untuk `flutter`: DIBATASI KERAS hanya ke `flutter analyze` & `flutter test`
      (atau `dart analyze` & `dart test`) tanpa emulator / simulator!
    - Untuk `nodejs`: `<pm> run lint --if-present` & `<pm> test`.
    - Untuk `python`: `uv run pytest` atau `pytest` bila direktori/file test ada.
    """
    commands: list[list[str]] = []

    if stack_name == "flutter":
        bin_name = "flutter" if package_manager == "flutter" else "dart"
        commands.append([bin_name, "analyze"])
        if (workspace_dir / "test").is_dir():
            commands.append([bin_name, "test"])
        return commands

    if stack_name == "nodejs":
        pkg_json = workspace_dir / "package.json"
        scripts: dict[str, Any] = {}
        if pkg_json.is_file():
            try:
                scripts = dict(json.loads(pkg_json.read_text(encoding="utf-8")).get("scripts", {}))
            except (OSError, json.JSONDecodeError):
                scripts = {}

        pm_bin = "pnpm" if package_manager == "pnpm" else "npm"
        if "lint" in scripts:
            commands.append([pm_bin, "run", "lint"])
        if "test" in scripts:
            commands.append([pm_bin, "test"])
        return commands

    if stack_name == "python":
        has_tests = (workspace_dir / "tests").is_dir() or any(workspace_dir.glob("test_*.py"))
        if has_tests:
            if package_manager == "uv":
                commands.append(["uv", "run", "pytest"])
            else:
                commands.append(["pytest"])
        return commands

    return commands


# ------------------------------------------------------------------------------
# Worker Utama Antigravity GUI
# ------------------------------------------------------------------------------
class AntigravityJobWorker:
    """Menjalankan siklus hidup satu job dari QUEUED hingga READY_FOR_PULL."""

    def __init__(
        self,
        config: NodeConfig,
        hub_client: HubClient | None = None,
        switchboard: MultiAccountSwitchboard | None = None,
        ag_gui_runner: Callable[[Path, str, str], subprocess.CompletedProcess[str]] | None = None,
        ux_runner_fn: Callable[..., Any] | None = None,
        unpack_fn: Callable[..., dict[str, Any]] | None = None,
        pack_fn: Callable[..., dict[str, Any]] | None = None,
        subprocess_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        plan_poll_interval_sec: float = 5.0,
        plan_approval_timeout_sec: float = 86400.0,
    ) -> None:
        self.config = config
        self.hub = hub_client or HubClient(config)
        self._has_custom_runner = subprocess_runner is not None
        self._subprocess_runner = subprocess_runner or subprocess.run
        self.switchboard = switchboard or MultiAccountSwitchboard(
            config, subprocess_runner=self._subprocess_runner
        )
        self._ag_gui_runner = ag_gui_runner or self._default_antigravity_gui_runner
        self._ux_runner_fn = ux_runner_fn or run_ux_design
        self._unpack_fn = unpack_fn or invoke_ag_unpack
        self._pack_fn = pack_fn or invoke_ag_pack
        self._plan_poll_interval = plan_poll_interval_sec
        self._plan_timeout = plan_approval_timeout_sec

        self._plan_events: dict[str, threading.Event] = {}
        self._plan_decisions: dict[str, PlanDecision] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._active_procs: dict[str, subprocess.Popen[str]] = {}
        self._current_job_id: str | None = None
        self._lock = threading.Lock()

    def _get_cancel_event(self, job_id: str) -> threading.Event:
        with self._lock:
            ev = self._cancel_events.get(job_id)
            if ev is None:
                ev = threading.Event()
                self._cancel_events[job_id] = ev
            return ev

    def _is_cancelled(self, job_id: str) -> bool:
        return self._get_cancel_event(job_id).is_set()

    def _raise_if_cancelled(self, job_id: str) -> None:
        if self._is_cancelled(job_id):
            raise JobCancelledError(f"Job '{job_id}' dibatalkan oleh operator.")

    def cancel_job(self, job_id: str, reason: str = "Cancelled by operator") -> bool:
        """
        Menghentikan eksekusi job secara aman (tanpa shell=True):
        menandai cancel event, membangunkan plan approval gate, menghentikan subprocess
        aktif (Antigravity/test), serta membersihkan proses Playwright Chromium tersisa.
        """
        ev = self._get_cancel_event(job_id)
        ev.set()

        with self._lock:
            self._plan_decisions[job_id] = PlanDecision(
                approved=False, action="cancel", feedback=reason
            )
            plan_ev = self._plan_events.get(job_id)
            if plan_ev is not None:
                plan_ev.set()
            active_proc = self._active_procs.get(job_id)

        if active_proc is not None and active_proc.poll() is None:
            try:
                if os.name == "nt":
                    taskkill_bin = shutil.which("taskkill") or r"C:\Windows\System32\taskkill.exe"
                    subprocess.run(
                        [taskkill_bin, "/F", "/T", "/PID", str(active_proc.pid)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                else:
                    active_proc.terminate()
                active_proc.kill()
            except OSError:
                pass

        for pw_pid in find_lingering_chromium_profile_pids(self.config.chromium_ux_profile):
            try:
                os.kill(pw_pid, signal.SIGTERM)
            except OSError:
                pass
        return True

    def _run_cancellable_subprocess(
        self,
        argv: list[str],
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        job_id = self._current_job_id
        if self._has_custom_runner or not job_id:
            return self._subprocess_runner(
                argv,
                cwd=cwd,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )

        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        with self._lock:
            self._active_procs[job_id] = proc
        try:
            stdout_data, stderr_data = proc.communicate()
            return subprocess.CompletedProcess(
                argv,
                proc.returncode,
                stdout=stdout_data or "",
                stderr=stderr_data or "",
            )
        finally:
            with self._lock:
                if self._active_procs.get(job_id) is proc:
                    self._active_procs.pop(job_id, None)

    def submit_plan_decision(self, job_id: str, decision: PlanDecision) -> bool:
        """Dipanggil oleh endpoint lokal `node_agent.py` saat user menyetujui/merevisi plan."""
        with self._lock:
            self._plan_decisions[job_id] = decision
            ev = self._plan_events.get(job_id)
            if ev is not None:
                ev.set()
                return True
        return False

    def _default_antigravity_gui_runner(
        self,
        workspace_dir: Path,
        prompt: str,
        phase: str,
    ) -> subprocess.CompletedProcess[str]:
        """
        Menjalankan Antigravity pada sesi X11 (`DISPLAY=:0`) tanpa `shell=True`.
        """
        ag_bin = shutil.which("antigravity") or shutil.which("agy")
        if not ag_bin:
            raise WorkerExecutionError(
                "Binary 'antigravity' / 'agy' tidak ditemukan di PATH pada sesi X11."
            )
        env = {**os.environ, "DISPLAY": self.config.x11_display}
        argv = [ag_bin, "--workspace", str(workspace_dir), "--phase", phase, "--prompt", prompt]
        return self._run_cancellable_subprocess(
            argv,
            cwd=str(workspace_dir),
            env=env,
        )

    def _locate_or_generate_implementation_plan(
        self,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str | None,
        rotations_log: list[dict[str, str]],
    ) -> Path:
        candidates: list[Path] = [workspace_dir / "implementation_plan.md"]
        if conversation_id:
            for ag_root in sorted(self.config.gemini_home.glob("antigravity*")):
                candidates.append(ag_root / "brain" / conversation_id / "implementation_plan.md")

        for cand in candidates:
            if cand.is_file():
                return cand

        # Minta Antigravity menyusun implementation_plan.md terlebih dahulu
        self._execute_antigravity_with_429_rotation(
            workspace_dir=workspace_dir,
            prompt=f"Create implementation_plan.md for: {prompt}",
            phase="planning",
            rotations_log=rotations_log,
        )

        for cand in candidates:
            if cand.is_file():
                return cand

        # Pastikan file plan selalu ada untuk gerbang review apabila runner menulis ke stdout
        fallback_plan = workspace_dir / "implementation_plan.md"
        fallback_plan.write_text(
            f"# Implementation Plan\n\n## Task\n{prompt}\n",
            encoding="utf-8",
            newline="\n",
        )
        return fallback_plan

    def _wait_for_plan_approval(self, job_id: str) -> PlanDecision:
        with self._lock:
            existing = self._plan_decisions.pop(job_id, None)
            if existing is not None:
                return existing
            ev = threading.Event()
            self._plan_events[job_id] = ev

        deadline = time.monotonic() + self._plan_timeout
        try:
            while time.monotonic() < deadline:
                if ev.wait(timeout=self._plan_poll_interval):
                    with self._lock:
                        decision = self._plan_decisions.pop(job_id, None)
                    if decision is not None:
                        return decision

                # Cek juga ke Hub API bila persetujuan dicatat langsung di Hub DB
                try:
                    detail = self.hub.fetch_job_detail(job_id)
                    if detail.get("plan_approved_at") or detail.get("state") == "CODING":
                        return PlanDecision(approved=True, action="approve")
                    if detail.get("state") == "UX_DESIGNING":
                        return PlanDecision(approved=False, action="revise_ux")
                except Exception:
                    pass
        finally:
            with self._lock:
                self._plan_events.pop(job_id, None)

        raise WorkerExecutionError(
            f"Waktu tunggu persetujuan implementation_plan.md habis untuk job {job_id}."
        )

    def _execute_antigravity_with_429_rotation(
        self,
        workspace_dir: Path,
        prompt: str,
        phase: str,
        rotations_log: list[dict[str, str]],
    ) -> subprocess.CompletedProcess[str]:
        """
        Menjalankan Antigravity GUI dan memantau error kuota / 429.
        Bila terdeteksi 429, otomatis memutar akun via `MultiAccountSwitchboard`
        dan mengulang langkah secara mulus.
        """
        while True:
            proc = self._ag_gui_runner(workspace_dir, prompt, phase)
            combined_out = f"{proc.stdout or ''}\n{proc.stderr or ''}"

            if self.switchboard.is_quota_or_429_error(combined_out, proc.returncode):
                rotation = self.switchboard.rotate_account()
                if rotation is None:
                    raise UXSessionExpiredError("antigravity_all_accounts_quota_429")
                rotations_log.append(rotation)
                continue

            if proc.returncode != 0:
                raise WorkerExecutionError(
                    f"Eksekusi Antigravity ({phase}) gagal (kode={proc.returncode}): "
                    f"{combined_out.strip()[-400:]}"
                )
            return proc

    def _run_test_suite(
        self,
        workspace_dir: Path,
        stack_name: str,
        package_manager: str,
    ) -> tuple[bool, str, list[list[str]]]:
        cmds = build_safe_test_and_lint_commands(workspace_dir, stack_name, package_manager)
        executed: list[list[str]] = []
        env = {
            **os.environ,
            "CI": "true",
            "FLUTTER_SUPPRESS_ANALYTICS": "true",
        }

        for argv in cmds:
            resolved = shutil.which(argv[0]) or argv[0]
            full_cmd = [resolved, *argv[1:]]
            executed.append(list(argv))
            proc = self._run_cancellable_subprocess(
                full_cmd,
                cwd=str(workspace_dir),
                env=env,
            )
            if proc.returncode != 0:
                failure_log = f"Command {argv} failed:\n{proc.stdout or ''}\n{proc.stderr or ''}"
                return False, failure_log.strip()[-800:], executed

        return True, "", executed

    def _resolve_auto_stack(
        self,
        workspace_dir: Path,
        plan_text: str,
        prompt: str,
    ) -> tuple[str, str]:
        """Menentukan stack & package_manager konkret ketika mode awal adalah `auto`."""
        # 1. Cek file proyek di workspace apabila sudah terbentuk
        if (workspace_dir / "pubspec.yaml").is_file():
            txt = (workspace_dir / "pubspec.yaml").read_text(encoding="utf-8", errors="replace")
            return ("flutter", "flutter" if "flutter" in txt else "dart")
        if (workspace_dir / "package.json").is_file() or (workspace_dir / "pnpm-lock.yaml").is_file():
            pm = "pnpm" if (workspace_dir / "pnpm-lock.yaml").is_file() else "npm"
            return ("nodejs", pm)
        if (workspace_dir / "pyproject.toml").is_file() or (workspace_dir / "requirements.txt").is_file():
            pm = "uv" if (workspace_dir / "uv.lock").is_file() else "pip"
            return ("python", pm)

        # 2. Cari keputusan eksplisit di dalam implementation_plan.md
        combined = f"{plan_text}\n{prompt}".lower()
        for stack_opt, pm_opt in (
            ("nodejs", "pnpm"),
            ("nodejs", "npm"),
            ("python", "uv"),
            ("python", "pip"),
            ("flutter", "flutter"),
            ("flutter", "dart"),
        ):
            if f"{stack_opt}/{pm_opt}" in combined or (stack_opt in combined and pm_opt in combined):
                return (stack_opt, pm_opt)

        # 3. Heuristik kebutuhan proyek dari prompt
        if any(k in combined for k in ("flutter", "dart", "android", "ios", "mobile app")):
            return ("flutter", "flutter")
        if any(k in combined for k in ("react", "vite", "next", "typescript", "node", "tailwind", "dashboard")):
            return ("nodejs", "pnpm")
        return ("python", "uv")

    def _prepare_handoff_context(
        self,
        workspace_dir: Path,
        conversation_id: str | None,
        resume_prompt: str | None,
        base_prompt: str,
    ) -> str:
        """
        Menyinkronkan `task.md`, `implementation_plan.md`, dan `transcript.jsonl`
        dari `brain/<conversationId>/` ke workspace aktif agar job `handoff`
        langsung melanjutkan dari titik terakhir tanpa inisialisasi proyek baru.
        """
        brain_dirs: list[Path] = []
        if conversation_id:
            for ag_root in sorted(self.config.gemini_home.glob("antigravity*")):
                cand = ag_root / "brain" / conversation_id
                if cand.is_dir():
                    brain_dirs.append(cand)

        task_excerpt = ""
        transcript_tail = ""
        for bdir in brain_dirs:
            for fname in ("implementation_plan.md", "task.md"):
                src_f = bdir / fname
                dst_f = workspace_dir / fname
                if src_f.is_file() and not dst_f.is_file():
                    shutil.copy2(src_f, dst_f)

            if (bdir / "task.md").is_file():
                task_excerpt = (bdir / "task.md").read_text(encoding="utf-8", errors="replace")[:1000]
            tr_file = bdir / ".system_generated" / "logs" / "transcript.jsonl"
            if tr_file.is_file():
                lines = tr_file.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]
                transcript_tail = "\n".join(lines)[:800]

        if not task_excerpt and (workspace_dir / "task.md").is_file():
            task_excerpt = (workspace_dir / "task.md").read_text(encoding="utf-8", errors="replace")[:1000]

        parts = [
            "HANDOFF RESUME MODE: Continue existing project from last checkpoint without re-initializing.",
        ]
        if resume_prompt:
            parts.append(f"Operator Resume Instruction:\n{resume_prompt}")
        elif base_prompt:
            parts.append(f"Task Context:\n{base_prompt}")
        if task_excerpt:
            parts.append(f"Last task.md checkpoint:\n{task_excerpt}")
        if transcript_tail:
            parts.append(f"Recent transcript.jsonl lines:\n{transcript_tail}")
        return "\n\n".join(parts)

    def execute_job(self, spec: JobSpec) -> WorkerRunSummary:
        """Menjalankan seluruh fase state machine job secara sekuensial."""
        active_ws = (self.config.workspaces_active / spec.job_id).resolve()
        self.config.workspaces_active.mkdir(parents=True, exist_ok=True)
        self.config.workspaces_outbox.mkdir(parents=True, exist_ok=True)

        current_state = "QUEUED"
        rotations_log: list[dict[str, str]] = []
        executed_tests: list[list[str]] = []
        ux_was_bypassed = True
        self._current_job_id = spec.job_id

        def _transition(next_state: str, **kwargs: Any) -> None:
            nonlocal current_state
            self.hub.transition_job_state(
                job_id=spec.job_id,
                new_state=next_state,
                current_state=current_state,
                **kwargs,
            )
            current_state = next_state

        try:
            self._raise_if_cancelled(spec.job_id)

            # 1. UNPACKING
            _transition("UNPACKING")
            self._unpack_fn(spec, active_ws, self.config, self._subprocess_runner)
            self._raise_if_cancelled(spec.job_id)

            manifest_path = active_ws / "ag-manifest.json"
            if not manifest_path.is_file():
                _transition(
                    "FAILED_INTEGRITY_HALT",
                    error_code="MISSING_MANIFEST",
                    error_message="ag-manifest.json tidak ditemukan setelah ag-unpack.",
                )
                raise WorkerExecutionError("ag-manifest.json tidak ditemukan di dalam paket.")

            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            stack_name = str(manifest.get("stack", {}).get("name", "python"))
            package_manager = str(manifest.get("stack", {}).get("package_manager", "pip"))
            task_cfg = manifest.get("task", {})
            prompt = str(task_cfg.get("prompt", "Implement project requirements."))
            conv_id = spec.conversation_id or manifest.get("antigravity_context", {}).get(
                "conversation_id"
            )
            effective_job_type = (
                spec.job_type
                if spec.job_type == "handoff"
                else str(manifest.get("job_type", "new_project"))
            )
            effective_resume_prompt = spec.resume_prompt or task_cfg.get("resume_prompt")

            if effective_job_type == "handoff":
                prompt = self._prepare_handoff_context(
                    workspace_dir=active_ws,
                    conversation_id=conv_id,
                    resume_prompt=effective_resume_prompt,
                    base_prompt=prompt,
                )

            ux_enabled = (
                spec.ux_enabled_override
                if spec.ux_enabled_override is not None
                else bool(manifest.get("ux_design", {}).get("enabled", False))
            )
            require_approval = (
                spec.require_plan_approval_override
                if spec.require_plan_approval_override is not None
                else bool(task_cfg.get("require_plan_approval", True))
            )

            # Loop UX_DESIGNING <-> WAITING_PLAN_APPROVAL (mendukung revisi UX dari Main Device)
            while True:
                self._raise_if_cancelled(spec.job_id)

                # 2. UX_DESIGNING (opsional, bypass bila tidak dicentang atau design/.ux-complete ada)
                marker_exists = (active_ws / UX_COMPLETE_MARKER_REL).is_file()
                if ux_enabled and not marker_exists:
                    _transition("UX_DESIGNING")
                    try:
                        ux_res = self._ux_runner_fn(
                            workspace_dir=active_ws,
                            config=self.config,
                            ux_enabled=True,
                            prompt=prompt,
                            provider=spec.ux_provider,
                        )
                        ux_was_bypassed = bool(ux_res.bypassed)
                    except UXSessionExpiredError as exc:
                        _transition(
                            "SESSION_EXPIRED",
                            error_code="UX_SESSION_EXPIRED",
                            error_message=str(exc),
                        )
                        self.hub.send_ntfy_alert(
                            title="[AG-Job] SESSION_EXPIRED",
                            message=(
                                f"Job {spec.job_id} pada node {self.config.device_id} dijeda "
                                f"(SESSION_EXPIRED pada {exc.provider})."
                            ),
                            priority=4,
                            tags=["key", "warning"],
                        )
                        return WorkerRunSummary(
                            job_id=spec.job_id,
                            final_state="SESSION_EXPIRED",
                            active_workspace=str(active_ws),
                            ux_bypassed=False,
                            account_rotations=rotations_log,
                        )

                self._raise_if_cancelled(spec.job_id)

                # Pastikan 100% tidak ada proses Playwright Chromium tersisa sebelum GUI bekerja!
                lingering_pw = find_lingering_chromium_profile_pids(self.config.chromium_ux_profile)
                if lingering_pw:
                    raise WorkerExecutionError(
                        f"Proses Playwright masih aktif ({lingering_pw}); menolak menjalankan Antigravity GUI."
                    )

                # 3. Planning & Resolusi Stack `auto` + Gerbang Persetujuan implementation_plan.md
                plan_file: Path | None = None
                if require_approval or stack_name == "auto":
                    plan_prompt = (
                        f"{prompt}\n\n[AUTO-STACK] Determine the best stack & package manager "
                        "(nodejs/pnpm, python/uv, or flutter/flutter) and record it in implementation_plan.md."
                        if stack_name == "auto"
                        else prompt
                    )
                    try:
                        plan_file = self._locate_or_generate_implementation_plan(
                            workspace_dir=active_ws,
                            prompt=plan_prompt,
                            conversation_id=conv_id,
                            rotations_log=rotations_log,
                        )
                    except UXSessionExpiredError as exc:
                        if current_state == "UNPACKING":
                            _transition("CODING")
                        _transition(
                            "SESSION_EXPIRED",
                            error_code="ALL_ACCOUNTS_QUOTA_EXHAUSTED",
                            error_message=str(exc),
                        )
                        return WorkerRunSummary(
                            job_id=spec.job_id,
                            final_state="SESSION_EXPIRED",
                            active_workspace=str(active_ws),
                            account_rotations=rotations_log,
                        )

                    if stack_name == "auto" and plan_file is not None:
                        plan_txt = plan_file.read_text(encoding="utf-8", errors="replace")
                        resolved_st, resolved_pm = self._resolve_auto_stack(
                            active_ws, plan_txt, prompt
                        )
                        stack_name, package_manager = resolved_st, resolved_pm
                        if f"{resolved_st}/{resolved_pm}" not in plan_txt:
                            plan_file.write_text(
                                f"{plan_txt.rstrip()}\n\n## Selected Stack\n- `{resolved_st}/{resolved_pm}`\n",
                                encoding="utf-8",
                                newline="\n",
                            )
                        manifest.setdefault("stack", {})
                        manifest["stack"]["name"] = resolved_st
                        manifest["stack"]["package_manager"] = resolved_pm
                        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8", newline="\n")
                        self.hub.update_job_stack(spec.job_id, resolved_st, resolved_pm)

                if require_approval and plan_file is not None:
                    plan_excerpt = plan_file.read_text(encoding="utf-8", errors="replace")[:1200]
                    _transition("WAITING_PLAN_APPROVAL", plan_summary=plan_excerpt)
                    self.hub.send_ntfy_alert(
                        title="[AG-Job] Persetujuan Plan Diperlukan",
                        message=(
                            f"Job {spec.job_id} pada node {self.config.device_id} menunggu "
                            "persetujuan implementation_plan.md (WAITING_PLAN_APPROVAL)."
                        ),
                        priority=4,
                        tags=["clipboard", "hourglass"],
                    )

                    decision = self._wait_for_plan_approval(spec.job_id)
                    self._raise_if_cancelled(spec.job_id)
                    if not decision.approved and decision.action == "cancel":
                        raise JobCancelledError(decision.feedback or "Cancelled during plan gate")
                    if not decision.approved and decision.action == "revise_ux":
                        (active_ws / UX_COMPLETE_MARKER_REL).unlink(missing_ok=True)
                        ux_enabled = True
                        if decision.feedback:
                            prompt = f"{prompt}\n\nUX Revision Feedback: {decision.feedback}"
                        continue
                    if not decision.approved:
                        _transition(
                            "FAILED_INTEGRITY_HALT",
                            error_code="PLAN_REJECTED",
                            error_message="Rencana implementasi dibatalkan oleh pengguna.",
                        )
                        return WorkerRunSummary(
                            job_id=spec.job_id,
                            final_state="FAILED_INTEGRITY_HALT",
                            active_workspace=str(active_ws),
                            ux_bypassed=ux_was_bypassed,
                            account_rotations=rotations_log,
                        )

                break

            # 4. CODING & 5. TESTING (dengan maksimal 2x siklus auto-fix apabila test gagal)
            self._raise_if_cancelled(spec.job_id)
            _transition("CODING")
            coding_prompt = prompt
            max_test_fix_cycles = 2

            for cycle in range(max_test_fix_cycles + 1):
                self._raise_if_cancelled(spec.job_id)
                try:
                    self._execute_antigravity_with_429_rotation(
                        workspace_dir=active_ws,
                        prompt=coding_prompt,
                        phase="coding",
                        rotations_log=rotations_log,
                    )
                except UXSessionExpiredError as exc:
                    _transition(
                        "SESSION_EXPIRED",
                        error_code="ALL_ACCOUNTS_QUOTA_EXHAUSTED",
                        error_message=str(exc),
                    )
                    self.hub.send_ntfy_alert(
                        title="[AG-Job] Kuota Seluruh Akun Habis",
                        message=(
                            f"Job {spec.job_id} pada node {self.config.device_id} dijeda ke "
                            "SESSION_EXPIRED karena seluruh akun switchboard terkena limit 429."
                        ),
                        priority=4,
                        tags=["key", "warning"],
                    )
                    return WorkerRunSummary(
                        job_id=spec.job_id,
                        final_state="SESSION_EXPIRED",
                        active_workspace=str(active_ws),
                        ux_bypassed=ux_was_bypassed,
                        account_rotations=rotations_log,
                    )

                self._raise_if_cancelled(spec.job_id)
                _transition("TESTING")
                tests_ok, failure_detail, cmds_run = self._run_test_suite(
                    workspace_dir=active_ws,
                    stack_name=stack_name,
                    package_manager=package_manager,
                )
                executed_tests = cmds_run
                if tests_ok:
                    break

                if cycle < max_test_fix_cycles:
                    _transition("CODING")
                    coding_prompt = f"Fix failing lint/tests:\n{failure_detail}"
                else:
                    _transition(
                        "FAILED_INTEGRITY_HALT",
                        error_code="TESTS_FAILED_MAX_RETRIES",
                        error_message=failure_detail[:400],
                    )
                    self.hub.send_ntfy_alert(
                        title="[AG-Job] Pengujian Gagal",
                        message=(
                            f"Job {spec.job_id} pada node {self.config.device_id} berhenti karena "
                            "tes gagal melewati batas retry."
                        ),
                        priority=5,
                        tags=["rotating_light", "octagonal_sign"],
                    )
                    return WorkerRunSummary(
                        job_id=spec.job_id,
                        final_state="FAILED_INTEGRITY_HALT",
                        active_workspace=str(active_ws),
                        ux_bypassed=ux_was_bypassed,
                        account_rotations=rotations_log,
                        executed_test_commands=executed_tests,
                    )

            # 6. PACKING -> READY_FOR_PULL
            self._raise_if_cancelled(spec.job_id)
            _transition("PACKING")
            outbox_zip = self.config.workspaces_outbox / f"{spec.job_id}-outbox.agpack.zip"
            pack_info = self._pack_fn(
                spec.job_id,
                active_ws,
                outbox_zip,
                self.config,
                conv_id,
                self._subprocess_runner,
            )
            out_archive_str = str(pack_info["archive_path"])
            out_sha256_str = str(pack_info["archive_sha256"])

            _transition(
                "READY_FOR_PULL",
                outbox_archive_path=out_archive_str,
                outbox_sha256=out_sha256_str,
            )
            self.hub.send_ntfy_alert(
                title="[AG-Job] READY_FOR_PULL",
                message=(
                    f"Job {spec.job_id} pada node {self.config.device_id} telah selesai dikemas "
                    "dan berada di status READY_FOR_PULL."
                ),
                priority=3,
                tags=["package", "white_check_mark"],
            )

            return WorkerRunSummary(
                job_id=spec.job_id,
                final_state="READY_FOR_PULL",
                active_workspace=str(active_ws),
                outbox_archive=out_archive_str,
                outbox_sha256=out_sha256_str,
                ux_bypassed=ux_was_bypassed,
                account_rotations=rotations_log,
                executed_test_commands=executed_tests,
            )
        except JobCancelledError:
            try:
                _transition("CANCELLED", error_code="USER_CANCELLED", error_message="Aborted on node")
            except Exception:
                pass
            return WorkerRunSummary(
                job_id=spec.job_id,
                final_state="CANCELLED",
                active_workspace=str(active_ws),
                ux_bypassed=ux_was_bypassed,
                account_rotations=rotations_log,
                executed_test_commands=executed_tests,
            )
        finally:
            self._current_job_id = None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ag-worker",
        description="Jalankan satu siklus job Antigravity secara sekuensial.",
    )
    parser.add_argument("--job-id", required=True, help="ID job")
    parser.add_argument("--archive", type=Path, required=True, help="Path paket .agpack.zip di inbox")
    parser.add_argument("--expected-sha256", default=None, help="SHA-256 arsip inbox")
    parser.add_argument(
        "--ux-provider",
        choices=["stitch", "ux_pilot"],
        default="stitch",
        help="Penyedia otomasi UX bila diaktifkan",
    )
    parser.add_argument("--env-file", type=Path, default=None, help="Path ke /etc/ag/ag.env")
    args = parser.parse_args(argv)

    cfg = NodeConfig.from_env(args.env_file)
    worker = AntigravityJobWorker(cfg)
    summary = worker.execute_job(
        JobSpec(
            job_id=args.job_id,
            archive_path=args.archive,
            expected_sha256=args.expected_sha256,
            ux_provider=args.ux_provider,
        )
    )
    print(json.dumps(summary.to_dict(), indent=2))
    return 0 if summary.final_state == "READY_FOR_PULL" else 2


if __name__ == "__main__":
    sys.exit(main())
