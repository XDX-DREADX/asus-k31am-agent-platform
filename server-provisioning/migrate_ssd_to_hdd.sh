#!/usr/bin/env bash
# ==============================================================================
# migrate_ssd_to_hdd.sh — Migrasi Personal Vault dari SSD Loopback ke HDD Fisik
# Profil: --profile hub-k31am (ASUS K31AM-J)
#
# Menyalin seluruh isi `/srv/ag/personal` (sparse loopback 150 GB di SSD) ke
# HDD ekspansi berlabel `AG_VAULT_HDD`, lalu memindahkan mount `/etc/fstab`
# secara atomik menggunakan `ag_storage_resolver.py --apply --force-backend hdd`.
#
# Penggunaan:
#   sudo ./migrate_ssd_to_hdd.sh --dry-run
#   sudo ./migrate_ssd_to_hdd.sh [--delete-loopback-after]
# ==============================================================================

set -Eeuo pipefail

DRY_RUN=false
DELETE_LOOPBACK_AFTER=false
HDD_LABEL="AG_VAULT_HDD"
VAULT_MOUNT="/srv/ag/personal"
LOOPBACK_IMG="/srv/ag/.vault-loopback/personal-vault-150g.img"
STAGING_MOUNT="/mnt/ag-vault-hdd-staging"
POWER_HOLD_LOCK="/run/ag/power_hold.lock"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESOLVER_PY="${SCRIPT_DIR}/ag_storage_resolver.py"
if [[ ! -f "${RESOLVER_PY}" && -f "/opt/ag/storage/ag_storage_resolver.py" ]]; then
    RESOLVER_PY="/opt/ag/storage/ag_storage_resolver.py"
fi

log()  { printf '[migrate-vault] %s\n' "$*"; }
err()  { printf '[migrate-vault][ERROR] %s\n' "$*" >&2; }

usage() {
    cat <<'EOF'
Penggunaan:
  sudo ./migrate_ssd_to_hdd.sh [--dry-run] [--delete-loopback-after]

Opsi:
  --dry-run                Simulasi penuh rsync & pengecekan kapasitas tanpa
                           menghentikan layanan atau mengubah /etc/fstab.
  --delete-loopback-after  Hapus file sparse image SSD setelah migrasi ke HDD
                           terverifikasi sukses (default: disimpan sebagai cadangan).
  -h, --help               Tampilkan bantuan ini.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        --delete-loopback-after)
            DELETE_LOOPBACK_AFTER=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            err "Argumen tidak dikenal: $1"
            usage
            exit 1
            ;;
    esac
done

if [[ "${EUID}" -ne 0 ]]; then
    err "Skrip migrasi ini wajib dijalankan sebagai root (sudo)."
    exit 1
fi

cleanup() {
    if mountpoint -q "${STAGING_MOUNT}" 2>/dev/null; then
        umount "${STAGING_MOUNT}" || true
    fi
    rmdir "${STAGING_MOUNT}" 2>/dev/null || true
    rm -f "${POWER_HOLD_LOCK}" 2>/dev/null || true
}
trap cleanup EXIT

# 1. Verifikasi HDD berlabel AG_VAULT_HDD tersedia
HDD_DEV="$(blkid -L "${HDD_LABEL}" 2>/dev/null || true)"
if [[ -z "${HDD_DEV}" && -e "/dev/disk/by-label/${HDD_LABEL}" ]]; then
    HDD_DEV="$(readlink -f "/dev/disk/by-label/${HDD_LABEL}")"
fi

if [[ -z "${HDD_DEV}" ]]; then
    err "HDD dengan label '${HDD_LABEL}' belum terdeteksi. Format partisi HDD terlebih dahulu: mkfs.ext4 -L ${HDD_LABEL} /dev/sdXn"
    exit 1
fi

# 2. Pastikan /srv/ag/personal saat ini masih berada pada loopback SSD
if ! mountpoint -q "${VAULT_MOUNT}"; then
    err "${VAULT_MOUNT} sedang tidak ter-mount."
    exit 1
fi

CURRENT_SRC="$(findmnt -n -o SOURCE --target "${VAULT_MOUNT}")"
if [[ "${CURRENT_SRC}" == "${HDD_DEV}" ]]; then
    log "${VAULT_MOUNT} sudah menggunakan HDD fisik (${HDD_DEV}). Tidak ada migrasi yang diperlukan."
    exit 0
fi

log "Sumber aktif saat ini : ${CURRENT_SRC}"
log "Target HDD terdeteksi : ${HDD_DEV} (LABEL=${HDD_LABEL})"
log "Mode Dry-Run          : ${DRY_RUN}"

