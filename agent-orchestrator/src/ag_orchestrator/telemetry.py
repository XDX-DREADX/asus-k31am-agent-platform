"""
Pengumpul metrik perangkat keras & sesi UX untuk Heartbeat 30 detik:
- CPU usage & load average
- RAM & ZRAM (`/proc/meminfo`, `/proc/swaps`, `/sys/block/zram*`)
- Suhu CPU/SoC (`/sys/class/thermal`, `/sys/class/hwmon`)
- Status baterai & charger (khusus `is_laptop=True`)
- Status sesi UX terakhir (`ux_session_health.json`)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

try:
    import psutil  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


def read_cpu_metrics(proc_root: Path = Path("/proc")) -> dict[str, Any]:
    cores = os.cpu_count() or 1
    load_1m = 0.0
    loadavg_file = proc_root / "loadavg"
    if loadavg_file.is_file():
        try:
            parts = loadavg_file.read_text(encoding="utf-8").split()
            load_1m = round(float(parts[0]), 2)
        except (OSError, ValueError, IndexError):
            load_1m = 0.0

    usage_pct = min(round((load_1m / max(cores, 1)) * 100.0, 1), 100.0)
    stat_file = proc_root / "stat"
    if stat_file.is_file():
        try:
            first_line = stat_file.read_text(encoding="utf-8").splitlines()[0]
            fields = [int(x) for x in first_line.split()[1:9]]
            if len(fields) >= 4:
                idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
                total = sum(fields)
                if total > 0:
                    usage_pct = round(((total - idle) / total) * 100.0, 1)
        except (OSError, ValueError, IndexError):
            pass
    elif psutil is not None:
        try:
            usage_pct = round(float(psutil.cpu_percent(interval=None)), 1)
            if load_1m == 0.0:
                load_1m = round((usage_pct / 100.0) * cores, 2)
        except Exception:
            pass

    return {
        "cores": cores,
        "load_1m": load_1m,
        "usage_pct": usage_pct,
    }


def read_memory_and_zram_metrics(
    proc_root: Path = Path("/proc"),
    sys_root: Path = Path("/sys"),
) -> dict[str, Any]:
    mem_total_kb = 0
    mem_avail_kb = 0
    swap_total_kb = 0
    swap_free_kb = 0

    meminfo_file = proc_root / "meminfo"
    if meminfo_file.is_file():
        try:
            for line in meminfo_file.read_text(encoding="utf-8").splitlines():
                if ":" not in line:
                    continue
                k, rest = line.split(":", 1)
                val_kb = int(rest.strip().split()[0])
                if k == "MemTotal":
                    mem_total_kb = val_kb
                elif k == "MemAvailable":
                    mem_avail_kb = val_kb
                elif k == "SwapTotal":
                    swap_total_kb = val_kb
                elif k == "SwapFree":
                    swap_free_kb = val_kb
        except (OSError, ValueError, IndexError):
            pass
    elif psutil is not None:
        try:
            vm = psutil.virtual_memory()
            sm = psutil.swap_memory()
            mem_total_kb = int(vm.total // 1024)
            mem_avail_kb = int(vm.available // 1024)
            swap_total_kb = int(sm.total // 1024)
            swap_free_kb = int(max(sm.total - sm.used, 0) // 1024)
        except Exception:
            pass

    ram_used_kb = max(mem_total_kb - mem_avail_kb, 0)
    ram_pct = round((ram_used_kb / mem_total_kb) * 100.0, 1) if mem_total_kb > 0 else 0.0

    zram_total_bytes = 0
    zram_used_bytes = 0

    # Cek /proc/swaps terlebih dahulu untuk partisi swap berbasis /dev/zram*
    swaps_file = proc_root / "swaps"
    if swaps_file.is_file():
        try:
            for line in swaps_file.read_text(encoding="utf-8").splitlines()[1:]:
                cols = line.split()
                if len(cols) >= 4 and "zram" in cols[0]:
                    zram_total_bytes += int(cols[2]) * 1024
                    zram_used_bytes += int(cols[3]) * 1024
        except (OSError, ValueError):
            pass

    # Fallback ke /sys/block/zram*/disksize & mm_stat jika /proc/swaps belum terbaca
    if zram_total_bytes == 0 and (sys_root / "block").is_dir():
        for zdir in sorted((sys_root / "block").glob("zram*")):
            try:
                disksize = int((zdir / "disksize").read_text(encoding="utf-8").strip())
                zram_total_bytes += disksize
                if (zdir / "mm_stat").is_file():
                    mm_cols = (zdir / "mm_stat").read_text(encoding="utf-8").split()
                    if mm_cols:
                        zram_used_bytes += int(mm_cols[0])
            except (OSError, ValueError):
                continue

    return {
        "ram_total_mb": mem_total_kb // 1024,
        "ram_used_mb": ram_used_kb // 1024,
        "ram_pct": ram_pct,
        "swap_total_mb": swap_total_kb // 1024,
        "swap_used_mb": max(swap_total_kb - swap_free_kb, 0) // 1024,
        "zram_total_mb": zram_total_bytes // (1024 * 1024),
        "zram_used_mb": zram_used_bytes // (1024 * 1024),
    }


def read_temperature_celsius(sys_root: Path = Path("/sys")) -> float | None:
    readings: list[float] = []

    thermal_dir = sys_root / "class" / "thermal"
    if thermal_dir.is_dir():
        for zone in sorted(thermal_dir.glob("thermal_zone*")):
            temp_file = zone / "temp"
            if not temp_file.is_file():
                continue
            try:
                raw = int(temp_file.read_text(encoding="utf-8").strip())
                celsius = raw / 1000.0 if raw > 200 else float(raw)
                if 0.0 < celsius < 130.0:
                    readings.append(celsius)
            except (OSError, ValueError):
                continue

    hwmon_dir = sys_root / "class" / "hwmon"
    if not readings and hwmon_dir.is_dir():
        for sensor in sorted(hwmon_dir.glob("hwmon*/temp*_input")):
            try:
                raw = int(sensor.read_text(encoding="utf-8").strip())
                celsius = raw / 1000.0 if raw > 200 else float(raw)
                if 0.0 < celsius < 130.0:
                    readings.append(celsius)
            except (OSError, ValueError):
                continue

    if not readings and psutil is not None and hasattr(psutil, "sensors_temperatures"):
        try:
            temps_map = psutil.sensors_temperatures() or {}
            for entries in temps_map.values():
                for entry in entries:
                    cur = getattr(entry, "current", None)
                    if cur is not None and 0.0 < float(cur) < 130.0:
                        readings.append(float(cur))
        except Exception:
            pass

    return round(max(readings), 1) if readings else None


def read_battery_status(
    is_laptop: bool,
    sys_root: Path = Path("/sys"),
) -> dict[str, Any]:
    if not is_laptop:
        return {"present": False, "percent": None, "charging": None, "ac_online": True}

    ps_root = sys_root / "class" / "power_supply"
    if not ps_root.is_dir():
        if psutil is not None and hasattr(psutil, "sensors_battery"):
            try:
                bat = psutil.sensors_battery()
                if bat is not None:
                    pct = max(0, min(100, int(round(float(bat.percent)))))
                    plugged = bool(bat.power_plugged) if bat.power_plugged is not None else None
                    return {
                        "present": True,
                        "percent": pct,
                        "charging": plugged,
                        "ac_online": plugged,
                    }
            except Exception:
                pass
        return {"present": False, "percent": None, "charging": None, "ac_online": None}

    capacities: list[int] = []
    charging = False
    ac_online: bool | None = None

    for ps_dir in sorted(ps_root.iterdir()):
        type_file = ps_dir / "type"
        if not type_file.is_file():
            continue
        try:
            ps_type = type_file.read_text(encoding="utf-8").strip()
        except OSError:
            continue

        if ps_type in ("Mains", "USB", "USB_PD", "USB_DCP", "USB_CDP"):
            online_file = ps_dir / "online"
            if online_file.is_file():
                try:
                    is_on = online_file.read_text(encoding="utf-8").strip() == "1"
                    ac_online = True if is_on else (ac_online or False)
                except OSError:
                    pass
        elif ps_type == "Battery":
            cap_file = ps_dir / "capacity"
            if cap_file.is_file():
                try:
                    cap = int(cap_file.read_text(encoding="utf-8").strip())
                    capacities.append(max(0, min(100, cap)))
                except (OSError, ValueError):
                    pass
            stat_file = ps_dir / "status"
            if stat_file.is_file():
                try:
                    st = stat_file.read_text(encoding="utf-8").strip()
                    if st in ("Charging", "Full"):
                        charging = True
                except OSError:
                    pass

    if not capacities:
        return {"present": False, "percent": None, "charging": None, "ac_online": ac_online}

    return {
        "present": True,
        "percent": min(capacities),
        "charging": charging,
        "ac_online": True if charging else ac_online,
    }


def read_ux_session_status(ux_health_file: Path) -> dict[str, Any]:
    if not ux_health_file.is_file():
        return {
            "overall_status": "UNVERIFIED",
            "stitch": "UNKNOWN",
            "ux_pilot": "UNKNOWN",
            "last_checked_at": None,
        }
    try:
        data = json.loads(ux_health_file.read_text(encoding="utf-8"))
        return {
            "overall_status": str(data.get("overall_status", "UNVERIFIED")),
            "stitch": str(data.get("stitch", "UNKNOWN")),
            "ux_pilot": str(data.get("ux_pilot", "UNKNOWN")),
            "last_checked_at": data.get("checked_at"),
        }
    except (OSError, json.JSONDecodeError):
        return {
            "overall_status": "ERROR",
            "stitch": "ERROR",
            "ux_pilot": "ERROR",
            "last_checked_at": None,
        }
