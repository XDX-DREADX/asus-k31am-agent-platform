"""
node_agent.py — Daemon Node Eksekutor (`ag-node-daemon`) pada Sesi X11 (`DISPLAY=:0`).

Berjalan di ASUS K31AM-J (`HUB_AGENT`) maupun laptop bekas (`LAPTOP_AGENT`):
1. Mendukung pairing awal ke Hub memakai `--pair-token` (TTL 15 menit).
2. Mengirim heartbeat setiap 30 detik (`IDLE`/`BUSY`, CPU, RAM/ZRAM, suhu,
   status baterai jika laptop, dan status sesi UX).
3. Menyediakan HTTP endpoint lokal terautentikasi Bearer Token untuk:
   - Menerima instruksi job & sinyal persetujuan `implementation_plan.md`.
   - Scan & ganti jaringan Wi-Fi melalui `nmcli` (tanpa `shell=True`).
   - Trigger graceful shutdown melalui `systemctl poweroff` (tanpa `shell=True`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape as xml_escape

from .ag_worker import AntigravityJobWorker, JobSpec, PlanDecision, WorkerRunSummary
from .config import NodeConfig
from .hub_client import HubClient, HubClientError
from .telemetry import (
    read_battery_status,
    read_cpu_metrics,
    read_memory_and_zram_metrics,
    read_temperature_celsius,
    read_ux_session_status,
)

PENDING_PAIR_TOKEN_PATH = Path("/etc/ag/pending_pair_token")
WINDOWS_PENDING_PAIR_TOKEN_PATH = Path(r"C:\ag-platform\pending_pair_token")
SYSTEM_POWER_HOLD_LOCK = Path("/run/ag/power_hold.lock")
JOB_DECISION_ROUTE_RE = re.compile(r"^/agent/v1/jobs/([A-Za-z0-9._-]+)/plan-decision$")
LOCAL_JOB_CANCEL_RE = re.compile(r"^/(?:local|agent/v1)/jobs/([A-Za-z0-9._-]+)/cancel$")


class WifiCommandError(Exception):
    """Kesalahan validasi atau eksekusi perintah nmcli."""


def _validate_wifi_param(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise WifiCommandError(f"Parameter '{field_name}' tidak boleh kosong.")
    if cleaned.startswith("-"):
        raise WifiCommandError(f"Parameter '{field_name}' tidak boleh diawali karakter '-'.")
    if any(ord(ch) < 32 for ch in cleaned):
        raise WifiCommandError(f"Parameter '{field_name}' mengandung karakter kontrol terlarang.")
    return cleaned


class NodeAgentState:
    """State runtime thread-safe dari `ag-node-daemon`."""

    def __init__(
        self,
        config: NodeConfig,
        hub_client: HubClient | None = None,
        worker: AntigravityJobWorker | None = None,
        subprocess_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        proc_root: Path = Path("/proc"),
        sys_root: Path = Path("/sys"),
    ) -> None:
        self.config = config
        self.hub = hub_client or HubClient(config)
        self._runner = subprocess_runner or subprocess.run
        self.worker = worker or AntigravityJobWorker(
            config=config,
            hub_client=self.hub,
            subprocess_runner=self._runner,
        )
        self._proc_root = proc_root
        self._sys_root = sys_root

        self._lock = threading.Lock()
        self._active_job_id: str | None = None
        self._last_job_summary: dict[str, Any] | None = None
        self._shutting_down: bool = False
        self._stop_event = threading.Event()

    @property
    def worker_status(self) -> str:
        with self._lock:
            return "BUSY" if self._active_job_id is not None else "IDLE"

    @property
    def active_job_id(self) -> str | None:
        with self._lock:
            return self._active_job_id

    def is_power_hold_active(self) -> bool:
        user_hold = self.config.runtime_dir / "power_hold.lock"
        return SYSTEM_POWER_HOLD_LOCK.is_file() or user_hold.is_file()

    def build_heartbeat_payload(self) -> dict[str, Any]:
        """
        Menyusun payload heartbeat 30 detik yang mencakup status `IDLE`/`BUSY`,
        CPU, RAM/ZRAM, suhu, status baterai laptop, dan status sesi UX.
        """
        status_now = self.worker_status
        active_job = self.active_job_id
        cpu_info = read_cpu_metrics(proc_root=self._proc_root)
        mem_info = read_memory_and_zram_metrics(
            proc_root=self._proc_root,
            sys_root=self._sys_root,
        )
        temp_c = read_temperature_celsius(sys_root=self._sys_root)
        bat_info = read_battery_status(
            is_laptop=self.config.is_laptop,
            sys_root=self._sys_root,
        )
        ux_info = read_ux_session_status(self.config.ux_health_file)

        # Selaraskan status worker (`IDLE`/`BUSY`) sekaligus nilai kolom DB (`ONLINE`/`BUSY`)
        db_status = "SHUTTING_DOWN" if self._shutting_down else (
            "BUSY" if status_now == "BUSY" else "ONLINE"
        )

        return {
            "device_id": self.config.device_id,
            "name": self.config.device_name,
            "role": self.config.device_role,
            "os_type": self.config.os_type,
            "tailscale_ip": self.config.tailscale_ip,
            "remote_protocol": self.config.remote_protocol,
            "remote_port": self.config.remote_port,
            "remote_desktop_url": self.config.remote_desktop_url or None,
            "rustdesk_id": self.config.rustdesk_id or None,
            "status": status_now,  # "IDLE" | "BUSY"
            "db_status": db_status,  # "ONLINE" | "BUSY" | "SHUTTING_DOWN"
            "active_job_id": active_job,
            "is_laptop": self.config.is_laptop,
            "battery_pct": bat_info["percent"] if self.config.is_laptop else None,
            "battery": bat_info,
            "metrics": {
                "cpu": cpu_info,
                "memory": mem_info,
                "temperature_c": temp_c,
            },
            "ux_session": ux_info,
            "timestamp": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def _pending_pair_token_path(self) -> Path:
        if self.config.os_type == "windows":
            return WINDOWS_PENDING_PAIR_TOKEN_PATH
        return PENDING_PAIR_TOKEN_PATH

    def bootstrap_pairing_if_needed(self, explicit_pair_token: str | None = None) -> bool:
        token = (explicit_pair_token or "").strip()
        from_pending_file = False
        pending_path = self._pending_pair_token_path()
        if not token and pending_path.is_file():
            try:
                token = pending_path.read_text(encoding="utf-8").strip()
                from_pending_file = True
            except OSError:
                token = ""

        if not token:
            return False

        bat = read_battery_status(self.config.is_laptop, sys_root=self._sys_root)
        self.hub.pair_with_hub(pairing_token=token, battery_pct=bat["percent"])

        if from_pending_file:
            try:
                pending_path.unlink(missing_ok=True)
            except OSError:
                pass
        return True

    def verify_bearer_auth(self, auth_header: str | None) -> bool:
        expected = self.config.bearer_token.strip()
        if not expected or expected.startswith("CHANGE_ME_"):
            return False
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        supplied = auth_header[len("Bearer ") :].strip()
        return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))

    # --------------------------------------------------------------------------
    # Manajemen Eksekusi Job Sekuensial
    # --------------------------------------------------------------------------
    def dispatch_job_async(
        self,
        spec: JobSpec,
        run_synchronously: bool = False,
    ) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            if self._shutting_down:
                return False, {"error": "NODE_SHUTTING_DOWN"}
            if self._active_job_id is not None:
                return False, {
                    "error": "NODE_BUSY",
                    "active_job_id": self._active_job_id,
                }
            self._active_job_id = spec.job_id

        def _worker_target() -> None:
            try:
                summary: WorkerRunSummary = self.worker.execute_job(spec)
                with self._lock:
                    self._last_job_summary = summary.to_dict()
            except Exception as exc:
                with self._lock:
                    self._last_job_summary = {
                        "job_id": spec.job_id,
                        "final_state": "FAILED_INTEGRITY_HALT",
                        "error": str(exc),
                    }
            finally:
                with self._lock:
                    self._active_job_id = None

        if run_synchronously:
            _worker_target()
            return True, self._last_job_summary or {"job_id": spec.job_id}

        t = threading.Thread(
            target=_worker_target,
            name=f"ag-job-{spec.job_id}",
            daemon=True,
        )
        t.start()
        return True, {"accepted": True, "job_id": spec.job_id, "status": "BUSY"}

    def cancel_job(self, job_id: str, reason: str = "Cancelled by operator") -> dict[str, Any]:
        """Menghentikan job yang sedang berjalan pada node dan mengembalikan status ke IDLE."""
        self.worker.cancel_job(job_id, reason)
        deadline = dt.datetime.now(dt.timezone.utc).timestamp() + 2.0
        while dt.datetime.now(dt.timezone.utc).timestamp() < deadline:
            if self.active_job_id != job_id:
                break
            threading.Event().wait(0.05)
        with self._lock:
            if self._active_job_id == job_id:
                self._active_job_id = None
        return {
            "cancelled": True,
            "job_id": job_id,
            "status": self.worker_status,
        }

    # --------------------------------------------------------------------------
    # Operasi Wi-Fi Lintas-OS: `nmcli` (Linux) / `netsh wlan` (Windows)
    # --------------------------------------------------------------------------
    def _build_nmcli_argv(self, nmcli_args: list[str]) -> list[str]:
        nmcli_bin = shutil.which("nmcli") or "/usr/bin/nmcli"
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            sudo_bin = shutil.which("sudo") or "/usr/bin/sudo"
            return [sudo_bin, "-n", nmcli_bin, *nmcli_args]
        return [nmcli_bin, *nmcli_args]

    def _scan_wifi_windows(self) -> list[dict[str, Any]]:
        netsh_bin = shutil.which("netsh") or r"C:\Windows\System32\netsh.exe"
        active_ssid = ""
        iface_proc = self._runner(
            [netsh_bin, "wlan", "show", "interfaces"],
            text=True,
            capture_output=True,
            check=False,
        )
        if iface_proc.returncode == 0:
            for ln in (iface_proc.stdout or "").splitlines():
                m_act = re.match(r"^\s*SSID\s*:\s*(.+)$", ln)
                if m_act and not ln.strip().upper().startswith("BSSID"):
                    active_ssid = m_act.group(1).strip()
                    break

        proc = self._runner(
            [netsh_bin, "wlan", "show", "networks", "mode=bssid"],
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            raise WifiCommandError(
                f"Scan Wi-Fi netsh gagal (kode={proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
            )

        networks: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        for raw_line in (proc.stdout or "").splitlines():
            line = raw_line.strip()
            m_ssid = re.match(r"^SSID\s+\d+\s*:\s*(.*)$", line)
            if m_ssid:
                if current and current["ssid"]:
                    networks.append(current)
                ssid_val = m_ssid.group(1).strip()
                current = {
                    "in_use": bool(active_ssid and ssid_val == active_ssid),
                    "ssid": ssid_val,
                    "signal": 0,
                    "security": "",
                }
                continue
            if current is None:
                continue
            m_auth = re.match(r"^Authentication\s*:\s*(.+)$", line)
            if m_auth:
                current["security"] = m_auth.group(1).strip()
                continue
            m_sig = re.match(r"^Signal\s*:\s*(\d+)%", line)
            if m_sig and current["signal"] == 0:
                current["signal"] = int(m_sig.group(1))
        if current and current["ssid"]:
            networks.append(current)
        return networks

    def _switch_wifi_windows(self, clean_ssid: str, password: str | None) -> dict[str, Any]:
        netsh_bin = shutil.which("netsh") or r"C:\Windows\System32\netsh.exe"
        if password:
            clean_pw = _validate_wifi_param(password, "password")
            self.config.runtime_dir.mkdir(parents=True, exist_ok=True)
            profile_path = self.config.runtime_dir / "tmp_wlan_profile.xml"
            safe_ssid = xml_escape(clean_ssid)
            safe_pw = xml_escape(clean_pw)
            profile_xml = (
                '<?xml version="1.0"?>\n'
                '<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">\n'
                f"  <name>{safe_ssid}</name>\n"
                "  <SSIDConfig><SSID>"
                f"<name>{safe_ssid}</name>"
                "</SSID></SSIDConfig>\n"
                "  <connectionType>ESS</connectionType>\n"
                "  <connectionMode>auto</connectionMode>\n"
                "  <MSM><security>\n"
                "    <authEncryption><authentication>WPA2PSK</authentication>"
                "<encryption>AES</encryption><useOneX>false</useOneX></authEncryption>\n"
                "    <sharedKey><keyType>passPhrase</keyType><protected>false</protected>"
                f"<keyMaterial>{safe_pw}</keyMaterial></sharedKey>\n"
                "  </security></MSM>\n"
                "</WLANProfile>\n"
            )
            profile_path.write_text(profile_xml, encoding="utf-8")
            try:
                add_proc = self._runner(
                    [netsh_bin, "wlan", "add", "profile", f"filename={profile_path}", "user=current"],
                    text=True,
                    capture_output=True,
                    check=False,
                )
                if add_proc.returncode != 0:
                    raise WifiCommandError(
                        f"Gagal mendaftarkan profil Wi-Fi netsh untuk '{clean_ssid}': "
                        f"{(add_proc.stderr or add_proc.stdout).strip()}"
                    )
            finally:
                try:
                    profile_path.unlink(missing_ok=True)
                except OSError:
                    pass

        proc = self._runner(
            [netsh_bin, "wlan", "connect", f"name={clean_ssid}", f"ssid={clean_ssid}"],
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            raise WifiCommandError(
                f"Gagal menyambungkan Wi-Fi Windows ke '{clean_ssid}' (kode={proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()}"
            )
        return {"connected": True, "ssid": clean_ssid}

    def scan_wifi_networks(self, rescan: bool = False) -> list[dict[str, Any]]:
        if self.config.os_type == "windows":
            return self._scan_wifi_windows()

        args = ["-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list"]
        if rescan:
            args.extend(["--rescan", "yes"])
        proc = self._runner(
            self._build_nmcli_argv(args),
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            raise WifiCommandError(
                f"Scan Wi-Fi nmcli gagal (kode={proc.returncode}): {proc.stderr.strip()}"
            )

        networks: list[dict[str, Any]] = []
        for raw_line in (proc.stdout or "").splitlines():
            if not raw_line.strip():
                continue
            # nmcli -t me-escape ':' di dalam SSID sebagai '\:'; split pada ':' yang tidak di-escape
            parts = [p.replace("\\:", ":") for p in re.split(r"(?<!\\):", raw_line, maxsplit=3)]
            while len(parts) < 4:
                parts.append("")
            in_use_raw, ssid, signal_str, security = parts[:4]
            if not ssid:
                continue
            try:
                sig_val = int(signal_str)
            except ValueError:
                sig_val = 0
            networks.append(
                {
                    "in_use": in_use_raw.strip() == "*",
                    "ssid": ssid,
                    "signal": sig_val,
                    "security": security,
                }
            )
        return networks

    def switch_wifi_network(self, ssid: str, password: str | None = None) -> dict[str, Any]:
        clean_ssid = _validate_wifi_param(ssid, "ssid")
        if self.config.os_type == "windows":
            return self._switch_wifi_windows(clean_ssid, password)

        args = ["device", "wifi", "connect", clean_ssid]
        if password:
            clean_pw = _validate_wifi_param(password, "password")
            args.extend(["password", clean_pw])

        proc = self._runner(
            self._build_nmcli_argv(args),
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            raise WifiCommandError(
                f"Gagal menyambungkan Wi-Fi ke '{clean_ssid}' (kode={proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()}"
            )
        return {"connected": True, "ssid": clean_ssid}

    # --------------------------------------------------------------------------
    # Operasi Graceful Shutdown dari Hub (Tanpa shell=True)
    # --------------------------------------------------------------------------
    def request_shutdown(self, force: bool = False) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            busy_job = self._active_job_id
            hold_active = self.is_power_hold_active()
            if not force and (busy_job is not None or hold_active):
                return False, {
                    "error": "SHUTDOWN_BLOCKED",
                    "active_job_id": busy_job,
                    "power_hold": hold_active,
                }
            self._shutting_down = True

        if self.config.os_type == "windows":
            shutdown_bin = shutil.which("shutdown") or r"C:\Windows\System32\shutdown.exe"
            argv = [shutdown_bin, "/s", "/t", "0"]
        else:
            systemctl_bin = shutil.which("systemctl") or "/usr/bin/systemctl"
            if hasattr(os, "geteuid") and os.geteuid() != 0:
                sudo_bin = shutil.which("sudo") or "/usr/bin/sudo"
                argv = [sudo_bin, "-n", systemctl_bin, "poweroff"]
            else:
                argv = [systemctl_bin, "poweroff"]

        proc = self._runner(argv, text=True, capture_output=True, check=False)
        if proc.returncode != 0:
            with self._lock:
                self._shutting_down = False
            return False, {
                "error": "POWEROFF_COMMAND_FAILED",
                "detail": (proc.stderr or proc.stdout).strip(),
            }
        return True, {"shutting_down": True, "device_id": self.config.device_id}

    # --------------------------------------------------------------------------
    # Loop Periodik Heartbeat 30 Detik
    # --------------------------------------------------------------------------
    def send_heartbeat_once(self) -> dict[str, Any]:
        payload = self.build_heartbeat_payload()
        self.hub.send_heartbeat(payload)
        return payload

    def start_heartbeat_thread(self) -> threading.Thread:
        interval = max(5, int(self.config.heartbeat_interval_seconds))

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.send_heartbeat_once()
                except HubClientError:
                    pass
                self._stop_event.wait(timeout=interval)

        t = threading.Thread(target=_loop, name="ag-heartbeat-loop", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop_event.set()


def build_agent_http_server(state: NodeAgentState) -> ThreadingHTTPServer:
    """Membuat HTTP server lokal terautentikasi Bearer Token untuk kontrol node."""

    class AgentRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            # Hindari spam log stdout untuk setiap request health/poll
            return

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            encoded = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _require_auth(self) -> bool:
            auth_hdr = self.headers.get("Authorization")
            if not state.verify_bearer_auth(auth_hdr):
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "UNAUTHORIZED"})
                return False
            return True

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = int(self.headers.get("Content-Length", "0") or "0")
            if raw_len <= 0:
                return {}
            data = self.rfile.read(min(raw_len, 2 * 1024 * 1024))
            return dict(json.loads(data.decode("utf-8")))

        def do_GET(self) -> None:  # noqa: N802
            if not self._require_auth():
                return

            path_only = self.path.split("?", 1)[0]
            if path_only == "/agent/v1/status":
                self._send_json(HTTPStatus.OK, state.build_heartbeat_payload())
                return

            if path_only == "/agent/v1/network/wifi":
                rescan = "rescan=true" in self.path.lower()
                try:
                    nets = state.scan_wifi_networks(rescan=rescan)
                    self._send_json(HTTPStatus.OK, {"networks": nets})
                except WifiCommandError as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._require_auth():
                return

            path_only = self.path.split("?", 1)[0]
            try:
                body = self._read_json_body()
            except (ValueError, json.JSONDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "INVALID_JSON"})
                return

            # 1. Instruksi eksekusi job baru dari Hub
            if path_only == "/agent/v1/jobs":
                job_id = str(body.get("job_id", "")).strip()
                archive_raw = body.get("archive_path")
                source_url = body.get("source_url")
                if not job_id or (not archive_raw and not source_url):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "job_id dan archive_path/source_url wajib diisi."},
                    )
                    return

                archive_path = (
                    Path(str(archive_raw))
                    if archive_raw
                    else (state.config.workspaces_inbox / f"{job_id}.agpack.zip")
                )
                spec = JobSpec(
                    job_id=job_id,
                    archive_path=archive_path,
                    expected_sha256=body.get("expected_sha256"),
                    source_url=source_url,
                    ux_provider=str(body.get("ux_provider", "stitch")),
                    ux_enabled_override=body.get("ux_enabled"),
                    require_plan_approval_override=body.get("require_plan_approval"),
                    conversation_id=body.get("conversation_id"),
                    job_type=str(body.get("job_type", "new_project")),
                    resume_prompt=body.get("resume_prompt"),
                )
                ok, info = state.dispatch_job_async(spec)
                self._send_json(
                    HTTPStatus.ACCEPTED if ok else HTTPStatus.CONFLICT,
                    info,
                )
                return

            # 2b. Pembatalan / Abort Job aktif (`POST /local/jobs/{job_id}/cancel`)
            match_cancel = LOCAL_JOB_CANCEL_RE.fullmatch(path_only)
            if match_cancel:
                target_job_id = match_cancel.group(1)
                reason = str(body.get("reason", "Cancelled by operator"))
                res = state.cancel_job(target_job_id, reason=reason)
                self._send_json(HTTPStatus.OK, res)
                return
            match_decision = JOB_DECISION_ROUTE_RE.fullmatch(path_only)
            if match_decision:
                target_job_id = match_decision.group(1)
                approved = bool(body.get("approved", False))
                action = str(body.get("action", "approve" if approved else "abort"))
                feedback = str(body.get("feedback", ""))
                delivered = state.worker.submit_plan_decision(
                    target_job_id,
                    PlanDecision(approved=approved, action=action, feedback=feedback),
                )
                self._send_json(
                    HTTPStatus.OK,
                    {"job_id": target_job_id, "delivered": delivered, "action": action},
                )
                return

            # 3. Ganti / sambungkan jaringan Wi-Fi
            if path_only == "/agent/v1/network/wifi":
                ssid = str(body.get("ssid", ""))
                password = body.get("password")
                try:
                    res = state.switch_wifi_network(
                        ssid=ssid,
                        password=str(password) if password is not None else None,
                    )
                    self._send_json(HTTPStatus.OK, res)
                except WifiCommandError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            # 4. Trigger shutdown dari Hub
            if path_only == "/agent/v1/power/shutdown":
                force = bool(body.get("force", False))
                ok, res = state.request_shutdown(force=force)
                self._send_json(
                    HTTPStatus.ACCEPTED if ok else HTTPStatus.CONFLICT,
                    res,
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})

    return ThreadingHTTPServer((state.config.listen_host, state.config.listen_port), AgentRequestHandler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ag-node-daemon",
        description="Daemon Agent Orchestrator (HUB_AGENT & LAPTOP_AGENT) pada sesi X11 DISPLAY=:0.",
    )
    parser.add_argument("--env-file", type=Path, default=None, help="Path ke /etc/ag/ag.env")
    parser.add_argument(
        "--pair-token",
        default=None,
        help="Pairing token sekali pakai (TTL 15 menit) untuk registrasi awal ke Hub.",
    )
    parser.add_argument("--hub-url", default=None, help="Override URL Control Plane Hub (:8765)")
    parser.add_argument("--port", type=int, default=None, help="Override port lokal daemon (:8766)")
    parser.add_argument(
        "--pair-only",
        action="store_true",
        help="Hanya jalankan proses pairing lalu keluar.",
    )
    args = parser.parse_args(argv)

    cfg = NodeConfig.from_env(args.env_file)
    if args.hub_url:
        cfg.hub_base_url = args.hub_url.rstrip("/")
    if args.port is not None:
        cfg.listen_port = args.port

    os.environ.setdefault("DISPLAY", cfg.x11_display)
    state = NodeAgentState(config=cfg)

    if args.pair_token or state._pending_pair_token_path().is_file():
        try:
            paired = state.bootstrap_pairing_if_needed(args.pair_token)
            if paired:
                print(
                    f"[ag-node-daemon] Pairing ke Hub berhasil (device_id={cfg.device_id}, role={cfg.device_role})."
                )
        except HubClientError as exc:
            print(f"[ag-node-daemon][ERROR] Pairing gagal: {exc}", file=sys.stderr)
            if args.pair_only or args.pair_token:
                return 1

    if args.pair_only:
        return 0

    state.start_heartbeat_thread()
    server = build_agent_http_server(state)
    print(
        f"[ag-node-daemon] Aktif pada {cfg.listen_host}:{cfg.listen_port} "
        f"(DISPLAY={cfg.x11_display}, role={cfg.device_role}, heartbeat={cfg.heartbeat_interval_seconds}s)"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
