"""
Unit test mekanisme verifikasi `sha256sum` & `zip -T` pada `ag-unpack`:
- Hapus file korup secara otomatis.
- Retry maksimal 3x dengan jeda berturut-turut tepat 5s, 15s, dan 45s.
- Jika gagal pada retry ke-3, set `FAILED_INTEGRITY_HALT` (SQLite & Hub API) dan
  kirim alert aman ke `ntfy.sh`.
"""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from ag_scaffolder.archive import compute_sha256, write_sha256_sidecar
from ag_scaffolder.contract import STATE_FAILED_INTEGRITY_HALT, IntegrityHaltError
from ag_scaffolder.unpacker import unpack_project


def _make_valid_agpack(zip_path: Path) -> str:
    manifest = {
        "manifest_version": "1.0",
        "project_name": "retry-demo",
        "stack": {"name": "python", "package_manager": "pip", "runtime_version": ">=3.11"},
        "paths": {"workspace_root": "{{WORKSPACE_ROOT}}", "gemini_home": "{{GEMINI_HOME}}"},
        "task": {"prompt": "test", "require_plan_approval": True, "commands": {}},
        "integrity": {"algorithm": "sha256", "archive_sha256": "0" * 64, "file_count": 2},
    }
    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ag-manifest.json", json.dumps(manifest))
        zf.writestr("requirements.txt", "")
    _, sha = write_sha256_sidecar(zip_path)
    return sha


def _init_hub_sqlite_db(db_path: Path, job_id: str) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    schema_sql = (repo_root / "shared" / "schema.sql").read_text(encoding="utf-8")
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(schema_sql)
        conn.execute(
            """
            INSERT INTO devices (device_id, name, role, is_laptop, status, auth_token_hash)
            VALUES ('laptop-01', 'ThinkPad X230', 'LAPTOP_AGENT', 1, 'BUSY', 'sha_hash_01')
            """
        )
        conn.execute(
            """
            INSERT INTO jobs (job_id, project_name, target_device_id, stack, package_manager, state, manifest_json)
            VALUES (?, 'retry-demo', 'laptop-01', 'python', 'pip', 'UNPACKING', '{}')
            """,
            (job_id,),
        )
        conn.commit()
    finally:
        conn.close()


def test_corrupt_hash_retries_3x_with_5_15_45_delays_then_halts_and_alerts(tmp_path: Path) -> None:
    good_zip = tmp_path / "good_ref.agpack.zip"
    expected_sha = _make_valid_agpack(good_zip)

    # Buat file lokal awal dalam kondisi korup
    working_zip = tmp_path / "inbox" / "job_corrupt_99.agpack.zip"
    working_zip.parent.mkdir(parents=True, exist_ok=True)
    working_zip.write_bytes(b"CORRUPT_INITIAL_PAYLOAD")

    db_path = tmp_path / "hub.db"
    _init_hub_sqlite_db(db_path, job_id="job_corrupt_99")

    sleep_calls: list[float] = []
    fetch_calls = 0
    deletion_observed_before_fetch: list[bool] = []
    http_calls: list[tuple[str, dict[str, object]]] = []

    def always_corrupt_fetcher(dst: Path) -> None:
        nonlocal fetch_calls
        fetch_calls += 1
        # Pastikan file korup sebelumnya BENAR-BENAR sudah dihapus sebelum re-fetch
        deletion_observed_before_fetch.append(not dst.exists())
        dst.write_bytes(f"STILL_CORRUPT_ATTEMPT_{fetch_calls}".encode("utf-8"))

    class DummyHTTPResp(io.BytesIO):
        status = 200

        def __enter__(self) -> "DummyHTTPResp":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def fake_http_opener(req: object, timeout: int = 10) -> DummyHTTPResp:
        url = getattr(req, "full_url")
        payload = json.loads((getattr(req, "data") or b"{}").decode("utf-8"))
        http_calls.append((url, payload))
        return DummyHTTPResp(b'{"status": "ok"}')

    topic = "ag_sec_topic_849201749201847291048291"

    with pytest.raises(IntegrityHaltError) as exc_info:
        unpack_project(
            archive_path=working_zip,
            target_dir=tmp_path / "active_ws",
            gemini_home=tmp_path / "gemini_home",
            expected_sha256=expected_sha,
            fetcher=always_corrupt_fetcher,
            job_id="job_corrupt_99",
            device_id="laptop-01",
            hub_url="http://100.64.0.1:8765",
            bearer_token="secret_device_bearer_token",
            sqlite_db_path=db_path,
            ntfy_topic=topic,
            skip_hydration=True,
            sleep_fn=sleep_calls.append,
            http_opener=fake_http_opener,
        )

    # 1. Status exception wajib FAILED_INTEGRITY_HALT
    assert exc_info.value.state == STATE_FAILED_INTEGRITY_HALT

    # 2. Retry dilakukan tepat 3x dengan jeda 5s, 15s, 45s
    assert sleep_calls == [5, 15, 45]
    assert fetch_calls == 3
    assert deletion_observed_before_fetch == [True, True, True]

    # 3. File korup terakhir juga wajib sudah terhapus dari disk
    assert not working_zip.exists()

    # 4. SQLite DB Hub wajib ter-update ke FAILED_INTEGRITY_HALT
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT state, error_code FROM jobs WHERE job_id = 'job_corrupt_99'").fetchone()
    finally:
        conn.close()
    assert row == (STATE_FAILED_INTEGRITY_HALT, "ARCHIVE_INTEGRITY_HALT")

    # 5. Hub API transition & ntfy.sh alert wajib terpanggil dengan aman (tanpa bocor token/path)
    assert len(http_calls) == 2
    api_url, api_payload = http_calls[0]
    assert api_url == "http://100.64.0.1:8765/api/jobs/job_corrupt_99/transition"
    assert api_payload["state"] == STATE_FAILED_INTEGRITY_HALT

    ntfy_url, ntfy_payload = http_calls[1]
    assert ntfy_url == "https://ntfy.sh/"
    assert ntfy_payload["topic"] == topic
    assert ntfy_payload["priority"] == 5
    assert "secret_device_bearer_token" not in str(ntfy_payload["message"])
    assert "/srv/" not in str(ntfy_payload["message"])


