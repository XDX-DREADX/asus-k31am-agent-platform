#!/usr/bin/env python3
"""
ag_storage_resolver.py — Penyelesai Topologi Penyimpanan Personal Vault (HUB_AGENT)

Tugas:
1. Membaca `storage-topology.yaml` dan memverifikasi keberadaan HDD berlabel `AG_VAULT_HDD`.
2. Jika `AG_VAULT_HDD` belum tersedia, membuat sparse loopback image ext4 berkuota
   150 GB di SSD (`/srv/ag/.vault-loopback/personal-vault-150g.img`) dan me-mount ke
   `/srv/ag/personal`.
3. Jika `AG_VAULT_HDD` tersedia (dan tidak ada override loopback aktif), memetakan
   `LABEL=AG_VAULT_HDD` ke `/srv/ag/personal`.
4. Memperbarui blok terkelola di `/etc/fstab` secara idempotent.
5. Menegakkan isolasi izin: `ag-vault:ag-vault` (0750) serta memastikan user
   Antigravity (`ag-agent`) TIDAK memiliki izin tulis ke `/srv/ag/personal`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import grp
    import pwd
except ImportError:  # Memungkinkan uji sintaks/CLI di Windows Main Device
    grp = None  # type: ignore[assignment]
    pwd = None  # type: ignore[assignment]

DEFAULT_TOPOLOGY_PATHS = [
    Path("/etc/ag/storage-topology.yaml"),
    Path(__file__).resolve().parent / "storage-topology.yaml",
]

FSTAB_PATH = Path("/etc/fstab")


def load_topology(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Memuat storage-topology.yaml menggunakan PyYAML atau fallback default kontrak."""
    candidates = [config_path] if config_path else DEFAULT_TOPOLOGY_PATHS
    selected: Optional[Path] = None
    for candidate in candidates:
        if candidate and candidate.is_file():
            selected = candidate
            break

    if selected is None:
        raise FileNotFoundError(
            f"Tidak dapat menemukan storage-topology.yaml pada lokasi: {candidates}"
        )

    raw_text = selected.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(raw_text)
        if not isinstance(data, dict):
            raise ValueError("Isi storage-topology.yaml bukan objek mapping YAML valid.")
        return data
    except ImportError:
        # Fallback deterministik sesuai nilai kontrak jika python3-yaml belum terpasang
        return {
            "topology_version": "1.0",
            "target_profile": "hub-k31am",
            "target_role": "HUB_AGENT",
            "personal_vault": {
                "mount_point": "/srv/ag/personal",
                "fstab_marker_begin": "# BEGIN AG_PERSONAL_VAULT_MANAGED",
                "fstab_marker_end": "# END AG_PERSONAL_VAULT_MANAGED",
                "permissions": {
                    "owner_user": "ag-vault",
                    "owner_group": "ag-vault",
                    "octal_mode": "0750",
                    "denied_users": ["ag-agent"],
                },
                "primary_hdd": {
                    "filesystem_label": "AG_VAULT_HDD",
                    "filesystem_type": "ext4",
                    "mount_options": "defaults,noatime,nodev,nosuid,noexec,nofail",
                    "fstab_dump": 0,
                    "fstab_pass": 2,
                },
                "fallback_ssd_loopback": {
                    "container_dir": "/srv/ag/.vault-loopback",
                    "image_path": "/srv/ag/.vault-loopback/personal-vault-150g.img",
                    "filesystem_label": "AG_VAULT_SSD_LOOP",
                    "filesystem_type": "ext4",
                    "quota_gb": 150,
                    "sparse_allocation": True,
                    "reserved_blocks_pct": 1,
                    "mount_options": "loop,noatime,nodev,nosuid,noexec,nofail",
                    "fstab_dump": 0,
                    "fstab_pass": 2,
                },
            },
        }


def run_cmd(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, text=True, capture_output=True, check=check)


