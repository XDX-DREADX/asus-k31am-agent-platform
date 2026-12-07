"""
Operasi Sistem, Penyimpanan Personal Vault, Wi-Fi (`nmcli`), & 5 Gerbang Safe-Idle.
Seluruh pemanggilan subprocess wajib menggunakan `shell=False` dan tanpa `os.system`.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .config import HubSettings
from .db import HubDatabase, utc_now_iso

MAX_SSID_BYTES = 32


class SystemOperationError(Exception):
    """Kesalahan validasi atau eksekusi operasi jaringan/daya."""


def validate_strict_wifi_input(value: str, field_name: str, max_len: int = 64) -> str:
    """Validasi ketat input SSID / password terhadap flag injection & control characters."""
    cleaned = value.strip()
    if not cleaned:
        raise SystemOperationError(f"Field '{field_name}' tidak boleh kosong.")
    if len(cleaned.encode("utf-8")) > max_len:
        raise SystemOperationError(f"Field '{field_name}' melebihi batas panjang {max_len} byte.")
    if cleaned.startswith("-"):
        raise SystemOperationError(
            f"Field '{field_name}' ditolak karena diawali '-' (proteksi argument injection)."
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise SystemOperationError(f"Field '{field_name}' mengandung karakter kontrol terlarang.")
    return cleaned


def _disk_usage_gb(target_path: Path, fallback_quota_gb: float | None = None) -> dict[str, Any]:
    probe = target_path if target_path.exists() else Path.cwd()
    try:
        usage = shutil.disk_usage(probe)
        total_gb = round(usage.total / (1024 ** 3), 1)
        used_gb = round(usage.used / (1024 ** 3), 1)
        free_gb = round(usage.free / (1024 ** 3), 1)
    except OSError:
        total_gb = fallback_quota_gb or 150.0
        used_gb = 0.0
        free_gb = total_gb

    if fallback_quota_gb is not None and total_gb <= 0:
        total_gb = fallback_quota_gb

    pct = round((used_gb / total_gb) * 100.0, 1) if total_gb > 0 else 0.0
    return {
        "total_gb": total_gb,
        "used_gb": used_gb,
        "free_gb": free_gb,
        "used_pct": pct,
    }


def detect_personal_vault_storage(
    settings: HubSettings,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """
    Mendeteksi status penyimpanan Personal Vault (`/srv/ag/personal`) pada HUB_AGENT:
    apakah menggunakan HDD fisik berlabel `AG_VAULT_HDD` (`HDD Mounted`) atau
    masih menggunakan sparse loopback image 150 GB di SSD (`SSD Fallback 150 GB Quota`).
    """
    exec_fn = runner or subprocess.run
    hdd_by_label = Path("/dev/disk/by-label/AG_VAULT_HDD")
    mount_source = ""

    findmnt_bin = shutil.which("findmnt")
    if findmnt_bin and settings.personal_vault_path.exists():
        proc = exec_fn(
            [findmnt_bin, "-n", "-o", "SOURCE", "--target", str(settings.personal_vault_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            mount_source = proc.stdout.strip()

    is_hdd = hdd_by_label.exists() and (
        not mount_source or ("loop" not in mount_source.lower())
    )
    if mount_source and ("sd" in mount_source or "AG_VAULT_HDD" in mount_source) and "loop" not in mount_source:
        is_hdd = True

    mode = "hdd_mounted" if is_hdd else "ssd_fallback_loopback"
    badge_label = "Vault: HDD Mounted" if is_hdd else "SSD Fallback 150 GB Quota"
    usage = _disk_usage_gb(
        settings.personal_vault_path,
        fallback_quota_gb=None if is_hdd else 150.0,
    )
    if not is_hdd and not mount_source:
        # Saat simulasi/belum di-mount di dev, tampilkan kuota kontrak 150 GB
        usage["quota_gb"] = 150.0

    return {
        "path": str(settings.personal_vault_path),
        "mode": mode,
        "badge_label": badge_label,
        "hdd_mounted": is_hdd,
        "mount_source": mount_source or ("/dev/disk/by-label/AG_VAULT_HDD" if is_hdd else "loopback:150G"),
        **usage,
    }


def collect_hub_local_telemetry(
    settings: HubSettings,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Mengumpulkan metrik perangkat keras Hub ASUS K31AM-J secara lintas-OS aman."""
    cores = os.cpu_count() or 2
    load_1m = 0.0
    load_5m = 0.0
    load_15m = 0.0
    if hasattr(os, "getloadavg"):
        try:
            l1, l5, l15 = os.getloadavg()  # type: ignore[attr-defined]
            load_1m, load_5m, load_15m = round(l1, 2), round(l5, 2), round(l15, 2)
        except OSError:
            pass

    cpu_pct = min(round((load_1m / max(cores, 1)) * 100.0, 1), 100.0)
    ram_total_mb = 8192
    ram_used_mb = 3200
    zram_total_mb = 4096
    zram_used_mb = 512
    temp_c: float | None = 48.0

    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            kv: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    kv[k.strip()] = int(v.strip().split()[0])
            total_kb = kv.get("MemTotal", 0)
            avail_kb = kv.get("MemAvailable", 0)
            if total_kb > 0:
                ram_total_mb = total_kb // 1024
                ram_used_mb = max(total_kb - avail_kb, 0) // 1024
        except (OSError, ValueError):
            pass

    swaps = Path("/proc/swaps")
    if swaps.is_file():
        try:
            zt, zu = 0, 0
            for line in swaps.read_text(encoding="utf-8").splitlines()[1:]:
                cols = line.split()
                if len(cols) >= 4 and "zram" in cols[0]:
                    zt += int(cols[2]) // 1024
                    zu += int(cols[3]) // 1024
            if zt > 0:
                zram_total_mb, zram_used_mb = zt, zu
        except (OSError, ValueError):
            pass

    tz0 = Path("/sys/class/thermal/thermal_zone0/temp")
    if tz0.is_file():
        try:
            raw_t = int(tz0.read_text(encoding="utf-8").strip())
            temp_c = round(raw_t / 1000.0 if raw_t > 200 else float(raw_t), 1)
        except (OSError, ValueError):
            pass

    ram_pct = round((ram_used_mb / max(ram_total_mb, 1)) * 100.0, 1)
    zram_pct = round((zram_used_mb / max(zram_total_mb, 1)) * 100.0, 1) if zram_total_mb else 0.0

    ssd_usage = _disk_usage_gb(settings.workspaces_active)
    vault_info = detect_personal_vault_storage(settings, runner=runner)

    ux_health_path = settings.runtime_dir / "ux_session_health.json"
    ux_health: dict[str, Any] = {
        "overall_status": "VALID",
        "stitch": "VALID",
        "ux_pilot": "VALID",
        "checked_at": None,
    }
    if ux_health_path.is_file():
        try:
            ux_health = json.loads(ux_health_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "cpu": {
            "model": "Intel Celeron J1800",
            "cores": cores,
            "usage_pct": cpu_pct,
            "load_avg": [load_1m, load_5m, load_15m],
            "temperature_c": temp_c,
        },
        "memory": {
            "ram_total_mb": ram_total_mb,
            "ram_used_mb": ram_used_mb,
            "ram_pct": ram_pct,
            "zram_total_mb": zram_total_mb,
            "zram_used_mb": zram_used_mb,
            "zram_pct": zram_pct,
        },
        "storage": {
            "ssd_workspaces": ssd_usage,
            "personal_vault": vault_info,
        },
        "ux_session": ux_health,
    }


