# Modul `win11-client/` — Klien & Skrip Otomasi Laptop Utama Windows 11 (`MAIN_DEVICE`)

Modul ini menyediakan skrip PowerShell 5.1+ dan panduan konfigurasi untuk **laptop utama Windows 11** (`MAIN_DEVICE`) agar terhubung secara mulus ke **ASUS K31AM-J** (`HUB_AGENT`) dan klaster laptop bekas di rumah (`LAPTOP_AGENT`), baik saat berada di jaringan **LAN rumah** maupun saat bekerja dari **luar rumah via Tailscale**.

---

## Daftar Skrip di `win11-client/`

| Skrip | Fungsi Utama |
| :--- | :--- |
| [`send_to_k31.ps1`](./send_to_k31.ps1) | Membaca node Agent online dari Hub API, memilih `ASUS K31AM-J` atau `LAPTOP_AGENT` tertentu (`-TargetDevice`), menjalankan `ag-pack` (termasuk SQLite WAL checkpoint & normalisasi `{{WORKSPACE_ROOT}}` / `{{GEMINI_HOME}}`), lalu mengirim `.agpack.zip` + `.sha256` secara otomatis via **SMB LAN** (di rumah) atau **REST API Multipart via Tailscale** (di luar rumah). |
| [`pull_from_k31.ps1`](./pull_from_k31.ps1) | Mengecek daftar paket `READY_FOR_PULL` di Hub API, mengunduh arsip outbox, memverifikasi SHA-256 (hapus file korup & **auto-retry maksimal 3x** dengan jeda `5s`, `15s`, `45s`), menjalankan `ag-unpack` (anti-Zip-Slip, remap path Windows 11, inject `brain/` & `conversations/`, backup + reset `state.vscdb`, auto-hydration), lalu mengirim `ack-pull` (`DONE`). |
| [`mount_drives.ps1`](./mount_drives.ps1) | Memetakan drive Samba SMB3 LAN `\\asus-ag.local\personal` ke huruf drive Windows 11 (default `Z:`) dengan pengecekan cepat TCP `:445`, serta menampilkan panduan ringkas (`-ShowGuide`). |

---

## 1. Setup Prasyarat CLI Scaffolder di Windows 11

Instal `scaffolder-cli` dari root monorepo agar perintah `ag-pack` dan `ag-unpack` tersedia di PowerShell:

```powershell
# Dari root monorepo asus-k31am-agent-platform
python -m venv .\scaffolder-cli\.venv
.\scaffolder-cli\.venv\Scripts\pip.exe install -e .\scaffolder-cli
```

> **Catatan:** `send_to_k31.ps1` dan `pull_from_k31.ps1` otomatis mendeteksi `ag-pack` / `ag-unpack` baik dari `$env:PATH` global maupun langsung dari `.\scaffolder-cli\.venv\Scripts\`.

---

## 2. Setup Tailscale (Koneksi Aman LAN & Luar Rumah)

1. Unduh dan instal **Tailscale untuk Windows 11** dari https://tailscale.com/download/windows.
2. Masuk menggunakan akun Tailnet yang sama dengan **ASUS K31AM-J** dan node **Laptop Agent**.
3. Periksa alamat IP Tailscale (`100.x.y.z`) milik ASUS K31AM-J:
   ```powershell
   tailscale status
   ```
4. Verifikasi konektivitas ke Control Plane Hub (`:8765`):
   ```powershell
   Invoke-RestMethod -Uri "http://<TAILSCALE_IP_K31AM>:8765/api/health"
   ```
5. **Akses Personal Vault dari luar rumah:** Karena port Samba (`445`) sengaja ditutup terhadap publik/luar LAN oleh UFW, akses file `/srv/ag/personal` saat di luar rumah dilakukan melalui **FileBrowser** yang hanya terikat pada interface `tailscale0`:
   - Buka browser ke `http://<TAILSCALE_IP_K31AM>:8484`
   - Login memakai kredensial awal yang tersimpan di `/etc/ag/filebrowser-initial-credentials.txt` pada ASUS K31AM-J, lalu segera ganti password Anda.

---

## 3. Setup RustDesk (Akses Visual X11 `DISPLAY=:0` & Login Sesi UX)

