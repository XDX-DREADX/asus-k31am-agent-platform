#!/usr/bin/env bash
# ==============================================================================
# safe_upgrade_ag.sh — Upgrade Terkendali Paket Antigravity dengan Snapshot Timeshift
# Berlaku untuk: --profile hub-k31am & --profile laptop-agent
#
# Alur Keamanan:
# 1. Menolak berjalan apabila masih ada job aktif di /srv/ag/workspaces/active
#    (kecuali --force diberikan).
# 2. Mengaktifkan power_hold sementara agar sistem tidak auto-shutdown saat upgrade.
# 3. Memeriksa ketersediaan pembaruan paket `antigravity`.
# 4. Wajib membuat snapshot Timeshift sebelum membuka `apt-mark hold antigravity`.
# 5. Selalu mengunci kembali `apt-mark hold antigravity` melalui trap EXIT,
#    meskipun proses upgrade gagal atau dibatalkan.
# ==============================================================================

set -Eeuo pipefail

PKG_NAME="antigravity"
ACTIVE_WORKSPACES="/srv/ag/workspaces/active"
POWER_HOLD_LOCK="/run/ag/power_hold.lock"
DRY_RUN=false
FORCE=false

log()  { printf '[safe-upgrade-ag] %s\n' "$*"; }
warn() { printf '[safe-upgrade-ag][WARN] %s\n' "$*" >&2; }
err()  { printf '[safe-upgrade-ag][ERROR] %s\n' "$*" >&2; }

usage() {
    cat <<'EOF'
Penggunaan:
  sudo safe_upgrade_ag.sh [--dry-run] [--force]

Opsi:
  --dry-run   Periksa versi kandidat dan simulasikan langkah tanpa mengubah paket.
  --force     Tetap jalankan snapshot & upgrade meskipun ada direktori di workspace aktif
              atau versi kandidat sama.
  -h, --help  Tampilkan bantuan ini.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        --force)
            FORCE=true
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

if [[ "${EUID}" -ne 0 && "${DRY_RUN}" != "true" ]]; then
    err "safe_upgrade_ag.sh harus dijalankan sebagai root (sudo)."
    exit 1
fi

restore_hold_and_cleanup() {
    if [[ "${DRY_RUN}" != "true" ]]; then
        if dpkg-query -W -f='${Status}' "${PKG_NAME}" 2>/dev/null | grep -q "install ok installed"; then
            apt-mark hold "${PKG_NAME}" >/dev/null 2>&1 || true
            log "Status paket '${PKG_NAME}' dipastikan kembali terkunci (apt-mark hold)."
        fi
        rm -f "${POWER_HOLD_LOCK}" 2>/dev/null || true
    fi
}
trap restore_hold_and_cleanup EXIT

# 1. Pastikan paket antigravity terpasang
if ! dpkg-query -W -f='${Status}' "${PKG_NAME}" 2>/dev/null | grep -q "install ok installed"; then
    err "Paket '${PKG_NAME}' belum terpasang pada sistem ini."
    exit 1
fi

# 2. Pastikan tidak ada job aktif yang sedang berjalan
if [[ -d "${ACTIVE_WORKSPACES}" && "${FORCE}" != "true" ]]; then
    ACTIVE_COUNT="$(find "${ACTIVE_WORKSPACES}" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l)"
    if (( ACTIVE_COUNT > 0 )); then
        err "Terdapat ${ACTIVE_COUNT} workspace aktif di ${ACTIVE_WORKSPACES}. Tunggu job selesai atau gunakan --force."
        exit 1
    fi
fi

# 3. Pastikan Timeshift tersedia
if ! command -v timeshift >/dev/null 2>&1; then
    err "Timeshift tidak ditemukan! Batalkan upgrade demi keamanan rollback."
    exit 1
fi

if [[ "${DRY_RUN}" != "true" ]]; then
    mkdir -p "$(dirname "${POWER_HOLD_LOCK}")"
    printf 'safe_upgrade_ag:%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "${POWER_HOLD_LOCK}"
    log "Memperbarui indeks repositori APT..."
    apt-get update -qq
fi

INSTALLED_VER="$(dpkg-query -W -f='${Version}' "${PKG_NAME}" 2>/dev/null || echo 'unknown')"
CANDIDATE_VER="$(apt-cache policy "${PKG_NAME}" | awk '/Candidate:/ {print $2}' || echo 'none')"

log "Versi terpasang : ${INSTALLED_VER}"
log "Versi kandidat  : ${CANDIDATE_VER}"

if [[ -z "${CANDIDATE_VER}" || "${CANDIDATE_VER}" == "(none)" ]]; then
    err "Tidak ada kandidat paket '${PKG_NAME}' di repositori APT."
    exit 1
fi

if [[ "${INSTALLED_VER}" == "${CANDIDATE_VER}" && "${FORCE}" != "true" ]]; then
    log "Paket '${PKG_NAME}' sudah berada pada versi terbaru (${INSTALLED_VER}). Tidak perlu upgrade."
    exit 0
fi

SNAPSHOT_COMMENT="Pre-AG-Upgrade ${INSTALLED_VER} to ${CANDIDATE_VER} ($(date -u +%Y-%m-%dT%H:%M:%SZ))"

if [[ "${DRY_RUN}" == "true" ]]; then
    log "[DRY-RUN] Akan membuat snapshot Timeshift: '${SNAPSHOT_COMMENT}'"
    log "[DRY-RUN] Akan menjalankan: apt-mark unhold ${PKG_NAME}"
    log "[DRY-RUN] Akan menjalankan: apt-get install -y --only-upgrade ${PKG_NAME}"
    log "[DRY-RUN] Akan mengunci kembali: apt-mark hold ${PKG_NAME}"
    exit 0
fi

# 4. Buat snapshot sistem Timeshift sebelum menyentuh paket
log "Membuat snapshot Timeshift sebelum upgrade..."
if ! timeshift --create --comments "${SNAPSHOT_COMMENT}" --scripted; then
    err "Pembuatan snapshot Timeshift GAGAL! Upgrade dibatalkan sepenuhnya."
    exit 1
fi
log "Snapshot Timeshift berhasil dibuat."

# 5. Buka kunci sementara, upgrade paket, dan biarkan trap mengunci ulang
log "Membuka hold sementara pada '${PKG_NAME}'..."
apt-mark unhold "${PKG_NAME}"

log "Menginstal pembaruan '${PKG_NAME}' ke versi ${CANDIDATE_VER}..."
DEBIAN_FRONTEND=noninteractive apt-get install -y --only-upgrade \
    -o Dpkg::Options::="--force-confdef" \
    -o Dpkg::Options::="--force-confold" \
    "${PKG_NAME}"

NEW_VER="$(dpkg-query -W -f='${Version}' "${PKG_NAME}" 2>/dev/null || echo 'unknown')"
apt-mark hold "${PKG_NAME}"

log "Upgrade selesai dengan sukses: ${INSTALLED_VER} -> ${NEW_VER}."
log "Jika terjadi regresi, pulihkan snapshot melalui: sudo timeshift --restore"