def detect_hdd_by_label(label: str) -> Optional[str]:
    """Mendeteksi path block device HDD berdasarkan filesystem label."""
    by_label = Path(f"/dev/disk/by-label/{label}")
    if by_label.exists():
        return str(by_label.resolve())

    if shutil.which("blkid"):
        proc = run_cmd(["blkid", "-L", label], check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    return None


def get_active_mount_source(mount_point: str) -> Optional[str]:
    """Mengembalikan sumber mount aktif pada mount_point jika sedang ter-mount."""
    if not shutil.which("findmnt"):
        return None
    proc = run_cmd(["findmnt", "-n", "-o", "SOURCE", "--target", mount_point], check=False)
    if proc.returncode == 0 and proc.stdout.strip():
        # Pastikan benar-benar mountpoint sendiri, bukan root parent '/'
        mp_proc = run_cmd(["findmnt", "-n", "-o", "TARGET", "--target", mount_point], check=False)
        if mp_proc.returncode == 0 and mp_proc.stdout.strip() == mount_point:
            return proc.stdout.strip()
    return None


def ensure_sparse_loopback_image(loop_cfg: Dict[str, Any], dry_run: bool = False) -> Path:
    """Membuat sparse file ext4 berkuota 150 GB secara idempotent jika belum ada."""
    container_dir = Path(loop_cfg["container_dir"])
    image_path = Path(loop_cfg["image_path"])
    quota_bytes = int(loop_cfg["quota_gb"]) * (1024 ** 3)
    fs_type = loop_cfg.get("filesystem_type", "ext4")
    fs_label = loop_cfg.get("filesystem_label", "AG_VAULT_SSD_LOOP")
    reserved_pct = str(loop_cfg.get("reserved_blocks_pct", 1))

    if dry_run:
        return image_path

    container_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(container_dir, 0o700)

    created_new = False
    if not image_path.exists():
        with open(image_path, "wb") as fp:
            os.ftruncate(fp.fileno(), quota_bytes)
        os.chmod(image_path, 0o600)
        created_new = True

    # Cek apakah image sudah memiliki filesystem ext4
    probe = run_cmd(["blkid", "-o", "value", "-s", "TYPE", str(image_path)], check=False)
    current_fs = probe.stdout.strip()
    if created_new or current_fs != fs_type:
        run_cmd(
            [
                f"mkfs.{fs_type}",
                "-F",
                "-m",
                reserved_pct,
                "-L",
                fs_label,
                str(image_path),
            ],
            check=True,
        )

    return image_path


def update_fstab_entry(
    marker_begin: str,
    marker_end: str,
    fstab_line: str,
    dry_run: bool = False,
) -> bool:
    """Memperbarui blok terkelola pada /etc/fstab secara idempotent."""
    existing = FSTAB_PATH.read_text(encoding="utf-8") if FSTAB_PATH.exists() else ""
    managed_block = f"{marker_begin}\n{fstab_line}\n{marker_end}\n"

    pattern = re.compile(
        re.escape(marker_begin) + r".*?" + re.escape(marker_end) + r"\n?",
        flags=re.DOTALL,
    )

    if pattern.search(existing):
        updated = pattern.sub(managed_block, existing)
    else:
        sep = "" if (not existing or existing.endswith("\n")) else "\n"
        updated = f"{existing}{sep}\n{managed_block}"

    changed = updated != existing
    if changed and not dry_run:
        FSTAB_PATH.write_text(updated, encoding="utf-8")
        if shutil.which("systemctl"):
            run_cmd(["systemctl", "daemon-reload"], check=False)
    return changed


def enforce_vault_permissions(vault_cfg: Dict[str, Any], dry_run: bool = False) -> None:
    """
    Menegakkan kepemilikan ag-vault:ag-vault (0750) dan menjamin user Antigravity
    (ag-agent) TIDAK memiliki izin tulis ke /srv/ag/personal.
    """
    mount_point = Path(vault_cfg["mount_point"])
    perm_cfg = vault_cfg["permissions"]
    owner_user = perm_cfg["owner_user"]
    owner_group = perm_cfg["owner_group"]
    octal_mode = int(str(perm_cfg["octal_mode"]), 8)
    denied_users = perm_cfg.get("denied_users", ["ag-agent"])

    if dry_run:
        return

    uid = pwd.getpwnam(owner_user).pw_uid
    gid = grp.getgrnam(owner_group).gr_gid

    os.chown(mount_point, uid, gid)
    os.chmod(mount_point, octal_mode)

    # Pastikan user yang dilarang (ag-agent) dikeluarkan dari grup ag-vault bila tergabung
    vault_grp = grp.getgrnam(owner_group)
    for denied in denied_users:
        try:
            pwd.getpwnam(denied)
        except KeyError:
            continue

        if denied in vault_grp.gr_mem and shutil.which("gpasswd"):
            run_cmd(["gpasswd", "-d", denied, owner_group], check=False)

        # Tegakkan POSIX ACL eksplisit menolak akses rwx pada mount_point bila setfacl tersedia
        if shutil.which("setfacl"):
            run_cmd(["setfacl", "-m", f"u:{denied}:---", str(mount_point)], check=False)


def verify_non_writable_by_agent(mount_point: str, agent_user: str = "ag-agent") -> bool:
    """Mengembalikan True jika user Antigravity terbukti TIDAK bisa menulis ke /srv/ag/personal."""
    try:
        agent_pw = pwd.getpwnam(agent_user)
    except KeyError:
        # User belum dibuat; cek mode direktori tidak world-writable
        st = os.stat(mount_point)
        return bool((st.st_mode & 0o002) == 0)

    if shutil.which("runuser"):
        proc = run_cmd(
            ["runuser", "-u", agent_user, "--", "test", "-w", mount_point],
            check=False,
        )
        return proc.returncode != 0

    st = os.stat(mount_point)
    agent_gids = {agent_pw.pw_gid}
    for g in grp.getgrall():
        if agent_user in g.gr_mem:
            agent_gids.add(g.gr_gid)

    if st.st_uid == agent_pw.pw_uid and (st.st_mode & 0o200):
        return False
    if st.st_gid in agent_gids and (st.st_mode & 0o020):
        return False
    if st.st_mode & 0o002:
        return False
    return True


def build_status(topology: Dict[str, Any]) -> Dict[str, Any]:
    vault_cfg = topology["personal_vault"]
    mount_point = vault_cfg["mount_point"]
    hdd_cfg = vault_cfg["primary_hdd"]
    loop_cfg = vault_cfg["fallback_ssd_loopback"]

    hdd_device = detect_hdd_by_label(hdd_cfg["filesystem_label"])
    active_source = get_active_mount_source(mount_point)
    image_path = Path(loop_cfg["image_path"])

    desired_backend = "primary_hdd" if hdd_device else "fallback_ssd_loopback"
    agent_isolated = (
        verify_non_writable_by_agent(mount_point)
        if Path(mount_point).exists()
        else None
    )

    return {
        "mount_point": mount_point,
        "hdd_label": hdd_cfg["filesystem_label"],
        "hdd_detected_device": hdd_device,
        "loopback_image_path": str(image_path),
        "loopback_image_exists": image_path.exists(),
        "loopback_quota_gb": loop_cfg["quota_gb"],
        "active_mount_source": active_source,
        "desired_backend": desired_backend,
        "agent_write_blocked": agent_isolated,
    }


def apply_storage(topology: Dict[str, Any], force_backend: Optional[str] = None, dry_run: bool = False) -> Dict[str, Any]:
    vault_cfg = topology["personal_vault"]
    mount_point = Path(vault_cfg["mount_point"])
    hdd_cfg = vault_cfg["primary_hdd"]
    loop_cfg = vault_cfg["fallback_ssd_loopback"]

    hdd_device = detect_hdd_by_label(hdd_cfg["filesystem_label"])
    active_source = get_active_mount_source(str(mount_point))

    # Jika loopback sedang aktif ter-mount dan HDD baru dicolok, jangan memutus mount
    # secara paksa di tengah jalan tanpa melewati migrate_ssd_to_hdd.sh, kecuali diminta.
    if force_backend == "hdd":
        if not hdd_device:
            raise RuntimeError(
                f"Block device dengan label {hdd_cfg['filesystem_label']} tidak ditemukan!"
            )
        selected_backend = "primary_hdd"
    elif force_backend == "loopback":
        selected_backend = "fallback_ssd_loopback"
    else:
        if hdd_device and (active_source is None or hdd_device in active_source):
            selected_backend = "primary_hdd"
        elif hdd_device and active_source and "loop" in active_source:
            # Tetap pertahankan loopback sampai operator menjalankan migrate_ssd_to_hdd.sh
            selected_backend = "fallback_ssd_loopback"
        elif hdd_device:
            selected_backend = "primary_hdd"
        else:
            selected_backend = "fallback_ssd_loopback"

    if not dry_run:
        mount_point.mkdir(parents=True, exist_ok=True)

    if selected_backend == "primary_hdd":
        fstab_line = (
            f"LABEL={hdd_cfg['filesystem_label']}  {mount_point}  "
            f"{hdd_cfg['filesystem_type']}  {hdd_cfg['mount_options']}  "
            f"{hdd_cfg['fstab_dump']}  {hdd_cfg['fstab_pass']}"
        )
    else:
        image_path = ensure_sparse_loopback_image(loop_cfg, dry_run=dry_run)
        fstab_line = (
            f"{image_path}  {mount_point}  "
            f"{loop_cfg['filesystem_type']}  {loop_cfg['mount_options']}  "
            f"{loop_cfg['fstab_dump']}  {loop_cfg['fstab_pass']}"
        )

    fstab_updated = update_fstab_entry(
        vault_cfg["fstab_marker_begin"],
        vault_cfg["fstab_marker_end"],
        fstab_line,
        dry_run=dry_run,
    )

    if not dry_run:
        currently_mounted = get_active_mount_source(str(mount_point))
        if not currently_mounted:
            run_cmd(["mount", str(mount_point)], check=True)

        enforce_vault_permissions(vault_cfg, dry_run=False)
        if not verify_non_writable_by_agent(str(mount_point)):
            raise PermissionError(
                "PELANGGARAN KEAMANAN: User ag-agent masih memiliki izin tulis ke /srv/ag/personal!"
            )

    result = build_status(topology)
    result["selected_backend"] = selected_backend
    result["fstab_updated"] = fstab_updated
    result["fstab_entry"] = fstab_line
    result["dry_run"] = dry_run
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Resolver penyimpanan /srv/ag/personal untuk ASUS K31AM-J (HUB_AGENT)."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path ke storage-topology.yaml",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Tampilkan status deteksi HDD / loopback SSD dalam format JSON.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Siapkan storage, perbarui /etc/fstab, mount /srv/ag/personal, dan kunci permission.",
    )
    parser.add_argument(
        "--force-backend",
        choices=["hdd", "loopback"],
        default=None,
        help="Paksa backend tertentu (digunakan oleh migrate_ssd_to_hdd.sh setelah sinkronisasi).",
    )
    parser.add_argument(
        "--check-permissions",
        action="store_true",
        help="Verifikasi bahwa user ag-agent tidak memiliki izin tulis ke /srv/ag/personal.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulasikan perubahan tanpa memodifikasi disk atau /etc/fstab.",
    )

    args = parser.parse_args()
    topology = load_topology(args.config)

    if args.apply:
        if os.geteuid() != 0 and not args.dry_run:
            print("ERROR: --apply harus dijalankan sebagai root.", file=sys.stderr)
            return 1
        output = apply_storage(
            topology,
            force_backend=args.force_backend,
            dry_run=args.dry_run,
        )
        print(json.dumps(output, indent=2))
        return 0

    if args.check_permissions:
        mp = topology["personal_vault"]["mount_point"]
        ok = verify_non_writable_by_agent(mp)
        print(json.dumps({"mount_point": mp, "agent_write_blocked": ok}, indent=2))
        return 0 if ok else 2

    # Default: --status
    print(json.dumps(build_status(topology), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
