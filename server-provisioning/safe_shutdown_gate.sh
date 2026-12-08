#!/usr/bin/env bash
# ==============================================================================
# safe_shutdown_gate.sh — Safe-Idle Shutdown Gate & Penjaga Baterai Darurat Laptop
# Dijalankan setiap 2 menit sebagai user NON-ROOT (`ag-agent`) oleh systemd timer.
#
# Fitur Utama:
# 1. Penjaga Baterai Darurat (khusus mode laptop / LAPTOP_AGENT):
#    Jika charger TIDAK tersambung dan kapasitas baterai < 20%, langsung
#    melakukan auto-pack bersih workspace aktif (normalisasi token kontrak +
#    paket outbox + SHA-256), kirim notifikasi aman ntfy.sh, lalu poweroff.
# 2. Safe-Idle Shutdown Gate (pukul 19:00 s/d 05:30):
#    Mengevaluasi 5 Gerbang Bersih. Hanya jika ke-5 gerbang bersih selama
#    2 siklus berturut-turut (4 menit idle), kirim notifikasi ntfy.sh dan
#    panggil `sudo -n /usr/bin/systemctl poweroff`.
# ==============================================================================

set -Eeuo pipefail

AG_ENV_FILE="${AG_ENV_FILE:-/etc/ag/ag.env}"
if [[ -r "${AG_ENV_FILE}" ]]; then
    # shellcheck disable=SC1090
    source "${AG_ENV_FILE}"
fi

AG_DEVICE_ID="${AG_DEVICE_ID:-$(hostname -s 2>/dev/null || echo 'ag-node')}"
AG_DEVICE_ROLE="${AG_DEVICE_ROLE:-HUB_AGENT}"
AG_IS_LAPTOP="${AG_IS_LAPTOP:-false}"
AG_LOW_BATTERY_WARNING_PCT="${AG_LOW_BATTERY_WARNING_PCT:-20}"
AG_IDLE_MAX_LOADAVG="${AG_IDLE_MAX_LOADAVG:-0.60}"
AG_REQUIRED_CLEAN_CYCLES=2

AG_WORKSPACES_INBOX="${AG_WORKSPACES_INBOX:-/srv/ag/workspaces/inbox}"
AG_WORKSPACES_ACTIVE="${AG_WORKSPACES_ACTIVE:-/srv/ag/workspaces/active}"
AG_WORKSPACES_OUTBOX="${AG_WORKSPACES_OUTBOX:-/srv/ag/workspaces/outbox}"
AG_SSD_STATE_ROOT="${AG_SSD_STATE_ROOT:-/srv/ag/ssd-state}"
AG_SQLITE_DB_PATH="${AG_SQLITE_DB_PATH:-/srv/ag/ssd-state/hub.db}"
AG_PERSONAL_VAULT_PATH="${AG_PERSONAL_VAULT_PATH:-/srv/ag/personal}"
AG_PRAKOSODRIVE_STATE_DIR="${AG_PRAKOSODRIVE_STATE_DIR:-/var/lib/ag-prakosodrive}"
AG_PRAKOSODRIVE_PORT="${AG_PRAKOSODRIVE_PORT:-8484}"

RUNTIME_STATE_DIR="${AG_SSD_STATE_ROOT}/runtime"
STREAK_FILE="${RUNTIME_STATE_DIR}/idle_clean_streak.state"
USER_POWER_HOLD_FILE="${RUNTIME_STATE_DIR}/power_hold.lock"
SYSTEM_POWER_HOLD_FILE="/run/ag/power_hold.lock"

AG_NTFY_ENABLED="${AG_NTFY_ENABLED:-false}"
AG_NTFY_SERVER="${AG_NTFY_SERVER:-https://ntfy.sh}"
AG_NTFY_TOPIC="${AG_NTFY_TOPIC:-}"

DRY_RUN=false
if [[ "${1:-}" == "--dry-run" ]]; then
    DRY_RUN=true
fi

log()  { printf '[safe-shutdown-gate] %s\n' "$*"; }
warn() { printf '[safe-shutdown-gate][WARN] %s\n' "$*" >&2; }

mkdir -p "${RUNTIME_STATE_DIR}" 2>/dev/null || true