ASUS K31AM-J dan setiap `LAPTOP_AGENT` berjalan pada Debian 12 XFCE4 X11 (`DISPLAY=:0`) dengan LightDM auto-login agar browser Playwright Chromium dan Antigravity GUI selalu siap setelah tombol power ditekan.

1. Unduh dan instal **RustDesk Client** di Windows 11 dari https://rustdesk.com.
2. Pada ASUS K31AM-J / Laptop Agent, aktifkan **Security -> Direct IP Access** di RustDesk (firewall UFW telah membatasi akses hanya dari subnet LAN rumah dan `tailscale0`, tanpa terekspos ke internet publik).
3. Dari aplikasi RustDesk di Windows 11, ketik langsung `<TAILSCALE_IP_K31AM>` (atau IP LAN saat di rumah) pada kolom **Remote ID** untuk terhubung dengan latensi rendah tanpa server relay pihak ketiga.
4. **Kapan RustDesk dibutuhkan?**
   - Login pertama kali akun **Google Stitch** dan **UX Pilot** pada profil Chromium persisten (`/srv/ag/ssd-state/chromium-ux-profile`), atau login ulang saat menerima alert `ntfy.sh` berstatus `SESSION_EXPIRED`.
   - Supervisi visual langsung jendela Antigravity GUI pada `DISPLAY=:0` bila diperlukan.

---

## 4. Instalasi Aplikasi Windows Head Control (`.exe` / `.msi`)

Aplikasi **Head Control** dibangun dari satu codebase React + Vite + Tailwind CSS + Tauri v2 di [`head-control/frontend/`](../head-control/frontend/) untuk Website, Windows 11 Desktop, dan Android APK.

### A. Build & Instalasi di Windows 11
Pastikan Windows 11 memiliki **Node.js 20+**, **Rust (`rustup`)**, dan **Visual Studio C++ Build Tools**, lalu jalankan:

```powershell
.\head-control\scripts\build-windows.ps1
```

Installer native akan dihasilkan pada:
- `head-control\frontend\src-tauri\target\release\bundle\nsis\*.exe`
- `head-control\frontend\src-tauri\target\release\bundle\msi\*.msi`

*(Opsional)* Anda juga dapat langsung membuka versi **Website** yang dilayani oleh FastAPI Hub di `http://<TAILSCALE_IP_K31AM>:8765/`, atau mem-build APK Android (`MAIN_DEVICE` di HP) melalui `.\head-control\scripts\build-android.ps1`.

### B. Onboarding Pertama Kali (`Main Device` Pairing)
1. Buka aplikasi **Head Control** di Windows 11.
2. Pada layar **Onboarding / Mode Setup**:
   - Pilih peran **`Main Device`** (pengendali penuh, bukan eksekutor Agent).
   - Isi **Hub Base URL**: `http://<TAILSCALE_IP_K31AM>:8765`.
   - Masukkan **Pairing Token** (berlaku 15 menit) untuk menukarkannya menjadi **Bearer Token** perangkat `MAIN_DEVICE` secara otomatis, atau tempelkan Bearer Token yang sudah ada.
3. Untuk menambahkan laptop bekas baru sebagai worker (`LAPTOP_AGENT`), klik tombol **Add Device** di halaman **Fleet Nodes** untuk men-generate Pairing Token 15 menit + QR Code + perintah satu baris `setup_server.sh --profile laptop-agent --pair-token ...`.

---

## 5. Konfigurasi Kredensial CLI (`~/.gemini/ag-win11-client.json`)

Agar Anda tidak perlu mengetik `-HubUrl` dan `-BearerToken` berulang kali saat memakai `send_to_k31.ps1` dan `pull_from_k31.ps1`, simpan konfigurasi klien di `%USERPROFILE%\.gemini\ag-win11-client.json`:

```powershell
New-Item -ItemType Directory -Path "$HOME\.gemini" -Force | Out-Null
@'
{
  "hub_url": "http://100.64.0.1:8765",
  "bearer_token": "ag_dev_GANTI_DENGAN_TOKEN_MAIN_DEVICE_ANDA",
  "smb_inbox_unc": "\\\\asus-ag.local\\ag-inbox"
}
'@ | Set-Content -Path "$HOME\.gemini\ag-win11-client.json" -Encoding UTF8
```