def evaluate_five_shutdown_gates(
    settings: HubSettings,
    db: HubDatabase,
    local_telemetry: dict[str, Any] | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """
    Mengevaluasi status 5 Gerbang Safe-Idle Shutdown sesuai desain Head Control & kontrak:
    1. Agent Queue Idle      (0 job aktif di state UNPACKING/UX_DESIGNING/CODING/TESTING/PACKING)
    2. Rsync & SHA-256 Sync  (tidak ada transfer inbox/outbox aktif & tidak ada proses rsync/timeshift)
    3. Personal Vault I/O    (0 koneksi aktif SMB3 :445 / FileBrowser :8484)
    4. SSH / Tailscale TTY   (0 sesi SSH interaktif aktif :22)
    5. Thermal & Power Hold  (power_hold tidak aktif & suhu CPU nominal)
    """
    exec_fn = runner or subprocess.run
    telem = local_telemetry or collect_hub_local_telemetry(settings, runner=runner)

    with db.connect() as conn:
        active_jobs_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
              FROM jobs
             WHERE state IN ('UNPACKING', 'UX_DESIGNING', 'CODING', 'TESTING', 'PACKING')
            """
        ).fetchone()
        active_jobs_count = int(active_jobs_row["cnt"]) if active_jobs_row else 0

        pending_pull_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM jobs WHERE state = 'READY_FOR_PULL'"
        ).fetchone()
        pending_pulls = int(pending_pull_row["cnt"]) if pending_pull_row else 0

    power_hold_flag = bool(db.get_flag("power_hold", False))
    lock_file_exists = (
        Path("/run/ag/power_hold.lock").is_file()
        or (settings.runtime_dir / "power_hold.lock").is_file()
    )
    hold_active = power_hold_flag or lock_file_exists

    # Cek proses rsync/timeshift & koneksi jaringan via ss bila di Linux
    sync_busy = False
    pgrep_bin = shutil.which("pgrep")
    if pgrep_bin:
        p_sync = exec_fn(
            [pgrep_bin, "-x", "rsync|timeshift|apt|dpkg"],
            capture_output=True,
            text=True,
            check=False,
        )
        sync_busy = p_sync.returncode == 0

    ssh_conns = 0
    vault_conns = 0
    ss_bin = shutil.which("ss")
    if ss_bin:
        p_ssh = exec_fn(
            [ss_bin, "-Htan", "state", "established", "( sport = :22 )"],
            capture_output=True,
            text=True,
            check=False,
        )
        if p_ssh.returncode == 0:
            ssh_conns = len([ln for ln in p_ssh.stdout.splitlines() if ln.strip()])

        p_vault = exec_fn(
            [ss_bin, "-Htan", "state", "established", "( sport = :445 or sport = :8484 )"],
            capture_output=True,
            text=True,
            check=False,
        )
        if p_vault.returncode == 0:
            vault_conns = len([ln for ln in p_vault.stdout.splitlines() if ln.strip()])

    temp_c = telem["cpu"].get("temperature_c") or 48.0

    gates = [
        {
            "id": "agent_queue_idle",
            "short": "Jobs",
            "label": "Agent Queue Idle",
            "clean": active_jobs_count == 0,
            "detail": f"{active_jobs_count} active coding/UX jobs",
        },
        {
            "id": "rsync_sha256_sync",
            "short": "Sync",
            "label": "Rsync & SHA-256 Sync",
            "clean": not sync_busy,
            "detail": "Active rsync/backup running" if sync_busy else f"{pending_pulls} ready in outbox · Idle",
        },
        {
            "id": "personal_vault_io",
            "short": "Vault",
            "label": "Personal Vault I/O",
            "clean": vault_conns == 0,
            "detail": f"{vault_conns} active SMB3/FileBrowser handles",
        },
        {
            "id": "ssh_tailscale_sessions",
            "short": "SSH",
            "label": "SSH / Tailscale Sessions",
            "clean": ssh_conns == 0,
            "detail": f"{ssh_conns} interactive TTY locks",
        },
        {
            "id": "thermal_and_power_guard",
            "short": "Power",
            "label": "Thermal & Power Hold Guard",
            "clean": (not hold_active) and (temp_c < 85.0),
            "detail": "Hold Shutdown ACTIVE" if hold_active else f"{temp_c}°C nominal · Mains OK",
        },
    ]

    clean_count = sum(1 for g in gates if g["clean"])
    now_local = dt.datetime.now()
    hhmm = now_local.hour * 100 + now_local.minute
    in_night_window = hhmm >= 1900 or hhmm <= 530

    return {
        "schedule_window": "19:00 – 05:30",
        "in_active_window": in_night_window,
        "power_hold": hold_active,
        "clean_count": clean_count,
        "total_gates": 5,
        "all_clean": clean_count == 5,
        "gates": gates,
        "evaluated_at": utc_now_iso(),
    }


def _nmcli_command_prefix() -> list[str]:
    nmcli_bin = shutil.which("nmcli") or "/usr/bin/nmcli"
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        sudo_bin = shutil.which("sudo") or "/usr/bin/sudo"
        return [sudo_bin, "-n", nmcli_bin]
    return [nmcli_bin]


def scan_or_proxy_wifi(
    settings: HubSettings,
    target_device: dict[str, Any] | None = None,
    node_bearer_token: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Melihat status Wi-Fi & daftar SSID pada Hub lokal (`nmcli`) atau node Laptop Agent."""
    if (
        target_device
        and target_device.get("role") == "LAPTOP_AGENT"
        and target_device.get("tailscale_ip")
    ):
        ip = target_device["tailscale_ip"]
        url = f"http://{ip}:{settings.agent_daemon_port}/agent/v1/network/wifi"
        headers = {}
        if node_bearer_token:
            headers["Authorization"] = f"Bearer {node_bearer_token}"
        req = urllib.request.Request(url, method="GET", headers=headers)
        open_fn = http_opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return {
                    "device_id": target_device["device_id"],
                    "lan_priority": 100,
                    "wifi_priorities": [50, 40, 30],
                    "networks": data.get("networks", []),
                }
        except (OSError, urllib.error.URLError) as exc:
            raise SystemOperationError(f"Gagal menghubungi daemon Wi-Fi node '{ip}': {exc}") from exc

    exec_fn = runner or subprocess.run
    nmcli_exists = shutil.which("nmcli") is not None or runner is not None
    if not nmcli_exists:
        return {
            "device_id": settings.hub_device_id,
            "lan_priority": 100,
            "wifi_priorities": [50, 40, 30],
            "tailscale_ip": settings.tailscale_ip,
            "networks": [
                {"in_use": True, "ssid": "HomeNet_5G", "signal": 86, "security": "WPA2", "priority": 50},
                {"in_use": False, "ssid": "HomeNet_2G_Fallback", "signal": 74, "security": "WPA2", "priority": 40},
                {"in_use": False, "ssid": "Mobile_Hotspot_Backup", "signal": 60, "security": "WPA3", "priority": 30},
            ],
        }

    argv = [*_nmcli_command_prefix(), "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list"]
    proc = exec_fn(argv, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SystemOperationError(f"nmcli wifi list gagal: {(proc.stderr or proc.stdout).strip()}")

    networks: list[dict[str, Any]] = []
    for raw_line in (proc.stdout or "").splitlines():
        if not raw_line.strip():
            continue
        parts = [p.replace("\\:", ":") for p in re.split(r"(?<!\\):", raw_line, maxsplit=3)]
        while len(parts) < 4:
            parts.append("")
        in_use, ssid, sig, sec = parts[:4]
        if not ssid:
            continue
        try:
            sig_int = int(sig)
        except ValueError:
            sig_int = 0
        networks.append(
            {
                "in_use": in_use.strip() == "*",
                "ssid": ssid,
                "signal": sig_int,
                "security": sec,
            }
        )

    return {
        "device_id": settings.hub_device_id,
        "lan_priority": 100,
        "wifi_priorities": [50, 40, 30],
        "tailscale_ip": settings.tailscale_ip,
        "networks": networks,
    }


def switch_or_proxy_wifi(
    settings: HubSettings,
    ssid: str,
    password: str | None = None,
    priority_slot: int | None = None,
    target_device: dict[str, Any] | None = None,
    node_bearer_token: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """
    Mengganti SSID Wi-Fi secara aman menggunakan `subprocess.run(..., shell=False)`
    dengan validasi input ketat, atau meneruskan ke node Laptop Agent tujuan.
    """
    clean_ssid = validate_strict_wifi_input(ssid, "ssid", max_len=MAX_SSID_BYTES)
    clean_pw = validate_strict_wifi_input(password, "password", max_len=128) if password else None

    if priority_slot is not None and priority_slot not in (1, 2, 3):
        raise SystemOperationError("priority_slot Wi-Fi harus bernilai 1 (50), 2 (40), atau 3 (30).")

    if (
        target_device
        and target_device.get("role") == "LAPTOP_AGENT"
        and target_device.get("tailscale_ip")
    ):
        ip = target_device["tailscale_ip"]
        url = f"http://{ip}:{settings.agent_daemon_port}/agent/v1/network/wifi"
        headers = {"Content-Type": "application/json"}
        if node_bearer_token:
            headers["Authorization"] = f"Bearer {node_bearer_token}"
        payload_bytes = json.dumps({"ssid": clean_ssid, "password": clean_pw}).encode("utf-8")
        req = urllib.request.Request(url, data=payload_bytes, method="POST", headers=headers)
        open_fn = http_opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=12) as resp:
                return dict(json.loads(resp.read().decode("utf-8")))
        except (OSError, urllib.error.URLError) as exc:
            raise SystemOperationError(f"Gagal mengganti Wi-Fi pada node '{ip}': {exc}") from exc

    exec_fn = runner or subprocess.run
    argv = [*_nmcli_command_prefix(), "device", "wifi", "connect", clean_ssid]
    if clean_pw:
        argv.extend(["password", clean_pw])

    proc = exec_fn(argv, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SystemOperationError(
            f"nmcli connect gagal (kode={proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
        )

    if priority_slot is not None:
        prio_val = {1: "50", 2: "40", 3: "30"}[priority_slot]
        exec_fn(
            [
                *_nmcli_command_prefix(),
                "connection",
                "modify",
                clean_ssid,
                "connection.autoconnect",
                "yes",
                "connection.autoconnect-priority",
                prio_val,
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    return {
        "connected": True,
        "device_id": settings.hub_device_id,
        "ssid": clean_ssid,
        "priority": {1: 50, 2: 40, 3: 30}.get(priority_slot or 1, 50),
    }


def trigger_system_shutdown(
    settings: HubSettings,
    target_device: dict[str, Any] | None = None,
    force: bool = False,
    node_bearer_token: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Menjalankan `systemctl poweroff` secara aman (`shell=False`) pada Hub atau Laptop Agent."""
    if (
        target_device
        and target_device.get("role") == "LAPTOP_AGENT"
        and target_device.get("tailscale_ip")
    ):
        ip = target_device["tailscale_ip"]
        url = f"http://{ip}:{settings.agent_daemon_port}/agent/v1/power/shutdown"
        headers = {"Content-Type": "application/json"}
        if node_bearer_token:
            headers["Authorization"] = f"Bearer {node_bearer_token}"
        req = urllib.request.Request(
            url,
            data=json.dumps({"force": force}).encode("utf-8"),
            method="POST",
            headers=headers,
        )
        open_fn = http_opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=10) as resp:
                return dict(json.loads(resp.read().decode("utf-8")))
        except (OSError, urllib.error.URLError) as exc:
            raise SystemOperationError(f"Gagal mengirim sinyal shutdown ke node '{ip}': {exc}") from exc

    exec_fn = runner or subprocess.run
    systemctl_bin = shutil.which("systemctl") or "/usr/bin/systemctl"
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        sudo_bin = shutil.which("sudo") or "/usr/bin/sudo"
        argv = [sudo_bin, "-n", systemctl_bin, "poweroff"]
    else:
        argv = [systemctl_bin, "poweroff"]

    proc = exec_fn(argv, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SystemOperationError(
            f"Eksekusi systemctl poweroff gagal (kode={proc.returncode}): "
            f"{(proc.stderr or proc.stdout).strip()}"
        )
    return {"shutting_down": True, "device_id": settings.hub_device_id}