# ------------------------------------------------------------------------------
# Helper: Kirim notifikasi ntfy.sh sesuai guardrail shared/contract.yaml
# (Topik acak >= 24 karakter, dilarang memuat secret, path file, IP, atau kode)
# ------------------------------------------------------------------------------
send_safe_ntfy() {
    local title="$1"
    local message="$2"
    local priority="$3"
    local tags_csv="$4"

    if [[ "${AG_NTFY_ENABLED}" != "true" || -z "${AG_NTFY_TOPIC}" ]]; then
        return 0
    fi

    # Validasi panjang >= 24..64, pola karakter aman, dan bukan placeholder
    if [[ "${AG_NTFY_TOPIC}" == CHANGE_ME_* ]] || [[ ! "${AG_NTFY_TOPIC}" =~ ^[A-Za-z0-9_-]{24,64}$ ]]; then
        warn "Topik ntfy.sh tidak memenuhi syarat kontrak (>=24 karakter acak); notifikasi dilewati."
        return 0
    fi

    # Sanitasi ekstra: tolak pengiriman jika pesan memuat path (/srv/, C:\) atau blok kode
    if [[ "${message}" == *"/srv/"* || "${message}" == *"C:\\"* || "${message}" == *"\`\`\`"* ]]; then
        warn "Guardrail keamanan menahan pesan ntfy karena terdeteksi pola path/kode."
        return 0
    fi

    if [[ "${DRY_RUN}" == "true" ]]; then
        log "[DRY-RUN] ntfy -> title='${title}', priority=${priority}, msg='${message}'"
        return 0
    fi

    local endpoint="${AG_NTFY_SERVER%/}/${AG_NTFY_TOPIC}"
    curl -fsS --max-time 8 \
        -H "Title: ${title}" \
        -H "Priority: ${priority}" \
        -H "Tags: ${tags_csv}" \
        -d "${message}" \
        "${endpoint}" >/dev/null 2>&1 || warn "Gagal menghubungi server ntfy.sh (diabaikan agar shutdown tidak tertahan)."
}

trigger_poweroff() {
    if [[ "${DRY_RUN}" == "true" ]]; then
        log "[DRY-RUN] Menjalankan: sudo -n /usr/bin/systemctl poweroff"
        return 0
    fi
    sync || true
    if [[ "${EUID}" -eq 0 ]]; then
        /usr/bin/systemctl poweroff
    else
        sudo -n /usr/bin/systemctl poweroff
    fi
}

