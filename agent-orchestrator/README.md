# ag-agent-orchestrator

Daemon eksekutor node (`ag-node-daemon`) berbasis Python 3.11+ untuk sesi X11 (`DISPLAY=:0`) pada **ASUS K31AM-J (`HUB_AGENT`)** maupun **laptop bekas (`LAPTOP_AGENT`)** di Debian 12 XFCE.

## Modul Utama

1. **`node_agent.py` (`ag-node-daemon`)**: Registrasi node memakai `--pair-token`, pengiriman *heartbeat* setiap 30 detik (`IDLE`/`BUSY`, CPU, RAM/ZRAM, suhu, baterai laptop, status sesi UX), serta HTTP server lokal terautentikasi Bearer Token untuk menerima job, persetujuan plan, scan/ganti Wi-Fi (`nmcli` tanpa `shell=True`), dan pemicu shutdown aman.
2. **`ux_healthcheck.py` + `systemd/ag-ux-healthcheck.timer`**: Pengecekan harian *read-only* pasca-startup pagi terhadap sesi **Google Stitch** & **UX Pilot** menggunakan profil Chromium persisten di `/srv/ag/ssd-state/chromium-ux-profile` (`SESSION_EXPIRED` + alert `ntfy.sh` bila kedaluwarsa).
3. **`ux_runner.py`**: Otomasi desain UX opsional (otomatis *bypass* bila dimatikan atau `design/.ux-complete` sudah ada), mendukung jalur **Google Stitch** (`design/stitch/`) dan **UX Pilot akun gratis** (`deviceScaleFactor: 2` screenshot ke `design/mockups/*.png` + konversi Vision-to-HTML ke `design/html/`), dengan jaminan penutupan seluruh proses Playwright secara bersih sebelum Antigravity GUI berjalan.
4. **`ag_worker.py`**: Siklus eksekusi `ag-unpack` -> UX -> gerbang persetujuan `implementation_plan.md` -> Antigravity GUI + rotasi akun otomatis `ag-multi-account-switchboard` saat kuota habis / HTTP `429` (URI/konfigurasi native utama, fallback `wmctrl` + `xdotool` tervalidasi) -> tes/lint (Flutter dibatasi ke `flutter analyze` & `flutter test` tanpa emulator) -> `ag-pack` ke `/srv/ag/workspaces/outbox/` + alert `READY_FOR_PULL`.
