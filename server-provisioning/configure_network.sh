#!/usr/bin/env bash
# ==============================================================================
# configure_network.sh — Template & Orkestrator Failover Jaringan (nmcli)
# Berlaku untuk: --profile hub-k31am & --profile laptop-agent
#
# Hierarki Prioritas Autoconnect & Route Metric:
#   - Kabel LAN (Ethernet) : priority = 100, route-metric = 100 (Utama)
#   - SSID Wi-Fi Rumah #1  : priority = 50,  route-metric = 200 (Failover 1)
#   - SSID Wi-Fi Rumah #2  : priority = 40,  route-metric = 210 (Failover 2)
#   - SSID Wi-Fi Rumah #3  : priority = 30,  route-metric = 220 (Failover 3 / Hotspot)
#
# Keamanan:
#   Dapat dijalankan langsung oleh root (saat provisioning) maupun oleh user
#   non-root `ag-agent` menggunakan aturan sudoers minimal (`sudo -n /usr/bin/nmcli`).
# ==============================================================================

set -Eeuo pipefail

NETWORK_CONF_FILE="${AG_NETWORK_CONF_FILE:-/etc/ag/wifi-failover.env}"
DRY_RUN=false
ACTION="apply"
SET_SLOT=""
SET_SSID=""
SET_PSK=""

# Nilai default template (dapat di-override lewat /etc/ag/wifi-failover.env atau env)
LAN_CONN_NAME="${LAN_CONN_NAME:-ag-lan-primary}"
LAN_PRIORITY=100
LAN_METRIC=100

WIFI_1_CONN_NAME="${WIFI_1_CONN_NAME:-ag-wifi-home-1}"
WIFI_1_SSID="${WIFI_1_SSID:-CHANGE_ME_HOME_WIFI_MAIN}"
WIFI_1_PSK="${WIFI_1_PSK:-}"
WIFI_1_PRIORITY=50
WIFI_1_METRIC=200

WIFI_2_CONN_NAME="${WIFI_2_CONN_NAME:-ag-wifi-home-2}"
WIFI_2_SSID="${WIFI_2_SSID:-CHANGE_ME_HOME_WIFI_2G}"
WIFI_2_PSK="${WIFI_2_PSK:-}"
WIFI_2_PRIORITY=40
WIFI_2_METRIC=210

WIFI_3_CONN_NAME="${WIFI_3_CONN_NAME:-ag-wifi-home-3}"
WIFI_3_SSID="${WIFI_3_SSID:-CHANGE_ME_PHONE_HOTSPOT}"
WIFI_3_PSK="${WIFI_3_PSK:-}"
WIFI_3_PRIORITY=30
WIFI_3_METRIC=220

log()  { printf '[ag-network] %s\n' "$*"; }
warn() { printf '[ag-network][WARN] %s\n' "$*" >&2; }
err()  { printf '[ag-network][ERROR] %s\n' "$*" >&2; }