*(Alternatif: Anda juga dapat memakai environment variable `$env:AG_HUB_BASE_URL` dan `$env:AG_DEVICE_BEARER_TOKEN`).*

---

## 6. Penggunaan Skrip Sehari-hari

### A. Mapping Drive Personal Vault (`mount_drives.ps1`)
Pastikan akun Samba `ag-vault` telah diberi password di ASUS K31AM-J (`sudo smbpasswd -a ag-vault`).

```powershell
# Tampilkan panduan singkat setup di terminal
.\win11-client\mount_drives.ps1 -ShowGuide

# Mapping \\asus-ag.local\personal ke drive Z: (dengan fallback IP LAN jika mDNS terhalang)
.\win11-client\mount_drives.ps1 -DriveLetter Z -FallbackLanIp 192.168.1.50 -OpenExplorer

# Melepas mapping drive Z:
.\win11-client\mount_drives.ps1 -DriveLetter Z -Unmount
```

> **Keamanan Isolasi:** Share `\\asus-ag.local\personal` hanya dapat diakses oleh user `ag-vault`. Daemon `ag-agent` milik Antigravity tidak memiliki izin tulis ke `/srv/ag/personal`.

### B. Mengirim Proyek ke ASUS K31AM-J atau Laptop Agent (`send_to_k31.ps1`)

```powershell
# Kirim proyek + konteks percakapan spesifik ke ASUS K31AM-J dengan fase UX Google Stitch
.\win11-client\send_to_k31.ps1 `
    -ProjectPath "C:\Projects\toko-umkm" `
    -ConversationId "44a4eda5-aed3-4b8e-8fe9-e15b3d8f6d8e" `
    -TargetDevice "ASUS K31AM-J" `
    -Prompt "Bangun halaman checkout responsif sesuai desain Stitch dan tambahkan unit test." `
    -UxDesign -UxProvider stitch

# Delegasikan job coding murni (Auto-Approve tanpa tunggu plan) ke laptop bekas tertentu
.\win11-client\send_to_k31.ps1 `
    -ProjectPath "C:\Projects\api-inventori" `
    -ConversationId "9c21b0f4-1122-4a33-b899-001122334455" `
    -TargetDevice "thinkpad-x230" `
    -Prompt "Optimasi query laporan bulanan dan jalankan pytest." `
    -AutoApprove
```

- Saat berada di **LAN rumah** dan targetnya adalah `HUB_AGENT`, skrip otomatis mendeteksi `\\asus-ag.local\ag-inbox` (SMB3) untuk menyalin `.agpack.zip` + `.sha256` berkecepatan penuh di jaringan lokal, lalu mendaftarkan job ke Hub API.
- Saat berada di **luar rumah** (atau saat menargetkan `LAPTOP_AGENT`), skrip otomatis beralih mengirim multipart `.agpack.zip` melalui REST API (`POST /api/jobs`) di atas jaringan **Tailscale**.

### C. Menarik Hasil Eksekusi Kembali ke Windows 11 (`pull_from_k31.ps1`)

```powershell
# Cek daftar paket yang sudah berstatus READY_FOR_PULL di Hub
.\win11-client\pull_from_k31.ps1 -ListOnly

# Unduh, verifikasi SHA-256 (auto-retry maks 3x), unpack + inject brain/conversations, & ack DONE
.\win11-client\pull_from_k31.ps1 -ProjectPath "C:\Projects\toko-umkm"

# Pull job spesifik berdasarkan job_id dalam mode non-interaktif
.\win11-client\pull_from_k31.ps1 -ProjectPath "C:\Projects\api-inventori" -JobId "agt_7f3a91c2" -NonInteractive
```

Setelah `pull_from_k31.ps1` selesai:
1. Seluruh token `{{WORKSPACE_ROOT}}` dan `{{GEMINI_HOME}}` telah dipetakan kembali ke path Windows 11 Anda.
2. Konteks `brain/<conversationId>/` dan `conversations/` telah diinjeksi kembali ke `%USERPROFILE%\.gemini\antigravity\`, lengkap dengan backup & reset key cache `state.vscdb` bila Antigravity Windows terdeteksi.
3. Dependensi proyek dihidrasi otomatis (`pnpm`/`npm`, `uv`/`pip`, atau `flutter pub get`), dan status job di Hub ditandai **`DONE`**.