def test_corrupt_hash_recovers_on_second_retry(tmp_path: Path) -> None:
    good_zip = tmp_path / "good_source.agpack.zip"
    expected_sha = _make_valid_agpack(good_zip)
    good_bytes = good_zip.read_bytes()

    local_zip = tmp_path / "staging" / "recover.agpack.zip"
    local_zip.parent.mkdir(parents=True, exist_ok=True)
    local_zip.write_bytes(b"CORRUPT_0")

    sleep_calls: list[float] = []
    attempt_counter = 0

    def recovering_fetcher(dst: Path) -> None:
        nonlocal attempt_counter
        attempt_counter += 1
        assert not dst.exists()  # File korup sebelumnya wajib sudah dihapus
        if attempt_counter == 1:
            dst.write_bytes(b"CORRUPT_RETRY_1")
        else:
            dst.write_bytes(good_bytes)

    res = unpack_project(
        archive_path=local_zip,
        target_dir=tmp_path / "recovered_ws",
        gemini_home=tmp_path / "gemini_home",
        expected_sha256=expected_sha,
        fetcher=recovering_fetcher,
        skip_hydration=True,
        sleep_fn=sleep_calls.append,
    )

    assert sleep_calls == [5, 15]
    assert res.retry_attempts_used == 2
    assert res.verified_sha256 == expected_sha
    assert (tmp_path / "recovered_ws" / "ag-manifest.json").is_file()


def test_corrupt_zip_structure_with_matching_sha256_still_fails_zip_t_and_retries(tmp_path: Path) -> None:
    not_a_zip = tmp_path / "broken_zip.agpack.zip"
    not_a_zip.write_bytes(b"NOT_A_VALID_PKZIP_HEADER_AT_ALL")
    matching_bad_sha = compute_sha256(not_a_zip)

    sleep_calls: list[float] = []

    with pytest.raises(IntegrityHaltError):
        unpack_project(
            archive_path=not_a_zip,
            target_dir=tmp_path / "out",
            gemini_home=tmp_path / "gemini",
            expected_sha256=matching_bad_sha,
            skip_hydration=True,
            sleep_fn=sleep_calls.append,
        )

    assert sleep_calls == [5, 15, 45]
    assert not not_a_zip.exists()
