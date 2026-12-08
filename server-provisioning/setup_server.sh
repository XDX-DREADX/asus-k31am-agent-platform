#!/usr/bin/env bash
# ==============================================================================
# setup_server.sh — Provisioning Idempotent Debian 12 (Bookworm) XFCE4 X11
# Monorepo: asus-k31am-agent-platform (Sinkron dengan shared/contract.yaml)
#
# Profil yang didukung:
#   --profile hub-k31am     : ASUS K31AM-J (HUB_AGENT + Personal Vault + Samba SMB3 + PrakosoDrive :8484)
#   --profile laptop-agent  : Laptop bekas (LAPTOP_AGENT murni tanpa Vault + Lid Ignore + TLP 60%-80%)
#
# Argumen opsional:
#   --pair-token <TOKEN>    : Pairing token sekali pakai (TTL 15 menit) untuk klaim ke Hub
#   --hub-url <URL>         : Base URL Control Plane Hub (contoh: http://100.64.0.1:8765)
# ==============================================================================

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SHARED_CONTRACT="${REPO_ROOT}/shared/contract.yaml"
SHARED_SCHEMA="${REPO_ROOT}/shared/schema.sql"

PROFILE=""
OS_TYPE="linux"
DEVICE_TYPE=""
ROLES_CSV=""
ROLE_AGENT=false
ROLE_HUB=false
ROLE_VAULT=false
ENABLE_REMOTE_DESKTOP=true
NOVNC_PORT="${AG_REMOTE_PORT:-6080}"
PAIR_TOKEN=""
HUB_URL="${AG_HUB_BASE_URL:-}"
DRIVE_HUB_URL="${AG_PRAKOSODRIVE_HUB_URL:-}"

AGENT_USER="ag-agent"
AGENT_GROUP="ag-agent"
VAULT_USER="ag-vault"
VAULT_GROUP="ag-vault"

AG_ETC_DIR="/etc/ag"
AG_ENV_FILE="${AG_ETC_DIR}/ag.env"
AG_OPT_DIR="/opt/ag"
AG_BIN_DIR="${AG_OPT_DIR}/bin"
AG_STORAGE_DIR="${AG_OPT_DIR}/storage"

log()  { printf '\n[setup-server][INFO] %s\n' "$*"; }
step() { printf '[setup-server]  -> %s\n' "$*"; }
warn() { printf '[setup-server][WARN] %s\n' "$*" >&2; }
err()  { printf '[setup-server][ERROR] %s\n' "$*" >&2; }

