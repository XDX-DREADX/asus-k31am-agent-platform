# asus-k31am-agent-platform

Monorepo untuk sistem **Multi-Device Home Server & Agentic Antigravity Platform** yang mengubah PC rumah hemat daya (**ASUS K31AM-J**) dan laptop-laptop bekas di rumah menjadi klaster eksekusi *coding & UX agent* privat berbasis Debian 12 XFCE, lengkap dengan **Personal Vault** terisolasi di Hub utama serta antarmuka kendali lintas perangkat (Windows 11, Web, dan Android).

---

## 1. Topologi Perangkat & Role

| Role | Perangkat Target | Spesifikasi / Platform | Tanggung Jawab Utama |
| :--- | :--- | :--- | :--- |
| **`HUB_AGENT`** | **ASUS K31AM-J** (Server Utama) | Debian 12 XFCE, Intel Celeron J1800, 8 GB RAM, SSD 500 GB (+ ekspansi HDD menyusul) | Menjalankan Control Plane FastAPI (`:8765`), SQLite WAL, **Personal Vault** (`/srv/ag/personal`), dan eksekutor Agent lokal. |
| **`LAPTOP_AGENT`** | Laptop-laptop bekas di rumah | Debian 12 XFCE (terhubung via Tailscale / LAN) | Worker node murni (`Agent Device`) dengan pemantauan baterai **tanpa** Personal Vault (`/srv/ag/personal` dilarang). |
| **`MAIN_DEVICE`** | Windows 11, Browser Web, & HP Android | Tauri Desktop + CLI (Win11), Web UI (FastAPI Hub), Tauri Android APK | Mengirim/menarik job, menyetujui *plan*, memantau metrik SSE, mengatur Wi-Fi & daya (**bukan** eksekutor Agent). |

---

## 2. Struktur Monorepo

```text
asus-k31am-agent-platform/
├── shared/                   # Single Source of Truth (SSOT) seluruh komponen
│   ├── contract.yaml         # Kontrak path, ag-manifest.json, state machine, API, & ntfy.sh
│   └── schema.sql            # Skema SQLite (mode WAL) untuk Hub Control Plane
├── server-provisioning/      # Skrip provisioning Debian 12 XFCE (Hub & Laptop Agent)
├── scaffolder-cli/           # CLI di Main Device untuk pack/unpack & normalisasi manifest
├── agent-orchestrator/       # Daemon worker Agent (HUB_AGENT & LAPTOP_AGENT)
├── head-control/             # Control Plane & Multi-Platform UI (Web, Win11 Tauri .exe, Android .apk)
│   ├── backend/              # FastAPI REST + SSE/WebSocket server (port 8765)
│   ├── frontend/             # React + Vite + Tailwind + Tauri v2 (1 codebase UI)
│   └── design/
│       └── stitch/           # Referensi & artefak desain UI/UX (Google Stitch)
├── win11-client/             # Otomasi PowerShell & panduan laptop utama Win11 (send/pull/mount)
├── .env.example              # Template variabel lingkungan (tanpa secret)
├── .gitignore                # Aturan pengabaian secret, kunci privat, & DB lokal
└── README.md                 # Dokumentasi arsitektur monorepo
```

---

## 3. Single Source of Truth (`shared/`)

Seluruh implementasi kode pada tahap berikutnya **wajib** mematuhi kontrak yang dikunci di dalam `shared/`:

### A. Abstraksi Path Node (`shared/contract.yaml`)
- `/srv/ag/workspaces/inbox` — Paket arsip proyek masuk sebelum verifikasi SHA-256 & ekstraksi.
- `/srv/ag/workspaces/active` — Direktori kerja aktif job (`/srv/ag/workspaces/active/<job_id>`).
- `/srv/ag/workspaces/outbox` — Paket hasil eksekusi yang siap di-*pull* oleh `MAIN_DEVICE`.
- `/srv/ag/workspaces/pkg-cache` — Cache dependensi lokal lintas job (`npm`/`pnpm`, `pip`/`uv`, `dart`/`flutter`).
- `/srv/ag/personal` — **Khusus `HUB_AGENT` (ASUS K31AM-J)**. Dilarang ada pada `LAPTOP_AGENT`.
- `/srv/ag/ssd-state/chromium-ux-profile` — Profil persisten Chromium berbasis SSD untuk sesi desain UX / Stitch.

### B. Normalisasi `ag-manifest.json`
Mendukung tiga ekosistem utama beserta *package manager*-nya:
- **`nodejs`**: `npm`, `pnpm`
- **`python`**: `pip`, `uv`
- **`flutter`**: `dart`, `flutter`

Seluruh path spesifik mesin asal dinormalisasi menggunakan token `{{WORKSPACE_ROOT}}` dan `{{GEMINI_HOME}}` saat paket dikemas/dibongkar. Pelanggaran integritas checksum atau kebocoran path mentah akan langsung menghentikan job ke status `FAILED_INTEGRITY_HALT`.

### C. State Machine Job
```text
QUEUED ──► UNPACKING ──► UX_DESIGNING ──► WAITING_PLAN_APPROVAL
              │                                    │
              └────────────────────────────────────▼
           DONE ◄── READY_FOR_PULL ◄── PACKING ◄── TESTING ◄── CODING
```
- Status pemulihan sesi UX/Auth: `SESSION_EXPIRED` (dapat dilanjutkan kembali setelah re-autentikasi sesi).
- Status penghentian darurat integritas: `FAILED_INTEGRITY_HALT` (terminal).

### D. Keamanan Komunikasi, API, & Notifikasi
- **REST API & SSE (`:8765`)**: Seluruh endpoint (`/api/devices`, `/api/jobs`, `/api/system/metrics`, `/api/network/wifi`, `/api/power/hold`, `/api/power/shutdown`) dilindungi autentikasi `Bearer Token`.
- **Pairing & Heartbeat**: Pendaftaran perangkat baru melalui `/api/devices/pair` menggunakan `pairing_token` sekali pakai ber-TTL **15 menit** (`900` detik), diikuti pengiriman *heartbeat* setiap **30 detik**.
- **Privasi `ntfy.sh`**: Wajib menggunakan topik acak kriptografis **minimal 24 karakter** dan **dilarang keras** memuat secret, token, path pribadi, maupun cuplikan kode sumber.

---

## 4. Status Tahap Pembangunan

- [x] **Tahap 1 — Fondasi Monorepo & Kontrak SSOT**: Struktur direktori, `shared/contract.yaml`, `shared/schema.sql` (SQLite WAL), `.env.example`, `.gitignore`, dan `README.md`.
- [x] **Tahap 2 — Provisioning & Control Plane Backend**: Skrip `server-provisioning/` (`hub-k31am` & `laptop-agent`) dan layanan FastAPI `head-control/backend/`.
- [x] **Tahap 3 — Scaffolder CLI & Agent Orchestrator**: Alur `ag-pack`/`ag-unpack` lintas OS (`scaffolder-cli/`) dan daemon eksekutor (`agent-orchestrator/`).
- [x] **Tahap 4 — Multi-Platform Head Control & Windows 11 Client**: Antarmuka 1-codebase `head-control/frontend/` (Website, Windows `.exe`, Android `.apk`) serta skrip PowerShell & panduan `win11-client/`.
