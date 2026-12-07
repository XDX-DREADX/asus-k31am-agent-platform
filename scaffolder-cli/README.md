# ag-scaffolder-cli

CLI Python 3.11+ lintas-OS (Windows 11 `MAIN_DEVICE` & Debian 12 `HUB_AGENT` / `LAPTOP_AGENT`) untuk mengemas dan membongkar workspace proyek beserta konteks penuh Antigravity sesuai `shared/contract.yaml`.

## Perintah Utama

- **`ag-pack`**: Mengemas kode proyek (dengan `.scaffoldignore`), melakukan SQLite WAL checkpoint (`PRAGMA wal_checkpoint(TRUNCATE);`) pada database percakapan Antigravity, menarik `brain/`, `conversations/`, dan `mcp_config.json`, menormalisasi path absolut ke `{{WORKSPACE_ROOT}}` & `{{GEMINI_HOME}}`, menghasilkan `.agpack.zip` + `.sha256`, menguji integritas arsip (`zip -T`), serta mengirimkannya ke Hub/node tujuan.
- **`ag-unpack`**: Memverifikasi `sha256sum` & `zip -T` (dengan penghapusan file korup + auto-retry 3x berjeda `5s`, `15s`, `45s` -> `FAILED_INTEGRITY_HALT` + alert aman `ntfy.sh`), mencegah serangan **Zip Slip**, melakukan *path remapping*, menginjeksi ulang `brain/` & `conversations/` (dengan opsi reset key `state.vscdb` ber-backup otomatis di Windows 11), serta menjalankan *auto-hydration* dependensi dari cache lokal.