usage() {
    cat <<'EOF'
Penggunaan:
  configure_network.sh [--apply] [--dry-run]
  configure_network.sh --set-wifi <1|2|3> <SSID> <PASSWORD> [--dry-run]
  configure_network.sh --status

Prioritas Terkunci:
  Kabel LAN   : 100
  Wi-Fi Slot 1: 50
  Wi-Fi Slot 2: 40
  Wi-Fi Slot 3: 30
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --apply)
            ACTION="apply"
            shift
            ;;
        --status)
            ACTION="status"
            shift
            ;;
        --set-wifi)
            if [[ $# -lt 4 ]]; then
                err "--set-wifi membutuhkan 3 parameter: <1|2|3> <SSID> <PASSWORD>"
                exit 1
            fi
            ACTION="set-wifi"
            SET_SLOT="$2"
            SET_SSID="$3"
            SET_PSK="$4"
            shift 4
            ;;
        --dry-run)
            DRY_RUN=true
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

# Muat file konfigurasi opsional jika tersedia dan dapat dibaca
if [[ -r "${NETWORK_CONF_FILE}" ]]; then
    # shellcheck disable=SC1090
    source "${NETWORK_CONF_FILE}"
fi

run_nmcli() {
    if [[ "${DRY_RUN}" == "true" ]]; then
        # Sensor password pada log dry-run
        local sanitized=()
        local mask_next=false
        for arg in "$@"; do
            if [[ "${mask_next}" == "true" ]]; then
                sanitized+=("********")
                mask_next=false
            elif [[ "${arg}" == "wifi-sec.psk" || "${arg}" == "password" ]]; then
                sanitized+=("${arg}")
                mask_next=true
            else
                sanitized+=("${arg}")
            fi
        done
        log "[DRY-RUN] nmcli ${sanitized[*]}"
        return 0
    fi

    if [[ "${EUID}" -eq 0 ]]; then
        /usr/bin/nmcli "$@"
    else
        sudo -n /usr/bin/nmcli "$@"
    fi
}

query_nmcli() {
    if ! command -v nmcli >/dev/null 2>&1; then
        return 0
    fi
    if [[ "${EUID}" -eq 0 ]]; then
        /usr/bin/nmcli "$@"
    else
        sudo -n /usr/bin/nmcli "$@"
    fi
}

connection_exists() {
    local target_name="$1"
    query_nmcli -t -f NAME connection show 2>/dev/null | grep -Fxq "${target_name}"
}

detect_first_iface_by_type() {
    local dev_type="$1"
    query_nmcli -t -f DEVICE,TYPE device status 2>/dev/null \
        | awk -F: -v t="${dev_type}" '$2 == t && $1 != "" {print $1; exit}'
}

configure_lan_priority() {
    local eth_iface="${AG_ETH_IFACE:-$(detect_first_iface_by_type ethernet)}"
    if [[ -z "${eth_iface}" ]]; then
        warn "Interface Ethernet tidak terdeteksi pada perangkat ini; melewati profil LAN."
        return 0
    fi

    # Cari koneksi ethernet yang sudah ada agar tidak memutus sesi SSH via LAN
    local existing_eth_conn
    existing_eth_conn="$(query_nmcli -t -f NAME,TYPE,DEVICE connection show --active 2>/dev/null \
        | awk -F: '$2 == "802-3-ethernet" {print $1; exit}')"

    if [[ -z "${existing_eth_conn}" ]]; then
        existing_eth_conn="$(query_nmcli -t -f NAME,TYPE connection show 2>/dev/null \
            | awk -F: '$2 == "802-3-ethernet" {print $1; exit}')"
    fi

    local target_conn="${existing_eth_conn:-${LAN_CONN_NAME}}"
    log "Mengatur prioritas Kabel LAN '${target_conn}' (${eth_iface}) -> priority=${LAN_PRIORITY}, metric=${LAN_METRIC}"

    if [[ -n "${existing_eth_conn}" ]] || connection_exists "${target_conn}"; then
        run_nmcli connection modify "${target_conn}" \
            connection.autoconnect yes \
            connection.autoconnect-priority "${LAN_PRIORITY}" \
            ipv4.route-metric "${LAN_METRIC}" \
            ipv6.route-metric "${LAN_METRIC}"
    else
        run_nmcli connection add \
            type ethernet \
            ifname "${eth_iface}" \
            con-name "${target_conn}" \
            connection.autoconnect yes \
            connection.autoconnect-priority "${LAN_PRIORITY}" \
            ipv4.method auto \
            ipv4.route-metric "${LAN_METRIC}" \
            ipv6.route-metric "${LAN_METRIC}"
    fi
}

upsert_wifi_profile() {
    local conn_name="$1"
    local ssid="$2"
    local psk="$3"
    local priority="$4"
    local metric="$5"
    local wifi_iface="$6"

    if [[ -z "${ssid}" || "${ssid}" == CHANGE_ME_* ]]; then
        log "Template '${conn_name}' (priority=${priority}) belum diisi SSID nyata; dilewati."
        return 0
    fi

    log "Mengatur profil Wi-Fi '${conn_name}' (SSID='${ssid}') -> priority=${priority}, metric=${metric}"
    run_nmcli radio wifi on || true

    if connection_exists "${conn_name}"; then
        run_nmcli connection modify "${conn_name}" \
            802-11-wireless.ssid "${ssid}" \
            connection.autoconnect yes \
            connection.autoconnect-priority "${priority}" \
            ipv4.route-metric "${metric}" \
            ipv6.route-metric "${metric}"
        if [[ -n "${psk}" ]]; then
            run_nmcli connection modify "${conn_name}" \
                wifi-sec.key-mgmt wpa-psk \
                wifi-sec.psk "${psk}"
        fi
    else
        if [[ -n "${psk}" ]]; then
            run_nmcli connection add \
                type wifi \
                ifname "${wifi_iface}" \
                con-name "${conn_name}" \
                ssid "${ssid}" \
                connection.autoconnect yes \
                connection.autoconnect-priority "${priority}" \
                ipv4.method auto \
                ipv4.route-metric "${metric}" \
                ipv6.route-metric "${metric}" \
                wifi-sec.key-mgmt wpa-psk \
                wifi-sec.psk "${psk}"
        else
            warn "Profil '${conn_name}' (SSID='${ssid}') tidak memiliki PSK; dilewati agar tidak membuat profil terbuka tanpa sengaja."
        fi
    fi
}

show_status() {
    log "Daftar koneksi terkelola beserta prioritas failover:"
    query_nmcli -f NAME,TYPE,AUTOCONNECT,AUTOCONNECT-PRIORITY,DEVICE connection show
}

case "${ACTION}" in
    status)
        show_status
        ;;
    set-wifi)
        WIFI_IFACE="${AG_WIFI_IFACE:-$(detect_first_iface_by_type wifi)}"
        if [[ -z "${WIFI_IFACE}" ]]; then
            WIFI_IFACE="wlan0"
        fi
        case "${SET_SLOT}" in
            1) upsert_wifi_profile "${WIFI_1_CONN_NAME}" "${SET_SSID}" "${SET_PSK}" "${WIFI_1_PRIORITY}" "${WIFI_1_METRIC}" "${WIFI_IFACE}" ;;
            2) upsert_wifi_profile "${WIFI_2_CONN_NAME}" "${SET_SSID}" "${SET_PSK}" "${WIFI_2_PRIORITY}" "${WIFI_2_METRIC}" "${WIFI_IFACE}" ;;
            3) upsert_wifi_profile "${WIFI_3_CONN_NAME}" "${SET_SSID}" "${SET_PSK}" "${WIFI_3_PRIORITY}" "${WIFI_3_METRIC}" "${WIFI_IFACE}" ;;
            *)
                err "Slot Wi-Fi tidak valid: '${SET_SLOT}' (pilih 1, 2, atau 3)."
                exit 1
                ;;
        esac
        ;;
    apply)
        configure_lan_priority
        WIFI_IFACE="${AG_WIFI_IFACE:-$(detect_first_iface_by_type wifi)}"
        if [[ -z "${WIFI_IFACE}" ]]; then
            warn "Interface Wi-Fi tidak terdeteksi; melewati konfigurasi daftar SSID Wi-Fi."
        else
            # Jika sudah ada koneksi Wi-Fi aktif saat instalasi awal dan WIFI_1_SSID masih placeholder,
            # pastikan koneksi Wi-Fi aktif tersebut minimal mendapat prioritas 50 agar tidak kalah atau terputus.
            ACTIVE_WIFI_CONN="$(query_nmcli -t -f NAME,TYPE connection show --active 2>/dev/null \
                | awk -F: '$2 == "802-11-wireless" {print $1; exit}')"
            if [[ -n "${ACTIVE_WIFI_CONN}" && "${WIFI_1_SSID}" == CHANGE_ME_* ]]; then
                log "Menyelaraskan koneksi Wi-Fi aktif saat ini '${ACTIVE_WIFI_CONN}' ke prioritas utama Wi-Fi (${WIFI_1_PRIORITY})..."
                run_nmcli connection modify "${ACTIVE_WIFI_CONN}" \
                    connection.autoconnect yes \
                    connection.autoconnect-priority "${WIFI_1_PRIORITY}" \
                    ipv4.route-metric "${WIFI_1_METRIC}" \
                    ipv6.route-metric "${WIFI_1_METRIC}"
            fi

            upsert_wifi_profile "${WIFI_1_CONN_NAME}" "${WIFI_1_SSID}" "${WIFI_1_PSK}" "${WIFI_1_PRIORITY}" "${WIFI_1_METRIC}" "${WIFI_IFACE}"
            upsert_wifi_profile "${WIFI_2_CONN_NAME}" "${WIFI_2_SSID}" "${WIFI_2_PSK}" "${WIFI_2_PRIORITY}" "${WIFI_2_METRIC}" "${WIFI_IFACE}"
            upsert_wifi_profile "${WIFI_3_CONN_NAME}" "${WIFI_3_SSID}" "${WIFI_3_PSK}" "${WIFI_3_PRIORITY}" "${WIFI_3_METRIC}" "${WIFI_IFACE}"
        fi
        ;;
esac