# ------------------------------------------------------------------------------
# Helper: Auto-Pack Bersih Darurat untuk Workspace Aktif (Mode Baterai Kritis)
# Menormalisasi kembali path absolut -> {{WORKSPACE_ROOT}} & {{GEMINI_HOME}},
# mengemas ke /srv/ag/workspaces/outbox, dan menulis file checksum SHA-256.
# ------------------------------------------------------------------------------
emergency_auto_pack_workspaces() {
    if [[ ! -d "${AG_WORKSPACES_ACTIVE}" ]]; then
        return 0
    fi

    mkdir -p "${AG_WORKSPACES_OUTBOX}" 2>/dev/null || true

    # Panggil hook orchestrator terlebih dahulu bila sudah tersedia
    if [[ -x "/opt/ag/bin/ag-emergency-pack" ]]; then
        log "Menjalankan hook orchestrator /opt/ag/bin/ag-emergency-pack..."
        if [[ "${DRY_RUN}" != "true" ]]; then
            /opt/ag/bin/ag-emergency-pack || warn "Hook ag-emergency-pack keluar dengan kode non-zero; melanjutkan fallback pack."
        fi
    fi

    local job_dir
    shopt -s nullglob
    for job_dir in "${AG_WORKSPACES_ACTIVE}"/*; do
        [[ -d "${job_dir}" ]] || continue
        local job_id
        job_id="$(basename "${job_dir}")"
        local ts
        ts="$(date -u +%Y%m%dT%H%M%SZ)"
        local archive_path="${AG_WORKSPACES_OUTBOX}/${job_id}-emergency-autopack-${ts}.zip"

        log "Auto-pack darurat workspace aktif: ${job_id}"
        if [[ "${DRY_RUN}" == "true" ]]; then
            log "[DRY-RUN] Normalisasi token & paketkan ${job_dir} -> ${archive_path}"
            continue
        fi

        # Normalisasi balik token {{WORKSPACE_ROOT}} dan {{GEMINI_HOME}} pada file konfigurasi terdaftar
        python3 - "${job_dir}" "${HOME}/.gemini" <<'PYEOF' || warn "Normalisasi token parsial pada ${job_id}"
import json, pathlib, sys

ws_root = pathlib.Path(sys.argv[1]).resolve()
gemini_home = str(pathlib.Path(sys.argv[2]).resolve())
manifest_file = ws_root / "ag-manifest.json"

targets = []
if manifest_file.is_file():
    targets.append(manifest_file)
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
        rel_list = data.get("paths", {}).get("config_files_normalized", []) or []
        for rel in rel_list:
            candidate = (ws_root / rel).resolve()
            if str(candidate).startswith(str(ws_root)) and candidate.is_file():
                targets.append(candidate)
    except Exception:
        pass

for path in targets:
    try:
        content = path.read_text(encoding="utf-8")
        updated = content.replace(str(ws_root), "{{WORKSPACE_ROOT}}").replace(gemini_home, "{{GEMINI_HOME}}")
        if updated != content:
            path.write_text(updated, encoding="utf-8")
    except Exception:
        continue
PYEOF

        # Kemas ke outbox dengan mengecualikan direktori cache/secret sesuai shared/contract.yaml
        (
            cd "${job_dir}"
            zip -rq "${archive_path}" . \
                -x ".git/*" "node_modules/*" ".venv/*" ".dart_tool/*" "build/*" ".env"
        )
        if [[ -f "${archive_path}" ]]; then
            sha256sum "${archive_path}" > "${archive_path}.sha256"
            log "Auto-pack darurat selesai untuk job ${job_id}."
        fi
    done
    shopt -u nullglob
    sync || true
}

# ------------------------------------------------------------------------------
# 1. PENJAGA BATERAI DARURAT (Khusus Mode Laptop: LAPTOP_AGENT / AG_IS_LAPTOP)
# ------------------------------------------------------------------------------
check_laptop_emergency_battery() {
    if [[ "${AG_IS_LAPTOP}" != "true" && "${AG_DEVICE_ROLE}" != "LAPTOP_AGENT" ]]; then
        return 0
    fi

    local bat_found=false
    local min_capacity=100
    local ac_online=0
    local ps_dir ps_type

    shopt -s nullglob
    for ps_dir in /sys/class/power_supply/*; do
        [[ -r "${ps_dir}/type" ]] || continue
        ps_type="$(cat "${ps_dir}/type" 2>/dev/null || true)"
        case "${ps_type}" in
            Mains|USB|USB_PD|USB_DCP|USB_CDP)
                if [[ -r "${ps_dir}/online" ]] && [[ "$(cat "${ps_dir}/online" 2>/dev/null || echo 0)" == "1" ]]; then
                    ac_online=1
                fi
                ;;
            Battery)
                if [[ -r "${ps_dir}/capacity" ]]; then
                    bat_found=true
                    local cap
                    cap="$(cat "${ps_dir}/capacity" 2>/dev/null || echo 100)"
                    if [[ "${cap}" =~ ^[0-9]+$ ]] && (( cap < min_capacity )); then
                        min_capacity="${cap}"
                    fi
                fi
                if [[ -r "${ps_dir}/status" ]]; then
                    local bstat
                    bstat="$(cat "${ps_dir}/status" 2>/dev/null || true)"
                    if [[ "${bstat}" == "Charging" || "${bstat}" == "Full" ]]; then
                        ac_online=1
                    fi
                fi
                ;;
        esac
    done
    shopt -u nullglob

    # Jika laptop bekas dipakai tanpa baterai fisik (AC-only), lewati penjaga baterai
    if [[ "${bat_found}" != "true" ]]; then
        return 0
    fi

    if (( ac_online == 0 && min_capacity < AG_LOW_BATTERY_WARNING_PCT )); then
        warn "DARURAT BATERAI LAPTOP: Charger terputus & baterai ${min_capacity}% (< ${AG_LOW_BATTERY_WARNING_PCT}%)!"
        emergency_auto_pack_workspaces
        send_safe_ntfy \
            "[AG-Node] Darurat Baterai Kritis" \
            "Node ${AG_DEVICE_ID} baterai ${min_capacity}% tanpa charger. Auto-pack selesai, melakukan shutdown aman." \
            "4" \
            "battery,warning"
        trigger_poweroff
        exit 0
    fi
}

check_laptop_emergency_battery

# ------------------------------------------------------------------------------
# 2. Validasi Jendela Waktu Safe-Idle (19:00 hingga 05:30 waktu lokal)
# ------------------------------------------------------------------------------
reset_streak() {
    local reason="$1"
    log "Belum idle (${reason}) -> reset counter siklus ke 0."
    printf '0 0\n' > "${STREAK_FILE}" 2>/dev/null || true
}

CURRENT_HHMM="$(date +%H%M)"
# Valid jika >= 1900 ATAU <= 0530 (gunakan basis 10 eksplisit 10# agar 0500 tidak dibaca oktal)
HHMM_DEC=$((10#${CURRENT_HHMM}))
if (( HHMM_DEC < 1900 && HHMM_DEC > 530 )); then
    log "Di luar jendela jam malam 19:00-05:30 (sekarang ${CURRENT_HHMM}); melewati evaluasi idle."
    printf '0 0\n' > "${STREAK_FILE}" 2>/dev/null || true
    exit 0
fi

# ------------------------------------------------------------------------------
# 3. Evaluasi 5 GERBANG BERSIH (5 Clean Gates)
# ------------------------------------------------------------------------------

# --- GERBANG 1: Flag power_hold Tidak Aktif (Lockfile & SQLite system_flags) ---
gate_1_power_hold_clear() {
    if [[ -f "${SYSTEM_POWER_HOLD_FILE}" || -f "${USER_POWER_HOLD_FILE}" ]]; then
        return 1
    fi

    if [[ -r "${AG_SQLITE_DB_PATH}" ]] && command -v sqlite3 >/dev/null 2>&1; then
        local db_hold
        db_hold="$(sqlite3 "${AG_SQLITE_DB_PATH}" "
            SELECT CASE
                WHEN flag_value = 'true'
                 AND (expires_at IS NULL OR expires_at = '' OR expires_at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                THEN 'ACTIVE'
                ELSE 'CLEAR'
            END
            FROM system_flags
            WHERE flag_key = 'power_hold'
            LIMIT 1;
        " 2>/dev/null || echo 'CLEAR')"
        if [[ "${db_hold}" == "ACTIVE" ]]; then
            return 1
        fi
    fi
    return 0
}

# --- GERBANG 2: Tidak Ada Job Agent Aktif (Filesystem & SQLite jobs) ---
gate_2_no_active_jobs() {
    if [[ -d "${AG_WORKSPACES_ACTIVE}" ]]; then
        local active_dirs
        active_dirs="$(find "${AG_WORKSPACES_ACTIVE}" -mindepth 1 -maxdepth 1 2>/dev/null | head -n 1)"
        if [[ -n "${active_dirs}" ]]; then
            return 1
        fi
    fi

    if [[ -r "${AG_SQLITE_DB_PATH}" ]] && command -v sqlite3 >/dev/null 2>&1; then
        local running_jobs
        running_jobs="$(sqlite3 "${AG_SQLITE_DB_PATH}" "
            SELECT COUNT(*)
            FROM jobs
            WHERE state IN ('UNPACKING', 'UX_DESIGNING', 'CODING', 'TESTING', 'PACKING');
        " 2>/dev/null || echo '0')"
        if [[ "${running_jobs}" =~ ^[0-9]+$ ]] && (( running_jobs > 0 )); then
            return 1
        fi
    fi
    return 0
}

# --- GERBANG 3: Tidak Ada Sesi SSH, Samba SMB3 (:445), PrakosoDrive (:8484), atau Upload *.agpart ---
gate_3_no_remote_or_vault_sessions() {
    if command -v ss >/dev/null 2>&1; then
        local active_conns
        active_conns="$(ss -Htan state established "( sport = :22 or sport = :445 or sport = :${AG_PRAKOSODRIVE_PORT} or dport = :${AG_PRAKOSODRIVE_PORT} )" 2>/dev/null | wc -l)"
        if (( active_conns > 0 )); then
            return 1
        fi
    fi

    # Cek juga login terminal pts remote via `who`
    if who 2>/dev/null | grep -Eq 'pts/[0-9]+.*\([0-9a-fA-F.:]+\)'; then
        return 1
    fi

    # Cek file upload sementara *.agpart milik PrakosoDrive
    local vault_dir agpart_found
    for vault_dir in "${AG_PERSONAL_VAULT_PATH}" "${AG_PRAKOSODRIVE_STATE_DIR}"; do
        if [[ -d "${vault_dir}" && -r "${vault_dir}" ]]; then
            agpart_found="$(find "${vault_dir}" -type f -name '*.agpart' -print -quit 2>/dev/null || true)"
            if [[ -n "${agpart_found}" ]]; then
                return 1
            fi
        fi
    done

    if [[ -e "${AG_PERSONAL_VAULT_PATH}" && ! -r "${AG_PERSONAL_VAULT_PATH}" && -x "/opt/ag/bin/check_vault_agpart.sh" ]]; then
        if ! sudo -n -u ag-vault /opt/ag/bin/check_vault_agpart.sh >/dev/null 2>&1; then
            return 1
        fi
    fi

    # Cek endpoint aktivitas ringan PrakosoDrive (:8484) jika layanan sedang berjalan
    if command -v curl >/dev/null 2>&1; then
        local drive_act
        drive_act="$(curl -fsS --max-time 2 "http://127.0.0.1:${AG_PRAKOSODRIVE_PORT}/api/activity" 2>/dev/null || true)"
        if [[ -n "${drive_act}" ]] && [[ "${drive_act}" == *'"busy":true'* || "${drive_act}" == *'"safe_to_shutdown":false'* ]]; then
            return 1
        fi
    fi
    return 0
}

# --- GERBANG 4: Tidak Ada Proses Maintenance Sistem atau Sinkronisasi Arsip Baru ---
gate_4_no_maintenance_or_archive_io() {
    if pgrep -x "timeshift|rsync|apt|apt-get|dpkg|unattended-upgr" >/dev/null 2>&1; then
        return 1
    fi

    local dir
    for dir in "${AG_WORKSPACES_INBOX}" "${AG_WORKSPACES_OUTBOX}"; do
        if [[ -d "${dir}" ]]; then
            local recent_files
            recent_files="$(find "${dir}" -type f -mmin -2 2>/dev/null | head -n 1)"
            if [[ -n "${recent_files}" ]]; then
                return 1
            fi
        fi
    done
    return 0
}

# --- GERBANG 5: Beban CPU (Load Average 1-Menit) Berada di Bawah Ambang Idle ---
gate_5_cpu_load_idle() {
    local load_1m
    load_1m="$(awk '{print $1}' /proc/loadavg 2>/dev/null || echo '0.00')"
    awk -v cur="${load_1m}" -v max="${AG_IDLE_MAX_LOADAVG}" 'BEGIN { exit !(cur <= max) }'
}

if ! gate_1_power_hold_clear; then
    reset_streak "Gerbang 1 gagal: power_hold sedang aktif"
    exit 0
fi

if ! gate_2_no_active_jobs; then
    reset_streak "Gerbang 2 gagal: masih ada job eksekusi aktif"
    exit 0
fi

if ! gate_3_no_remote_or_vault_sessions; then
    reset_streak "Gerbang 3 gagal: sesi SSH / Samba (:445) / PrakosoDrive (:${AG_PRAKOSODRIVE_PORT}) atau upload *.agpart aktif"
    exit 0
fi

if ! gate_4_no_maintenance_or_archive_io; then
    reset_streak "Gerbang 4 gagal: proses maintenance atau transfer inbox/outbox aktif"
    exit 0
fi

if ! gate_5_cpu_load_idle; then
    reset_streak "Gerbang 5 gagal: load average di atas ambang ${AG_IDLE_MAX_LOADAVG}"
    exit 0
fi

# ------------------------------------------------------------------------------
# 4. Perhitungan 2 Siklus Berturut-turut (2 x 2 menit = 4 menit idle bersih)
# ------------------------------------------------------------------------------
NOW_EPOCH="$(date +%s)"
PREV_STREAK=0
PREV_EPOCH=0

if [[ -r "${STREAK_FILE}" ]]; then
    read -r PREV_STREAK PREV_EPOCH < "${STREAK_FILE}" || true
fi

[[ "${PREV_STREAK}" =~ ^[0-9]+$ ]] || PREV_STREAK=0
[[ "${PREV_EPOCH}" =~ ^[0-9]+$ ]] || PREV_EPOCH=0

# Pastikan siklus sebelumnya terjadi dalam <= 300 detik terakhir (benar-benar berturut-turut,
# bukan sisa siklus dari malam sebelumnya)
if (( PREV_EPOCH > 0 && (NOW_EPOCH - PREV_EPOCH) > 300 )); then
    PREV_STREAK=0
fi

NEW_STREAK=$((PREV_STREAK + 1))
printf '%d %d\n' "${NEW_STREAK}" "${NOW_EPOCH}" > "${STREAK_FILE}"

log "Ke-5 gerbang BERSIH (siklus berturut-turut: ${NEW_STREAK}/${AG_REQUIRED_CLEAN_CYCLES})."

if (( NEW_STREAK >= AG_REQUIRED_CLEAN_CYCLES )); then
    log "Ambang 2 siklus berturut-turut (4 menit idle) tercapai. Mengirim notifikasi ntfy.sh & mematikan daya..."
    printf '0 0\n' > "${STREAK_FILE}"

    send_safe_ntfy \
        "[AG-Node] Safe-Idle Shutdown" \
        "Node ${AG_DEVICE_ID} telah idle melewati 5 gerbang selama 4 menit berturut-turut. Mematikan perangkat." \
        "3" \
        "zzz,power"

    trigger_poweroff
fi