usage() {
    cat <<'EOF'
Penggunaan:
  sudo ./setup_server.sh --profile <hub-k31am|laptop-agent> [--pair-token <TOKEN>] [--hub-url <URL>]
  sudo ./setup_server.sh --os linux --device <pc|laptop> --roles <agent,hub,vault> [--pair-token <TOKEN>] [--hub-url <URL>]

Profil Legacy (Kompatibilitas Mundur):
  hub-k31am     Setara: --os linux --device pc --roles agent,hub,vault
  laptop-agent  Setara: --os linux --device laptop --roles agent

Flag Modular Baru:
  --os <linux>              OS target (default: linux).
  --device <pc|laptop>      Tipe perangkat (laptop mengaktifkan HandleLidSwitch=ignore & TLP 60%-80%).
  --roles <csv>             Daftar peran dipisah koma: agent, hub, vault.
  --pair-token <TOKEN>      Opsional: token pairing (TTL 15 menit) untuk mendaftarkan node ke Hub.
  --hub-url <URL>           Opsional: URL Hub API (mis. http://100.64.0.1:8765) untuk klaim pair-token.
  --drive-hub-url <URL>     Opsional: URL Hub PrakosoDrive (default: turunan --hub-url di port 8484).
  -h, --help                Tampilkan bantuan ini.
EOF
}

# ------------------------------------------------------------------------------
# Parsing Argumen CLI
# ------------------------------------------------------------------------------
while [[ $# -gt 0 ]]; do
    case "$1" in
        --profile)
            [[ $# -ge 2 ]] || { err "--profile membutuhkan nilai (hub-k31am atau laptop-agent)."; exit 1; }
            PROFILE="$2"
            shift 2
            ;;
        --os)
            [[ $# -ge 2 ]] || { err "--os membutuhkan nilai (linux)."; exit 1; }
            OS_TYPE="$2"
            shift 2
            ;;
        --device)
            [[ $# -ge 2 ]] || { err "--device membutuhkan nilai (pc atau laptop)."; exit 1; }
            DEVICE_TYPE="$2"
            shift 2
            ;;
        --roles)
            [[ $# -ge 2 ]] || { err "--roles membutuhkan nilai CSV (mis. agent,hub,vault)."; exit 1; }
            ROLES_CSV="$2"
            shift 2
            ;;
        --pair-token)
            [[ $# -ge 2 ]] || { err "--pair-token membutuhkan nilai token."; exit 1; }
            PAIR_TOKEN="$2"
            shift 2
            ;;
        --hub-url)
            [[ $# -ge 2 ]] || { err "--hub-url membutuhkan nilai URL."; exit 1; }
            HUB_URL="$2"
            shift 2
            ;;
        --drive-hub-url)
            [[ $# -ge 2 ]] || { err "--drive-hub-url membutuhkan nilai URL."; exit 1; }
            DRIVE_HUB_URL="$2"
            shift 2
            ;;
        --no-remote-desktop)
            ENABLE_REMOTE_DESKTOP=false
            shift 1
            ;;
        --novnc-port)
            [[ $# -ge 2 ]] || { err "--novnc-port membutuhkan nilai port."; exit 1; }
            NOVNC_PORT="$2"
            shift 2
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

if [[ "${OS_TYPE}" != "linux" ]]; then
    err "setup_server.sh hanya berjalan di Linux Debian 12. Untuk Windows gunakan server-provisioning/windows/setup_windows_agent.ps1."
    exit 1
fi

if [[ -n "${PROFILE}" ]]; then
    if [[ "${PROFILE}" == "hub-k31am" ]]; then
        DEVICE_TYPE="${DEVICE_TYPE:-pc}"
        ROLES_CSV="${ROLES_CSV:-agent,hub,vault}"
    elif [[ "${PROFILE}" == "laptop-agent" ]]; then
        DEVICE_TYPE="${DEVICE_TYPE:-laptop}"
        ROLES_CSV="${ROLES_CSV:-agent}"
    else
        err "Profil tidak valid: '${PROFILE}'. Hanya mendukung 'hub-k31am' atau 'laptop-agent'."
        exit 1
    fi
fi

if [[ -z "${DEVICE_TYPE}" || -z "${ROLES_CSV}" ]]; then
    err "Wajib menentukan --profile <hub-k31am|laptop-agent> ATAU kombinasi --device <pc|laptop> --roles <csv>."
    usage
    exit 1
fi

if [[ "${DEVICE_TYPE}" != "pc" && "${DEVICE_TYPE}" != "laptop" ]]; then
    err "--device tidak valid: '${DEVICE_TYPE}'. Pilih 'pc' atau 'laptop'."
    exit 1
fi

IFS=',' read -r -a _roles_arr <<< "${ROLES_CSV}"
for _r in "${_roles_arr[@]}"; do
    _r_clean="$(printf '%s' "${_r}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
    case "${_r_clean}" in
        agent) ROLE_AGENT=true ;;
        hub)   ROLE_HUB=true ;;
        vault) ROLE_VAULT=true ;;
        "") ;;
        *)
            err "Role tidak dikenal di --roles: '${_r}'. Role yang didukung: agent, hub, vault."
            exit 1
            ;;
    esac
done

if [[ -z "${PROFILE}" ]]; then
    if [[ "${ROLE_HUB}" == "true" ]]; then
        PROFILE="hub-k31am"
    else
        PROFILE="laptop-agent"
    fi
fi

if [[ "${EUID}" -ne 0 ]]; then
    err "setup_server.sh harus dijalankan sebagai root (gunakan sudo)."
    exit 1
fi

if [[ ! -f "${SHARED_CONTRACT}" || ! -f "${SHARED_SCHEMA}" ]]; then
    err "Kontrak SSOT tidak ditemukan di ${REPO_ROOT}/shared/{contract.yaml,schema.sql}."
    exit 1
fi

# ------------------------------------------------------------------------------
# Helper Utilitas Idempotent
# ------------------------------------------------------------------------------
upsert_env_kv() {
    local file="$1"
    local key="$2"
    local val="$3"
    touch "${file}"
    if grep -Eq "^${key}=" "${file}"; then
        sed -i "s|^${key}=.*|${key}=${val}|" "${file}"
    else
        printf '%s=%s\n' "${key}" "${val}" >> "${file}"
    fi
}

upsert_conf_setting() {
    local file="$1"
    local key="$2"
    local val="$3"
    touch "${file}"
    if grep -Eq "^[#[:space:]]*${key}=" "${file}"; then
        sed -i -E "s|^[#[:space:]]*${key}=.*|${key}=${val}|" "${file}"
    else
        printf '%s=%s\n' "${key}" "${val}" >> "${file}"
    fi
}

verify_debian_bookworm() {
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        source /etc/os-release
        if [[ "${ID:-}" != "debian" || "${VERSION_CODENAME:-}" != "bookworm" ]]; then
            warn "OS terdeteksi '${PRETTY_NAME:-unknown}' (target kontrak adalah Debian 12 Bookworm)."
        else
            step "OS terverifikasi: ${PRETTY_NAME}"
        fi
    fi
}

# ------------------------------------------------------------------------------
# 1. Pembuatan User Non-Root & Hirarki Path Kontrak (/srv/ag/...)
# ------------------------------------------------------------------------------
setup_users_and_base_paths() {
    log "1. Menyiapkan akun non-root & direktori kontrak /srv/ag..."

    if ! getent group "${AGENT_GROUP}" >/dev/null; then
        groupadd "${AGENT_GROUP}"
    fi

    if ! id -u "${AGENT_USER}" >/dev/null 2>&1; then
        useradd -m -s /bin/bash -g "${AGENT_GROUP}" -G audio,video,netdev,plugdev "${AGENT_USER}"
        step "User non-root '${AGENT_USER}' dibuat."
    fi

    mkdir -p "${AG_ETC_DIR}" "${AG_BIN_DIR}" "${AG_STORAGE_DIR}"
    chown root:"${AGENT_GROUP}" "${AG_ETC_DIR}"
    chmod 0750 "${AG_ETC_DIR}"

    install -m 0644 "${SHARED_CONTRACT}" "${AG_ETC_DIR}/contract.yaml"
    install -m 0644 "${SHARED_SCHEMA}" "${AG_ETC_DIR}/schema.sql"

    # Direktori dasar /srv/ag dimiliki root:root agar tidak ada user yang bisa memanipulasi mountpoint induk
    mkdir -p /srv/ag
    chown root:root /srv/ag
    chmod 0755 /srv/ag

    # Abstraksi workspaces & ssd-state sesuai shared/contract.yaml
    mkdir -p \
        /srv/ag/workspaces/inbox \
        /srv/ag/workspaces/active \
        /srv/ag/workspaces/outbox \
        /srv/ag/workspaces/pkg-cache/npm \
        /srv/ag/workspaces/pkg-cache/pnpm-store \
        /srv/ag/workspaces/pkg-cache/pip \
        /srv/ag/workspaces/pkg-cache/uv \
        /srv/ag/workspaces/pkg-cache/pub-cache \
        /srv/ag/workspaces/pkg-cache/flutter-cache \
        /srv/ag/ssd-state/chromium-ux-profile \
        /srv/ag/ssd-state/runtime \
        "/home/${AGENT_USER}/.gemini"

    chown -R "${AGENT_USER}:${AGENT_GROUP}" \
        /srv/ag/workspaces \
        /srv/ag/ssd-state \
        "/home/${AGENT_USER}/.gemini"
    chmod 0750 /srv/ag/workspaces /srv/ag/ssd-state

    # Pastikan direktori runtime /run/ag selalu dibuat saat boot melalui systemd-tmpfiles
    cat > /etc/tmpfiles.d/ag-runtime.conf <<EOF
d /run/ag 0755 root ${AGENT_GROUP} -
EOF
    systemd-tmpfiles --create /etc/tmpfiles.d/ag-runtime.conf
}

# ------------------------------------------------------------------------------
# 2. Instalasi Paket Dasar Debian 12 XFCE4 X11, Tailscale, zram, Timeshift, UFW
# ------------------------------------------------------------------------------
install_common_packages() {
    log "2. Menginstal paket sistem umum Debian 12 XFCE4 X11..."
    export DEBIAN_FRONTEND=noninteractive

    apt-get update -qq
    apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        gnupg \
        lsb-release \
        apt-transport-https \
        zram-tools \
        gnome-keyring \
        libsecret-1-0 \
        libsecret-tools \
        libpam-gnome-keyring \
        timeshift \
        unattended-upgrades \
        apt-listchanges \
        ufw \
        zip \
        unzip \
        zstd \
        rsync \
        network-manager \
        sqlite3 \
        python3 \
        python3-yaml \
        jq \
        acl \
        psmisc \
        iproute2 \
        lightdm \
        xfce4 \
        xfce4-terminal \
        dbus-x11 \
        x11-xserver-utils

    # Instalasi Tailscale resmi untuk Debian 12 (Bookworm) bila belum ada
    if ! command -v tailscale >/dev/null 2>&1; then
        step "Menambahkan repositori resmi Tailscale untuk Debian Bookworm..."
        install -m 0755 -d /usr/share/keyrings
        curl -fsSL https://pkgs.tailscale.com/stable/debian/bookworm.noarmor.gpg \
            -o /usr/share/keyrings/tailscale-archive-keyring.gpg
        chmod 0644 /usr/share/keyrings/tailscale-archive-keyring.gpg
        curl -fsSL https://pkgs.tailscale.com/stable/debian/bookworm.tailscale-keyring.list \
            -o /etc/apt/sources.list.d/tailscale.list
        apt-get update -qq
        apt-get install -y tailscale
    fi

    systemctl enable --now NetworkManager.service
    systemctl enable --now tailscaled.service
}

# ------------------------------------------------------------------------------
# 3. Konfigurasi zram (lz4, 50% RAM), Unattended Security Upgrades, & Timeshift
# ------------------------------------------------------------------------------
configure_zram_updates_and_timeshift() {
    log "3. Mengonfigurasi zram (lz4, 50% RAM), unattended-upgrades, dan Timeshift..."

    # a) zram-tools: lz4 & 50% RAM
    cat > /etc/default/zramswap <<'EOF'
# Dikelola oleh setup_server.sh (asus-k31am-agent-platform)
ALGO=lz4
PERCENT=50
PRIORITY=100
EOF
    systemctl enable zramswap.service
    systemctl restart zramswap.service || warn "Restart zramswap tertunda hingga reboot berikutnya."

    # b) unattended-upgrades: KHUSUS security patch saja + blacklist antigravity
    cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
EOF

    cat > /etc/apt/apt.conf.d/52ag-unattended-security-only <<'EOF'
// Hanya instal security patch resmi Debian Bookworm; jangan pernah auto-upgrade antigravity
Unattended-Upgrade::Origins-Pattern {
    "origin=Debian,codename=${distro_codename}-security,label=Debian-Security";
};
Unattended-Upgrade::Package-Blacklist {
    "antigravity";
};
Unattended-Upgrade::Automatic-Reboot "false";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
EOF
    systemctl enable --now unattended-upgrades.service

    # c) Timeshift: Buat konfigurasi baseline RSYNC di partisi root SSD jika belum ada
    if [[ ! -f /etc/timeshift/timeshift.json ]]; then
        mkdir -p /etc/timeshift
        local root_src root_uuid
        root_src="$(findmnt -n -o SOURCE / || true)"
        root_uuid="$(blkid -s UUID -o value "${root_src}" 2>/dev/null || echo "")"
        cat > /etc/timeshift/timeshift.json <<EOF
{
  "backup_device_uuid" : "${root_uuid}",
  "parent_device_uuid" : "",
  "do_first_run" : "false",
  "btrfs_mode" : "false",
  "include_btrfs_home_for_backup" : "false",
  "include_btrfs_home_for_restore" : "false",
  "stop_cron_emails" : "true",
  "schedule_monthly" : "false",
  "schedule_weekly" : "false",
  "schedule_daily" : "false",
  "schedule_hourly" : "false",
  "schedule_boot" : "false",
  "count_monthly" : "2",
  "count_weekly" : "3",
  "count_daily" : "5",
  "count_hourly" : "6",
  "count_boot" : "5",
  "snapshot_size" : "0",
  "snapshot_count" : "0",
  "date_format" : "%Y-%m-%d %H:%M:%S",
  "exclude" : [
    "/srv/ag/**",
    "/home/**"
  ],
  "exclude-apps" : []
}
EOF
        step "Konfigurasi baseline Timeshift (/etc/timeshift/timeshift.json) dibuat."
    fi

    # d) Kunci versi Antigravity (apt-mark hold) + pasang safe_upgrade_ag.sh
    install -m 0755 "${SCRIPT_DIR}/safe_upgrade_ag.sh" "${AG_BIN_DIR}/safe_upgrade_ag.sh"
    ln -sfn "${AG_BIN_DIR}/safe_upgrade_ag.sh" /usr/local/sbin/safe_upgrade_ag.sh

    if dpkg-query -W -f='${Status}' antigravity 2>/dev/null | grep -q "install ok installed"; then
        apt-mark hold antigravity
        step "Versi paket 'antigravity' telah dikunci dengan apt-mark hold."
    else
        warn "Paket 'antigravity' belum terpasang saat ini; segera jalankan 'sudo apt-mark hold antigravity' setelah instalasi paketnya."
    fi
}

# ------------------------------------------------------------------------------
# 4. Konfigurasi LightDM Auto-Login X11 (DISPLAY=:0 Ready-Steady)
# ------------------------------------------------------------------------------
configure_lightdm_x11_autologin() {
    log "4. Mengonfigurasi LightDM Auto-Login XFCE4 X11 (DISPLAY=:0)..."

    mkdir -p /etc/lightdm/lightdm.conf.d
    cat > /etc/lightdm/lightdm.conf.d/50-ag-autologin.conf <<EOF
[Seat:*]
autologin-user=${AGENT_USER}
autologin-user-timeout=0
user-session=xfce
autologin-session=xfce
greeter-hide-users=false
EOF

    cat > "/home/${AGENT_USER}/.dmrc" <<'EOF'
[Desktop]
Session=xfce
EOF
    chown "${AGENT_USER}:${AGENT_GROUP}" "/home/${AGENT_USER}/.dmrc"
    chmod 0644 "/home/${AGENT_USER}/.dmrc"

    # Matikan screen blanking & DPMS sleep pada DISPLAY=:0 agar UX Chromium selalu siap
    local autostart_dir="/home/${AGENT_USER}/.config/autostart"
    mkdir -p "${autostart_dir}"
    cat > "${autostart_dir}/ag-x11-ready-steady.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Antigravity X11 Ready-Steady Session
Comment=Disable X11 DPMS blanking and unlock keyring environment on DISPLAY=:0
Exec=/bin/sh -c "xset s off -dpms; xset s noblank"
Terminal=false
Hidden=false
NoDisplay=false
X-GNOME-Autostart-enabled=true
EOF
    chown -R "${AGENT_USER}:${AGENT_GROUP}" "/home/${AGENT_USER}/.config"

    systemctl set-default graphical.target
    systemctl enable lightdm.service
}

# ------------------------------------------------------------------------------
# 5. Konfigurasi Firewall UFW (Hanya LAN Privat & tailscale0)
# ------------------------------------------------------------------------------
configure_ufw_firewall() {
    log "5. Mengonfigurasi firewall UFW (hanya LAN & tailscale0)..."

    ufw --force default deny incoming
    ufw --force default allow outgoing

    # Izinkan seluruh komunikasi terenkripsi di dalam mesh tailscale0
    ufw allow in on tailscale0 comment 'AG Tailscale Mesh'
    if [[ "${ROLE_VAULT}" == "true" ]]; then
        ufw allow in on tailscale0 to any port 8484 proto tcp comment 'AG Tailscale PrakosoDrive Vault'
        ufw allow from 100.64.0.0/10 to any port 8484 proto tcp comment 'AG Tailscale CGNAT PrakosoDrive Vault'
    fi

    # Izinkan akses dari subnet LAN lokal (RFC1918) untuk SSH & FastAPI Hub (:8765)
    local lan_cidr
    for lan_cidr in 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12; do
        ufw allow from "${lan_cidr}" to any port 22 proto tcp comment 'AG LAN SSH'
        if [[ "${ROLE_HUB}" == "true" ]]; then
            ufw allow from "${lan_cidr}" to any port 8765 proto tcp comment 'AG LAN Control Plane API'
        fi
        if [[ "${ROLE_VAULT}" == "true" ]]; then
            ufw allow from "${lan_cidr}" to any port 445 proto tcp comment 'AG LAN Samba SMB3 Vault'
            ufw allow from "${lan_cidr}" to any port 8484 proto tcp comment 'AG LAN PrakosoDrive Vault'
        fi
        if [[ "${ENABLE_REMOTE_DESKTOP}" == "true" ]]; then
            ufw allow from "${lan_cidr}" to any port "${NOVNC_PORT}" proto tcp comment 'AG LAN noVNC Remote Desktop'
            ufw allow from "${lan_cidr}" to any port 21118 proto tcp comment 'AG LAN RustDesk Direct'
        fi
    done

    ufw --force enable
    step "UFW aktif (port publik tertutup; akses dibatasi ke LAN & tailscale0)."
}

# ------------------------------------------------------------------------------
# 6. Keamanan Non-Root Sudoers, Failover Jaringan, & Safe-Idle Shutdown Gate
# ------------------------------------------------------------------------------
configure_security_network_and_shutdown_gate() {
    log "6. Memasang aturan sudoers minimal, failover nmcli, dan Safe-Idle Shutdown Gate..."

    # a) Helper read-only & aturan /etc/sudoers.d/ag-platform (nmcli, poweroff, vault *.agpart gate)
    cat > "${AG_BIN_DIR}/check_vault_agpart.sh" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail
for d in "/srv/ag/personal" "/var/lib/ag-prakosodrive"; do
    if [[ -d "${d}" ]]; then
        found="$(find "${d}" -type f -name '*.agpart' -print -quit 2>/dev/null || true)"
        if [[ -n "${found}" ]]; then
            exit 1
        fi
    fi
done
exit 0
EOF
    chown root:root "${AG_BIN_DIR}/check_vault_agpart.sh"
    chmod 0755 "${AG_BIN_DIR}/check_vault_agpart.sh"

    local sudoers_src="${SCRIPT_DIR}/configs/sudoers-ag-platform"
    local sudoers_dst="/etc/sudoers.d/ag-platform"
    visudo -cf "${sudoers_src}"
    install -o root -g root -m 0440 "${sudoers_src}" "${sudoers_dst}"
    step "Aturan sudoers minimal terpasang di ${sudoers_dst}."

    # b) Failover Jaringan (LAN=100, Wi-Fi=50/40/30)
    install -m 0755 "${SCRIPT_DIR}/configure_network.sh" "${AG_BIN_DIR}/configure_network.sh"
    ln -sfn "${AG_BIN_DIR}/configure_network.sh" /usr/local/sbin/configure_network.sh

    if [[ ! -f "${AG_ETC_DIR}/wifi-failover.env" ]]; then
        cat > "${AG_ETC_DIR}/wifi-failover.env" <<'EOF'
# Template Daftar SSID Wi-Fi Rumah (Dikelola oleh configure_network.sh)
# Prioritas Kabel LAN terkunci pada 100.
WIFI_1_CONN_NAME="ag-wifi-home-1"
WIFI_1_SSID="CHANGE_ME_HOME_WIFI_MAIN"
WIFI_1_PSK=""

WIFI_2_CONN_NAME="ag-wifi-home-2"
WIFI_2_SSID="CHANGE_ME_HOME_WIFI_2G"
WIFI_2_PSK=""

WIFI_3_CONN_NAME="ag-wifi-home-3"
WIFI_3_SSID="CHANGE_ME_PHONE_HOTSPOT"
WIFI_3_PSK=""
EOF
        chown root:"${AGENT_GROUP}" "${AG_ETC_DIR}/wifi-failover.env"
        chmod 0640 "${AG_ETC_DIR}/wifi-failover.env"
    fi
    "${AG_BIN_DIR}/configure_network.sh" --apply || warn "Penerapan awal nmcli gagal sebagian; periksa koneksi NetworkManager."

    # c) Safe-Idle Shutdown Gate (service berjalan sebagai non-root User=ag-agent)
    install -m 0755 "${SCRIPT_DIR}/safe_shutdown_gate.sh" "${AG_BIN_DIR}/safe_shutdown_gate.sh"
    install -m 0644 "${SCRIPT_DIR}/ag-safe-shutdown.service" /etc/systemd/system/ag-safe-shutdown.service
    install -m 0644 "${SCRIPT_DIR}/ag-safe-shutdown.timer" /etc/systemd/system/ag-safe-shutdown.timer

    # d) Remote Desktop (x11vnc + websockify noVNC pada DISPLAY=:0)
    if [[ "${ENABLE_REMOTE_DESKTOP}" == "true" && "${ROLE_AGENT}" == "true" ]]; then
        export DEBIAN_FRONTEND=noninteractive
        apt-get install -y --no-install-recommends x11vnc websockify novnc

        if [[ ! -f "${AG_ETC_DIR}/vnc.passwd" ]]; then
            local init_vnc_pw
            init_vnc_pw="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 16)"
            x11vnc -storepasswd "${init_vnc_pw}" "${AG_ETC_DIR}/vnc.passwd" >/dev/null
            chown "${AGENT_USER}:${AGENT_GROUP}" "${AG_ETC_DIR}/vnc.passwd"
            chmod 0600 "${AG_ETC_DIR}/vnc.passwd"
            printf '%s\n' "${init_vnc_pw}" > "${AG_ETC_DIR}/vnc-initial-password.txt"
            chmod 0600 "${AG_ETC_DIR}/vnc-initial-password.txt"
            step "Password VNC acak dibuat di ${AG_ETC_DIR}/vnc.passwd (chmod 600)."
        fi

        cat > "${AG_BIN_DIR}/run_remote_desktop.sh" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail

NOVNC_PORT="${AG_REMOTE_PORT:-6080}"
VNC_PASS_FILE="/etc/ag/vnc.passwd"
TS_IP="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
BIND_ADDR="${TS_IP:-0.0.0.0}"

x11vnc -display "${DISPLAY:-:0}" -auth "${XAUTHORITY:-/home/ag-agent/.Xauthority}" \
    -rfbauth "${VNC_PASS_FILE}" -localhost -rfbport 5900 -shared -forever -bg -o /tmp/ag-x11vnc.log

exec websockify --web /usr/share/novnc "${BIND_ADDR}:${NOVNC_PORT}" 127.0.0.1:5900
EOF
        chmod 0755 "${AG_BIN_DIR}/run_remote_desktop.sh"
        install -m 0644 "${SCRIPT_DIR}/configs/ag-remote-desktop.service" /etc/systemd/system/ag-remote-desktop.service
        systemctl enable --now ag-remote-desktop.service || warn "ag-remote-desktop.service menunggu sesi X11 DISPLAY=:0 siap."
    fi

    systemctl daemon-reload
    systemctl enable --now ag-safe-shutdown.timer
    step "Timer ag-safe-shutdown.timer aktif (19:00 s/d 05:30 setiap 2 menit)."
}

# ------------------------------------------------------------------------------
# 7A. Profil Khusus: --profile hub-k31am (ASUS K31AM-J)
# ------------------------------------------------------------------------------
provision_profile_hub_k31am() {
    log "7. Menjalankan konfigurasi khusus profil HUB (hub-k31am)..."

    # a) Buat user & grup non-root khusus Personal Vault (terisolasi dari ag-agent!)
    if ! getent group "${VAULT_GROUP}" >/dev/null; then
        groupadd --system "${VAULT_GROUP}"
    fi
    if ! id -u "${VAULT_USER}" >/dev/null 2>&1; then
        useradd --system --gid "${VAULT_GROUP}" --home-dir /srv/ag/personal \
            --no-create-home --shell /usr/sbin/nologin "${VAULT_USER}"
    fi
    # Pastikan ag-agent TIDAK tergabung dalam grup ag-vault
    if id -nG "${AGENT_USER}" | tr ' ' '\n' | grep -Fxq "${VAULT_GROUP}"; then
        gpasswd -d "${AGENT_USER}" "${VAULT_GROUP}"
    fi

    # b) Topologi Penyimpanan Personal Vault (150 GB sparse loopback SSD / HDD AG_VAULT_HDD)
    install -m 0644 "${SCRIPT_DIR}/storage-topology.yaml" "${AG_ETC_DIR}/storage-topology.yaml"
    install -m 0755 "${SCRIPT_DIR}/ag_storage_resolver.py" "${AG_STORAGE_DIR}/ag_storage_resolver.py"
    install -m 0755 "${SCRIPT_DIR}/migrate_ssd_to_hdd.sh" "${AG_STORAGE_DIR}/migrate_ssd_to_hdd.sh"
    ln -sfn "${AG_STORAGE_DIR}/migrate_ssd_to_hdd.sh" /usr/local/sbin/migrate_ssd_to_hdd.sh

    python3 "${AG_STORAGE_DIR}/ag_storage_resolver.py" --config "${AG_ETC_DIR}/storage-topology.yaml" --apply

    # Verifikasi keras: user Antigravity (ag-agent) DILARANG punya izin tulis ke /srv/ag/personal
    if runuser -u "${AGENT_USER}" -- test -w /srv/ag/personal; then
        err "FATAL: User '${AGENT_USER}' masih memiliki izin tulis ke /srv/ag/personal!"
        exit 1
    fi
    step "Isolasi Personal Vault terverifikasi: '${AGENT_USER}' TIDAK memiliki izin tulis ke /srv/ag/personal."

    mkdir -p /srv/ag/personal/{users,shared,.trash,.thumbnails}
    chown "${VAULT_USER}:${VAULT_GROUP}" /srv/ag/personal/{users,shared,.trash,.thumbnails}
    chmod 0750 /srv/ag/personal/{users,shared,.trash,.thumbnails}
    step "Struktur direktori PrakosoDrive siap di /srv/ag/personal/{users,shared,.trash,.thumbnails}."

    # c) Inisialisasi Database SQLite WAL Hub (/srv/ag/ssd-state/hub.db) hanya jika role hub aktif
    if [[ "${ROLE_HUB}" == "true" ]]; then
        local hub_db="/srv/ag/ssd-state/hub.db"
        runuser -u "${AGENT_USER}" -- sqlite3 "${hub_db}" < "${AG_ETC_DIR}/schema.sql"
        chmod 0640 "${hub_db}"
        step "Database SQLite WAL siap di ${hub_db}."
    fi

    # d) Instalasi & Konfigurasi Samba (SMB3 LAN)
    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y --no-install-recommends samba

    install -m 0644 "${SCRIPT_DIR}/configs/smb-ag-vault.conf" /etc/samba/ag-vault.conf
    if ! grep -Fq "include = /etc/samba/ag-vault.conf" /etc/samba/smb.conf; then
        printf '\n# Dikelola oleh setup_server.sh (HUB_AGENT Personal Vault)\ninclude = /etc/samba/ag-vault.conf\n' >> /etc/samba/smb.conf
    fi
    testparm -s >/dev/null
    systemctl enable --now smbd.service nmbd.service
    step "Samba SMB3 LAN aktif untuk share [PersonalVault] (set password SMB dengan: sudo smbpasswd -a ${VAULT_USER})."

    # e) Persiapan Infrastruktur Layanan PrakosoDrive (Port 8484, Non-Root ag-vault)
    systemctl disable --now ag-filebrowser.service 2>/dev/null || true
    rm -f /etc/systemd/system/ag-filebrowser.service

    mkdir -p /var/lib/ag-prakosodrive
    chown -R "${VAULT_USER}:${VAULT_GROUP}" /var/lib/ag-prakosodrive
    chmod 0750 /var/lib/ag-prakosodrive

    cat > "${AG_BIN_DIR}/register_vault_node.sh" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail

AG_ENV_FILE="${AG_ENV_FILE:-/etc/ag/ag.env}"
if [[ -r "${AG_ENV_FILE}" ]]; then
    # shellcheck disable=SC1090
    source "${AG_ENV_FILE}"
fi

DRIVE_HUB_URL="${AG_PRAKOSODRIVE_HUB_URL:-}"
if [[ -z "${DRIVE_HUB_URL}" && -n "${AG_HUB_BASE_URL:-}" ]]; then
    DRIVE_HUB_URL="${AG_HUB_BASE_URL%:8765}:8484"
fi
if [[ -z "${DRIVE_HUB_URL}" ]]; then
    exit 0
fi

VAULT_ROOT="${AG_PERSONAL_VAULT_PATH:-/srv/ag/personal}"
DRIVE_PORT="${AG_PRAKOSODRIVE_PORT:-8484}"
TS_IP="${AG_TAILSCALE_IP:-$(tailscale ip -4 2>/dev/null | head -n 1 || echo '127.0.0.1')}"
NODE_ID="${AG_DEVICE_ID:-$(hostname -s 2>/dev/null || echo 'ag-vault-node')}"
NODE_NAME="${AG_DEVICE_NAME:-${NODE_ID}}"
IS_LAPTOP_JSON="false"
if [[ "${AG_IS_LAPTOP:-false}" == "true" ]]; then
    IS_LAPTOP_JSON="true"
fi
TIER="${AG_PRAKOSODRIVE_NODE_TIER:-secondary_warm}"

TOTAL_BYTES=0
FREE_BYTES=0
if [[ -d "${VAULT_ROOT}" ]]; then
    read -r TOTAL_BYTES FREE_BYTES < <(df -PB1 "${VAULT_ROOT}" 2>/dev/null | awk 'NR==2 {print $2, $4}' || echo "0 0")
fi

PAYLOAD="$(jq -nc \
    --arg node_id "${NODE_ID}" \
    --arg node_name "${NODE_NAME}" \
    --arg os_type "linux" \
    --argjson is_laptop "${IS_LAPTOP_JSON}" \
    --arg drive_base_url "http://${TS_IP}:${DRIVE_PORT}" \
    --arg storage_root "${VAULT_ROOT}" \
    --arg storage_tier "${TIER}" \
    --argjson total_bytes "${TOTAL_BYTES:-0}" \
    --argjson free_bytes "${FREE_BYTES:-0}" \
    '{node_id: $node_id, node_name: $node_name, os_type: $os_type, is_laptop: $is_laptop, drive_base_url: $drive_base_url, storage_root: $storage_root, storage_tier: $storage_tier, total_bytes: $total_bytes, free_bytes: $free_bytes}')"

AUTH_ARGS=()
if [[ -n "${AG_DEVICE_BEARER_TOKEN:-}" ]]; then
    AUTH_ARGS=(-H "Authorization: Bearer ${AG_DEVICE_BEARER_TOKEN}")
fi

if curl -fsS --max-time 8 -X POST \
    -H 'Content-Type: application/json' \
    "${AUTH_ARGS[@]}" \
    -d "${PAYLOAD}" \
    "${DRIVE_HUB_URL%/}/api/drive/nodes/register" >/dev/null 2>&1; then
    rm -f /etc/ag/pending_vault_registration.json
    exit 0
fi

printf '%s\n' "${PAYLOAD}" > /etc/ag/pending_vault_registration.json 2>/dev/null || true
chmod 0640 /etc/ag/pending_vault_registration.json 2>/dev/null || true
exit 1
EOF
    chmod 0755 "${AG_BIN_DIR}/register_vault_node.sh"

    cat > "${AG_BIN_DIR}/run_prakosodrive.sh" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail

export AG_PRAKOSODRIVE_PORT="${AG_PRAKOSODRIVE_PORT:-8484}"
export AG_PRAKOSODRIVE_ROOT="${AG_PRAKOSODRIVE_ROOT:-/srv/ag/personal}"
export AG_PRAKOSODRIVE_DB="${AG_PRAKOSODRIVE_DB:-/var/lib/ag-prakosodrive/drive.db}"

if [[ -x "/opt/ag/bin/register_vault_node.sh" && "${AG_DEVICE_ROLE:-}" != "HUB_AGENT" ]]; then
    /opt/ag/bin/register_vault_node.sh || true
fi

if [[ -x "/opt/ag/prakosodrive/.venv/bin/prakosodrive" ]]; then
    exec /opt/ag/prakosodrive/.venv/bin/prakosodrive
elif command -v prakosodrive >/dev/null 2>&1; then
    exec "$(command -v prakosodrive)"
fi

echo "[ag-prakosodrive] Binary PrakosoDrive belum terpasang di /opt/ag/prakosodrive/.venv/bin/prakosodrive." >&2
exit 1
EOF
    chmod 0755 "${AG_BIN_DIR}/run_prakosodrive.sh"

    install -m 0644 "${SCRIPT_DIR}/configs/ag-prakosodrive.service" /etc/systemd/system/ag-prakosodrive.service
    systemctl daemon-reload
    systemctl enable ag-prakosodrive.service
    if [[ -x "/opt/ag/prakosodrive/.venv/bin/prakosodrive" ]] || command -v prakosodrive >/dev/null 2>&1; then
        systemctl restart ag-prakosodrive.service
    else
        step "Unit ag-prakosodrive.service terdaftar (menunggu instalasi runtime PrakosoDrive)."
    fi

    # f) Konfigurasi identitas role di /etc/ag/ag.env
    if [[ "${ROLE_HUB}" == "true" ]]; then
        upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_ROLE" "HUB_AGENT"
        upsert_env_kv "${AG_ENV_FILE}" "AG_PRAKOSODRIVE_NODE_TIER" "primary_hot"
    else
        upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_ROLE" "LAPTOP_AGENT"
        upsert_env_kv "${AG_ENV_FILE}" "AG_PRAKOSODRIVE_NODE_TIER" "secondary_warm"
    fi
    upsert_env_kv "${AG_ENV_FILE}" "AG_IS_LAPTOP" "false"
    upsert_env_kv "${AG_ENV_FILE}" "AG_ENABLE_PERSONAL_VAULT" "true"
    upsert_env_kv "${AG_ENV_FILE}" "AG_PERSONAL_VAULT_PATH" "/srv/ag/personal"
    upsert_env_kv "${AG_ENV_FILE}" "AG_PRAKOSODRIVE_PORT" "8484"
    upsert_env_kv "${AG_ENV_FILE}" "AG_PRAKOSODRIVE_DB_PATH" "/var/lib/ag-prakosodrive/drive.db"
    upsert_env_kv "${AG_ENV_FILE}" "AG_SQLITE_DB_PATH" "/srv/ag/ssd-state/hub.db"
}

# ------------------------------------------------------------------------------
# 7B. Profil Khusus: --profile laptop-agent (Laptop Bekas Worker Murni)
# ------------------------------------------------------------------------------
provision_profile_laptop_agent() {
    log "7. Menjalankan konfigurasi khusus profil LAPTOP AGENT (laptop-agent)..."

    # a) Pastikan Personal Vault TIDAK dibuat pada LAPTOP_AGENT kecuali role vault dipilih
    if [[ "${ROLE_VAULT}" != "true" ]]; then
        if [[ -d /srv/ag/personal ]] && ! mountpoint -q /srv/ag/personal; then
            rmdir /srv/ag/personal 2>/dev/null || warn "/srv/ag/personal ditemukan pada laptop-agent; kontrak melarang Personal Vault tanpa role vault!"
        fi
        step "Melewati instalasi Personal Vault, Samba, dan PrakosoDrive (worker murni)."
    else
        step "Mempertahankan Personal Vault & PrakosoDrive (:8484) pada Laptop Agent untuk Multi-Node Storage."
    fi

    # b) Atur HandleLidSwitch=ignore agar laptop tetap hidup saat layar ditutup
    upsert_conf_setting /etc/systemd/logind.conf "HandleLidSwitch" "ignore"
    upsert_conf_setting /etc/systemd/logind.conf "HandleLidSwitchExternalPower" "ignore"
    upsert_conf_setting /etc/systemd/logind.conf "HandleLidSwitchDocked" "ignore"

    mkdir -p /etc/systemd/logind.conf.d
    cat > /etc/systemd/logind.conf.d/50-ag-laptop-lid.conf <<'EOF'
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
LidSwitchIgnoreInhibited=no
EOF
    # Reload konfigurasi logind dengan SIGHUP agar tidak memutus sesi grafis X11 aktif
    systemctl kill -s HUP systemd-logind.service 2>/dev/null || true
    step "HandleLidSwitch=ignore aktif di /etc/systemd/logind.conf."

    # c) Instal & Konfigurasi TLP untuk batas cas baterai 60% - 80%
    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y --no-install-recommends tlp

    # Hindari konflik layanan manajemen daya bila power-profiles-daemon ada
    if systemctl list-unit-files | grep -Fq "power-profiles-daemon.service"; then
        systemctl mask power-profiles-daemon.service >/dev/null 2>&1 || true
    fi

    mkdir -p /etc/tlp.d
    cat > /etc/tlp.d/50-ag-battery-thresholds.conf <<'EOF'
# Dikelola oleh setup_server.sh (--profile laptop-agent)
# Menjaga umur sel baterai laptop bekas yang menyala terus dengan ambang cas 60% - 80%
TLP_ENABLE=1
START_CHARGE_THRESH_BAT0=60
STOP_CHARGE_THRESH_BAT0=80
START_CHARGE_THRESH_BAT1=60
STOP_CHARGE_THRESH_BAT1=80
EOF
    systemctl enable --now tlp.service
    tlp start >/dev/null 2>&1 || warn "tlp start selesai dengan peringatan (beberapa vendor laptop lawas mungkin tidak mengekspos register threshold baterai di BIOS/EC)."
    step "TLP aktif dengan ambang pengisian baterai 60%–80%."

    # d) Konfigurasi identitas role di /etc/ag/ag.env
    upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_ROLE" "LAPTOP_AGENT"
    upsert_env_kv "${AG_ENV_FILE}" "AG_IS_LAPTOP" "true"
    if [[ "${ROLE_VAULT}" == "true" ]]; then
        upsert_env_kv "${AG_ENV_FILE}" "AG_ENABLE_PERSONAL_VAULT" "true"
    else
        upsert_env_kv "${AG_ENV_FILE}" "AG_ENABLE_PERSONAL_VAULT" "false"
    fi
    upsert_env_kv "${AG_ENV_FILE}" "AG_LOW_BATTERY_WARNING_PCT" "20"
}

# ------------------------------------------------------------------------------
# 8. Finalisasi File Environment (/etc/ag/ag.env) & Proses --pair-token Opsional
# ------------------------------------------------------------------------------
finalize_env_and_optional_pairing() {
    log "8. Menyelesaikan konfigurasi /etc/ag/ag.env & memproses --pair-token..."

    local host_slug ts_ip
    host_slug="$(hostname -s 2>/dev/null || echo 'ag-node')"
    ts_ip="$(tailscale ip -4 2>/dev/null | head -n 1 || echo '')"

    grep -Eq "^AG_DEVICE_ID=" "${AG_ENV_FILE}" 2>/dev/null || upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_ID" "${PROFILE}-${host_slug}"
    grep -Eq "^AG_DEVICE_NAME=" "${AG_ENV_FILE}" 2>/dev/null || upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_NAME" "\"${host_slug} (${PROFILE})\""
    upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_OS" "linux"
    upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_TYPE" "${DEVICE_TYPE}"
    upsert_env_kv "${AG_ENV_FILE}" "AG_ENABLED_ROLES" "${ROLES_CSV}"
    upsert_env_kv "${AG_ENV_FILE}" "AG_HUB_PORT" "8765"
    upsert_env_kv "${AG_ENV_FILE}" "AG_WORKSPACES_INBOX" "/srv/ag/workspaces/inbox"
    upsert_env_kv "${AG_ENV_FILE}" "AG_WORKSPACES_ACTIVE" "/srv/ag/workspaces/active"
    upsert_env_kv "${AG_ENV_FILE}" "AG_WORKSPACES_OUTBOX" "/srv/ag/workspaces/outbox"
    upsert_env_kv "${AG_ENV_FILE}" "AG_WORKSPACES_PKG_CACHE" "/srv/ag/workspaces/pkg-cache"
    upsert_env_kv "${AG_ENV_FILE}" "AG_SSD_STATE_ROOT" "/srv/ag/ssd-state"
    upsert_env_kv "${AG_ENV_FILE}" "AG_CHROMIUM_UX_PROFILE_PATH" "/srv/ag/ssd-state/chromium-ux-profile"
    upsert_env_kv "${AG_ENV_FILE}" "AG_HEARTBEAT_INTERVAL_SECONDS" "30"
    upsert_env_kv "${AG_ENV_FILE}" "AG_PAIRING_TOKEN_TTL_SECONDS" "900"
    upsert_env_kv "${AG_ENV_FILE}" "AG_REMOTE_PROTOCOL" "novnc"
    upsert_env_kv "${AG_ENV_FILE}" "AG_REMOTE_PORT" "${NOVNC_PORT}"
    if [[ -n "${ts_ip}" ]]; then
        upsert_env_kv "${AG_ENV_FILE}" "AG_REMOTE_DESKTOP_URL" "ws://${ts_ip}:${NOVNC_PORT}/websockify"
    fi

    if [[ -n "${ts_ip}" ]]; then
        upsert_env_kv "${AG_ENV_FILE}" "AG_TAILSCALE_IP" "${ts_ip}"
    fi
    if [[ -n "${HUB_URL}" ]]; then
        upsert_env_kv "${AG_ENV_FILE}" "AG_HUB_BASE_URL" "${HUB_URL%/}"
    fi
    if [[ "${ROLE_VAULT}" == "true" ]]; then
        local resolved_drive_hub="${DRIVE_HUB_URL%/}"
        if [[ -z "${resolved_drive_hub}" && -n "${HUB_URL}" ]]; then
            resolved_drive_hub="${HUB_URL%/}"
            resolved_drive_hub="${resolved_drive_hub%:8765}:8484"
        elif [[ -z "${resolved_drive_hub}" && "${ROLE_HUB}" == "true" ]]; then
            resolved_drive_hub="http://${ts_ip:-127.0.0.1}:8484"
        fi
        if [[ -n "${resolved_drive_hub}" ]]; then
            upsert_env_kv "${AG_ENV_FILE}" "AG_PRAKOSODRIVE_HUB_URL" "${resolved_drive_hub}"
        fi
        if [[ -n "${ts_ip}" ]]; then
            upsert_env_kv "${AG_ENV_FILE}" "AG_PRAKOSODRIVE_BASE_URL" "http://${ts_ip}:8484"
        fi
    fi

    chown root:"${AGENT_GROUP}" "${AG_ENV_FILE}"
    chmod 0640 "${AG_ENV_FILE}"

    # Proses --pair-token jika diberikan
    if [[ -n "${PAIR_TOKEN}" ]]; then
        local target_hub="${HUB_URL%/}"
        if [[ -z "${target_hub}" ]]; then
            target_hub="$(awk -F= '/^AG_HUB_BASE_URL=/ {print $2}' "${AG_ENV_FILE}" | tail -n 1)"
        fi

        local is_laptop_json="false"
        local bat_json="null"
        if [[ "${DEVICE_TYPE}" == "laptop" ]]; then
            is_laptop_json="true"
            if [[ -r /sys/class/power_supply/BAT0/capacity ]]; then
                bat_json="$(cat /sys/class/power_supply/BAT0/capacity 2>/dev/null || echo 'null')"
            fi
        fi

        local paired_ok=false
        if [[ -n "${target_hub}" ]]; then
            step "Mencoba menukarkan --pair-token ke ${target_hub}/api/devices/pair..."
            local payload resp
            payload="$(jq -nc \
                --arg token "${PAIR_TOKEN}" \
                --arg name "${host_slug}" \
                --arg os_type "linux" \
                --arg ts_ip "${ts_ip}" \
                --argjson is_laptop "${is_laptop_json}" \
                --argjson battery_pct "${bat_json}" \
                '{pairing_token: $token, name: $name, os_type: $os_type, tailscale_ip: $ts_ip, is_laptop: $is_laptop, battery_pct: $battery_pct}')"

            if resp="$(curl -fsS --max-time 10 -X POST \
                -H 'Content-Type: application/json' \
                -d "${payload}" \
                "${target_hub}/api/devices/pair" 2>/dev/null)"; then
                local issued_id issued_token
                issued_id="$(printf '%s' "${resp}" | jq -r '.device_id // empty')"
                issued_token="$(printf '%s' "${resp}" | jq -r '.access_token // empty')"
                if [[ -n "${issued_id}" && -n "${issued_token}" ]]; then
                    upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_ID" "${issued_id}"
                    upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_BEARER_TOKEN" "${issued_token}"
                    rm -f "${AG_ETC_DIR}/pending_pair_token"
                    paired_ok=true
                    step "Pairing berhasil! device_id='${issued_id}' terdaftar di Hub."
                fi
            fi
        fi

        if [[ "${paired_ok}" != "true" ]]; then
            printf '%s\n' "${PAIR_TOKEN}" > "${AG_ETC_DIR}/pending_pair_token"
            chown root:"${AGENT_GROUP}" "${AG_ETC_DIR}/pending_pair_token"
            chmod 0640 "${AG_ETC_DIR}/pending_pair_token"
            warn "Hub belum dapat dihubungi saat ini; pair-token disimpan aman di ${AG_ETC_DIR}/pending_pair_token (ingat TTL kontrak adalah 15 menit)."
        fi
    fi

    if [[ "${ROLE_VAULT}" == "true" && "${ROLE_HUB}" != "true" && -x "${AG_BIN_DIR}/register_vault_node.sh" ]]; then
        if "${AG_BIN_DIR}/register_vault_node.sh"; then
            step "Node penyimpanan vault berhasil didaftarkan ke Hub PrakosoDrive."
        else
            warn "Hub PrakosoDrive belum dapat dihubungi; registrasi vault ditunda di ${AG_ETC_DIR}/pending_vault_registration.json."
        fi
    fi
}

# ------------------------------------------------------------------------------
# Eksekusi Utama
# ------------------------------------------------------------------------------
verify_debian_bookworm
setup_users_and_base_paths
install_common_packages
configure_zram_updates_and_timeshift
configure_lightdm_x11_autologin
configure_ufw_firewall
configure_security_network_and_shutdown_gate

if [[ "${ROLE_VAULT}" == "true" ]]; then
    provision_profile_hub_k31am
else
    # Pastikan Personal Vault tidak dibuat bila role vault tidak dipilih
    if [[ -d /srv/ag/personal ]] && ! mountpoint -q /srv/ag/personal; then
        rmdir /srv/ag/personal 2>/dev/null || warn "/srv/ag/personal ditemukan namun role vault tidak aktif."
    fi
    if [[ "${ROLE_HUB}" == "true" ]]; then
        local_hub_db="/srv/ag/ssd-state/hub.db"
        runuser -u "${AGENT_USER}" -- sqlite3 "${local_hub_db}" < "${AG_ETC_DIR}/schema.sql"
        chmod 0640 "${local_hub_db}"
        upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_ROLE" "HUB_AGENT"
        upsert_env_kv "${AG_ENV_FILE}" "AG_ENABLE_PERSONAL_VAULT" "false"
        upsert_env_kv "${AG_ENV_FILE}" "AG_SQLITE_DB_PATH" "${local_hub_db}"
    fi
fi

if [[ "${DEVICE_TYPE}" == "laptop" ]]; then
    provision_profile_laptop_agent
    # Pertahankan HUB_AGENT bila role hub ikut diaktifkan pada laptop
    if [[ "${ROLE_HUB}" == "true" ]]; then
        upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_ROLE" "HUB_AGENT"
    fi
else
    if [[ "${ROLE_HUB}" != "true" ]]; then
        upsert_env_kv "${AG_ENV_FILE}" "AG_DEVICE_ROLE" "LAPTOP_AGENT"
    fi
    upsert_env_kv "${AG_ENV_FILE}" "AG_IS_LAPTOP" "false"
    if [[ "${ROLE_VAULT}" != "true" ]]; then
        upsert_env_kv "${AG_ENV_FILE}" "AG_ENABLE_PERSONAL_VAULT" "false"
    fi
fi

finalize_env_and_optional_pairing

log "Provisioning selesai (os=${OS_TYPE}, device=${DEVICE_TYPE}, roles=${ROLES_CSV})!"