# 3. Pasang power_hold lokal agar Safe-Idle Shutdown Gate tidak mematikan Hub
mkdir -p "$(dirname "${POWER_HOLD_LOCK}")"
printf 'migrate_ssd_to_hdd:%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "${POWER_HOLD_LOCK}"

# 4. Mount HDD target ke direktori staging sementara
mkdir -p "${STAGING_MOUNT}"
if mountpoint -q "${STAGING_MOUNT}"; then
    umount "${STAGING_MOUNT}"
fi
mount -o defaults,noatime,nodev,nosuid,noexec "${HDD_DEV}" "${STAGING_MOUNT}"

# 5. Bandingkan kapasitas terpakai vs ruang kosong di HDD
USED_KB="$(df -Pk "${VAULT_MOUNT}" | awk 'NR==2 {print $3}')"
AVAIL_KB="$(df -Pk "${STAGING_MOUNT}" | awk 'NR==2 {print $4}')"
log "Data terpakai di SSD Vault : $((USED_KB / 1024)) MB"
log "Ruang tersedia di HDD      : $((AVAIL_KB / 1024)) MB"

if (( AVAIL_KB <= USED_KB )); then
    err "Kapasitas bebas pada HDD (${AVAIL_KB} KB) tidak mencukupi untuk data Vault (${USED_KB} KB)!"
    exit 1
fi

if [[ "${DRY_RUN}" == "true" ]]; then
    log "Menjalankan simulasi rsync (--dry-run)..."
    rsync -aHAX --numeric-ids --delete --dry-run --stats \
        --exclude='lost+found' \
        "${VAULT_MOUNT}/" "${STAGING_MOUNT}/"
    log "Simulasi --dry-run selesai tanpa mengubah layanan maupun /etc/fstab."
    exit 0
fi

# 6. Pass 1: Sinkronisasi awal saat layanan masih berjalan
log "Pass 1/2: Menyalin data awal ke HDD (layanan tetap online)..."
rsync -aHAX --numeric-ids --info=progress2 \
    --exclude='lost+found' \
    "${VAULT_MOUNT}/" "${STAGING_MOUNT}/"

# 7. Hentikan sementara layanan Personal Vault (Samba & PrakosoDrive) untuk konsistensi final
SERVICES_TO_RESUME=()
for svc in smbd nmbd ag-prakosodrive.service ag-filebrowser.service; do
    if systemctl is-active --quiet "${svc}" 2>/dev/null; then
        log "Menghentikan sementara ${svc}..."
        systemctl stop "${svc}"
        SERVICES_TO_RESUME+=("${svc}")
    fi
done

# 8. Pass 2: Sinkronisasi delta atomik terakhir
log "Pass 2/2: Sinkronisasi delta final dengan konsistensi penuh..."
rsync -aHAX --numeric-ids --delete \
    --exclude='lost+found' \
    "${VAULT_MOUNT}/" "${STAGING_MOUNT}/"
sync

# 9. Lepas mount staging & loopback lama, lalu aktifkan HDD melalui ag_storage_resolver.py
log "Melepas mount loopback SSD dan mengalihkan /etc/fstab ke LABEL=${HDD_LABEL}..."
umount "${STAGING_MOUNT}"
umount "${VAULT_MOUNT}"

python3 "${RESOLVER_PY}" --apply --force-backend hdd

# 10. Verifikasi ulang mount point & isolasi izin user ag-agent
NEW_SRC="$(findmnt -n -o SOURCE --target "${VAULT_MOUNT}")"
if [[ "${NEW_SRC}" != "${HDD_DEV}" ]]; then
    err "Verifikasi gagal: sumber mount ${VAULT_MOUNT} saat ini adalah '${NEW_SRC}', bukan '${HDD_DEV}'!"
    exit 1
fi
python3 "${RESOLVER_PY}" --check-permissions >/dev/null

# 11. Nyalakan kembali layanan Samba & PrakosoDrive
for svc in "${SERVICES_TO_RESUME[@]}"; do
    log "Menyalakan kembali ${svc}..."
    systemctl start "${svc}"
done

if [[ "${DELETE_LOOPBACK_AFTER}" == "true" && -f "${LOOPBACK_IMG}" ]]; then
    log "Menghapus sparse image SSD lama: ${LOOPBACK_IMG}"
    rm -f "${LOOPBACK_IMG}"
else
    log "Catatan: Sparse image lama tetap disimpan sebagai cadangan di ${LOOPBACK_IMG}."
    log "Hapus manual bila sudah tidak diperlukan: sudo rm -f ${LOOPBACK_IMG}"
fi

log "Migrasi Personal Vault dari SSD ke HDD (${HDD_DEV}) selesai dengan sukses!"
