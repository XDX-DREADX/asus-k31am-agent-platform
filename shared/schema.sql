-- =============================================================================
-- SQLite Database Schema — asus-k31am-agent-platform
-- Lokasi produksi (HUB_AGENT): /srv/ag/ssd-state/hub.db
-- Sinkron dengan Single Source of Truth: shared/contract.yaml (v1.0.0)
-- =============================================================================

PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

-- -----------------------------------------------------------------------------
-- 1. Tabel: devices
-- Menyimpan daftar seluruh perangkat dalam klaster (HUB_AGENT, LAPTOP_AGENT,
-- maupun MAIN_DEVICE pengendali).
-- Catatan: battery_pct boleh NULL pada laptop bekas yang baterainya dilepas
-- (AC-only), namun pada desktop non-laptop (is_laptop = 0) wajib NULL.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS devices (
    device_id          TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    role               TEXT NOT NULL CHECK (
                           role IN ('HUB_AGENT', 'LAPTOP_AGENT', 'MAIN_DEVICE')
                       ),
    os_type            TEXT NOT NULL DEFAULT 'linux' CHECK (
                           os_type IN ('linux', 'windows')
                       ),
    tailscale_ip       TEXT,
    remote_desktop_url TEXT,
    remote_protocol    TEXT NOT NULL DEFAULT 'novnc' CHECK (
                           remote_protocol IN ('novnc', 'rdp', 'rustdesk')
                       ),
    remote_port        INTEGER NOT NULL DEFAULT 6080 CHECK (
                           remote_port BETWEEN 1 AND 65535
                       ),
    is_laptop          INTEGER NOT NULL DEFAULT 0 CHECK (is_laptop IN (0, 1)),
    battery_pct        INTEGER CHECK (
                           battery_pct IS NULL
                           OR (is_laptop = 1 AND battery_pct BETWEEN 0 AND 100)
                       ),
    status             TEXT NOT NULL DEFAULT 'OFFLINE' CHECK (
                           status IN ('ONLINE', 'BUSY', 'OFFLINE', 'MAINTENANCE', 'SHUTTING_DOWN')
                       ),
    last_heartbeat     TEXT, -- ISO-8601 UTC timestamp (interval kontrak: 30 detik)
    auth_token_hash    TEXT NOT NULL UNIQUE, -- SHA-256 hex digest dari Bearer Token perangkat
    capabilities_json  TEXT NOT NULL DEFAULT '{}',
    created_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_devices_role_status
    ON devices (role, status);

CREATE INDEX IF NOT EXISTS idx_devices_last_heartbeat
    ON devices (last_heartbeat);

-- -----------------------------------------------------------------------------
-- 2. Tabel: pairing_tokens
-- Mengelola token pairing sekali pakai dengan TTL terkunci 15 menit (900 detik)
-- untuk mendaftarkan LAPTOP_AGENT atau MAIN_DEVICE baru ke Hub.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pairing_tokens (
    token_id              TEXT PRIMARY KEY,
    token_hash            TEXT NOT NULL UNIQUE, -- SHA-256 hex digest dari pairing_token
    intended_role         TEXT NOT NULL CHECK (
                              intended_role IN ('HUB_AGENT', 'LAPTOP_AGENT', 'MAIN_DEVICE')
                          ),
    device_label          TEXT,
    ttl_seconds           INTEGER NOT NULL DEFAULT 900 CHECK (ttl_seconds = 900),
    created_by_device_id  TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
    claimed_by_device_id  TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
    expires_at            TEXT NOT NULL, -- ISO-8601 UTC (created_at + 15 menit)
    used_at               TEXT,          -- Diisi saat token berhasil diklaim (single-use)
    created_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_pairing_tokens_validity
    ON pairing_tokens (expires_at, used_at);

-- -----------------------------------------------------------------------------
-- 3. Tabel: jobs
-- Mengelola siklus hidup job sesuai State Machine 11-state di contract.yaml
-- dan mengarahkan eksekusi ke node tujuan melalui target_device_id.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS jobs (
    job_id                  TEXT PRIMARY KEY,
    project_name            TEXT NOT NULL,
    job_type                TEXT NOT NULL DEFAULT 'new_project' CHECK (
                                job_type IN ('new_project', 'handoff')
                            ),
    source_conversation_id  TEXT,
    submitted_by_device_id  TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
    target_device_id        TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
    stack                   TEXT NOT NULL CHECK (
                                stack IN ('auto', 'nodejs', 'python', 'flutter')
                            ),
    package_manager         TEXT NOT NULL CHECK (
                                package_manager IN ('auto', 'npm', 'pnpm', 'pip', 'uv', 'dart', 'flutter')
                            ),
    state                   TEXT NOT NULL DEFAULT 'QUEUED' CHECK (
                                state IN (
                                    'QUEUED',
                                    'UNPACKING',
                                    'UX_DESIGNING',
                                    'WAITING_PLAN_APPROVAL',
                                    'CODING',
                                    'TESTING',
                                    'PACKING',
                                    'READY_FOR_PULL',
                                    'DONE',
                                    'CANCELLED',
                                    'FAILED_INTEGRITY_HALT',
                                    'SESSION_EXPIRED'
                                )
                            ),
    requires_ux_design      INTEGER NOT NULL DEFAULT 0 CHECK (requires_ux_design IN (0, 1)),
    manifest_json           TEXT NOT NULL, -- Isi ag-manifest.json yang telah tervalidasi
    inbox_archive_path      TEXT,          -- Path di /srv/ag/workspaces/inbox/...
    inbox_sha256            TEXT,
    active_workspace_path   TEXT,          -- Path di /srv/ag/workspaces/active/<job_id>
    outbox_archive_path     TEXT,          -- Path di /srv/ag/workspaces/outbox/...
    outbox_sha256           TEXT,
    plan_summary            TEXT,          -- Ringkasan rencana saat WAITING_PLAN_APPROVAL
    plan_approved_by        TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
    plan_approved_at        TEXT,
    error_code              TEXT,
    error_message           TEXT,
    retry_count             INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    started_at              TEXT,
    completed_at            TEXT,
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (
        (stack = 'auto'    AND package_manager = 'auto')
        OR (stack = 'nodejs'  AND package_manager IN ('npm', 'pnpm'))
        OR (stack = 'python'  AND package_manager IN ('pip', 'uv'))
        OR (stack = 'flutter' AND package_manager IN ('dart', 'flutter'))
    )
);

CREATE INDEX IF NOT EXISTS idx_jobs_state_target
    ON jobs (state, target_device_id);

CREATE INDEX IF NOT EXISTS idx_jobs_target_device
    ON jobs (target_device_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_jobs_created_at
    ON jobs (created_at DESC);

-- -----------------------------------------------------------------------------
-- 4. Tabel: job_logs
-- Menyimpan jejak audit transisi state machine dan output eksekusi job untuk
-- kebutuhan observabilitas maupun streaming SSE (/api/jobs/events).
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS job_logs (
    log_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id         TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    device_id      TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
    state_at_log   TEXT NOT NULL,
    level          TEXT NOT NULL DEFAULT 'INFO' CHECK (
                       level IN ('DEBUG', 'INFO', 'WARN', 'ERROR', 'AUDIT')
                   ),
    event_type     TEXT NOT NULL DEFAULT 'STDOUT' CHECK (
                       event_type IN (
                           'STATE_CHANGE',
                           'STDOUT',
                           'STDERR',
                           'INTEGRITY_CHECK',
                           'PLAN_EVENT',
                           'SYSTEM_EVENT'
                       )
                   ),
    message        TEXT NOT NULL,
    metadata_json  TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_job_logs_job_cursor
    ON job_logs (job_id, log_id ASC);

-- -----------------------------------------------------------------------------
-- 5. Tabel: system_flags
-- Menyimpan status kontrol sistem tingkat klaster/node seperti power_hold,
-- mode pemeliharaan, dan kebijakan antrean job.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS system_flags (
    flag_key              TEXT PRIMARY KEY,
    flag_value            TEXT NOT NULL,
    value_type            TEXT NOT NULL DEFAULT 'string' CHECK (
                              value_type IN ('boolean', 'integer', 'string', 'json')
                          ),
    description           TEXT,
    expires_at            TEXT, -- Opsional: waktu kedaluwarsa otomatis (mis. TTL power_hold)
    updated_by_device_id  TEXT REFERENCES devices(device_id) ON DELETE SET NULL,
    updated_at            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Seed nilai bawaan sistem (idempoten)
INSERT OR IGNORE INTO system_flags (flag_key, flag_value, value_type, description)
VALUES
    ('power_hold', 'false', 'boolean', 'Menahan auto-sleep dan menolak permintaan shutdown non-paksa selama aktif.'),
    ('maintenance_mode', 'false', 'boolean', 'Menangguhkan pengambilan job baru oleh seluruh node Agent.'),
    ('dispatch_enabled', 'true', 'boolean', 'Mengizinkan penjadwalan job QUEUED ke HUB_AGENT dan LAPTOP_AGENT.');

-- -----------------------------------------------------------------------------
-- 6. Tabel: ux_sessions
-- Melacak kesehatan dan masa berlaku profil Chromium UX berbasis SSD
-- (/srv/ag/ssd-state/chromium-ux-profile) untuk alur desain Stitch / UX Agent,
-- serta menjadi dasar pemicu state SESSION_EXPIRED.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ux_sessions (
    session_id        TEXT PRIMARY KEY,
    device_id         TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    job_id            TEXT REFERENCES jobs(job_id) ON DELETE SET NULL,
    profile_path      TEXT NOT NULL DEFAULT '/srv/ag/ssd-state/chromium-ux-profile',
    provider          TEXT NOT NULL DEFAULT 'stitch' CHECK (
                          provider IN ('stitch', 'antigravity_ux', 'chromium_ux')
                      ),
    status            TEXT NOT NULL DEFAULT 'IDLE' CHECK (
                          status IN ('IDLE', 'ACTIVE', 'EXPIRED', 'LOCKED', 'ERROR')
                      ),
    last_verified_at  TEXT,
    expires_at        TEXT,
    details_json      TEXT NOT NULL DEFAULT '{}',
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_ux_sessions_device_status
    ON ux_sessions (device_id, status);

CREATE INDEX IF NOT EXISTS idx_ux_sessions_job
    ON ux_sessions (job_id);

-- -----------------------------------------------------------------------------
-- Triggers pembaruan kolom updated_at secara otomatis
-- -----------------------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS trg_devices_updated_at
AFTER UPDATE ON devices
FOR EACH ROW
WHEN NEW.updated_at = OLD.updated_at
BEGIN
    UPDATE devices
    SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE device_id = NEW.device_id;
END;

CREATE TRIGGER IF NOT EXISTS trg_jobs_updated_at
AFTER UPDATE ON jobs
FOR EACH ROW
WHEN NEW.updated_at = OLD.updated_at
BEGIN
    UPDATE jobs
    SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE job_id = NEW.job_id;
END;

CREATE TRIGGER IF NOT EXISTS trg_system_flags_updated_at
AFTER UPDATE ON system_flags
FOR EACH ROW
WHEN NEW.updated_at = OLD.updated_at
BEGIN
    UPDATE system_flags
    SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE flag_key = NEW.flag_key;
END;

CREATE TRIGGER IF NOT EXISTS trg_ux_sessions_updated_at
AFTER UPDATE ON ux_sessions
FOR EACH ROW
WHEN NEW.updated_at = OLD.updated_at
BEGIN
    UPDATE ux_sessions
    SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE session_id = NEW.session_id;
END;
