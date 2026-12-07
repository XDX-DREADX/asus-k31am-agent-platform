"""
Transportasi jaringan & node untuk `scaffolder-cli`:
- Pengiriman `.agpack.zip` + `.sha256` ke Hub API (`:8765` Bearer Token) atau folder node tujuan.
- Pengunduhan/penarikan ulang arsip saat retry `ag-unpack`.
- Pelaporan state `FAILED_INTEGRITY_HALT` ke Hub API / SQLite lokal.
- Pengiriman alert `ntfy.sh` sesuai guardrail keamanan `shared/contract.yaml`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from .contract import (
    NTFY_DEFAULT_SERVER,
    NTFY_MAX_MESSAGE_LEN,
    NTFY_TOPIC_REGEX,
    STATE_FAILED_INTEGRITY_HALT,
    ScaffolderError,
)

FORBIDDEN_NTFY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"/srv/", re.IGNORECASE),
    re.compile(r"[A-Za-z]:\\"),
    re.compile(r"```"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]+", re.IGNORECASE),
    re.compile(r"\b(?:10|192\.168|100\.64)\.\d{1,3}\.\d{1,3}\b"),
)


def send_ntfy_integrity_alert(
    job_id: str | None,
    device_id: str | None = None,
    ntfy_topic: str | None = None,
    ntfy_server: str | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> bool:
    """
    Mengirim alert `JOB_FAILED_INTEGRITY_HALT` ke `ntfy.sh` sesuai spesifikasi
    `shared/contract.yaml` (topik acak >=24 karakter, dilarang memuat secret/path/kode).
    Mengembalikan True apabila notifikasi berhasil dikirim.
    """
    topic = (ntfy_topic if ntfy_topic is not None else os.environ.get("AG_NTFY_TOPIC", "")).strip()
    server = (
        ntfy_server
        if ntfy_server is not None
        else os.environ.get("AG_NTFY_SERVER", NTFY_DEFAULT_SERVER)
    ).rstrip("/")

    if not topic or topic.startswith("CHANGE_ME_") or not NTFY_TOPIC_REGEX.fullmatch(topic):
        return False

    safe_job = re.sub(r"[^A-Za-z0-9_-]", "", job_id or "unknown-job")[:48] or "unknown-job"
    safe_dev = re.sub(r"[^A-Za-z0-9_-]", "", device_id or os.environ.get("AG_DEVICE_ID", "ag-node"))[:48]

    message = (
        f"Job {safe_job} pada perangkat {safe_dev} dihentikan ke status "
        f"{STATE_FAILED_INTEGRITY_HALT} setelah 3x retry verifikasi arsip gagal."
    )[:NTFY_MAX_MESSAGE_LEN]

    for forbidden in FORBIDDEN_NTFY_PATTERNS:
        if forbidden.search(message):
            return False

    payload = {
        "topic": topic,
        "title": "[AG-Alert] FAILED_INTEGRITY_HALT",
        "message": message,
        "priority": 5,
        "tags": ["rotating_light", "octagonal_sign"],
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url=f"{server}/",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )

    open_fn = http_opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=10) as resp:
            status = getattr(resp, "status", 200)
            return 200 <= int(status) < 300
    except (OSError, urllib.error.URLError):
        return False


def report_job_integrity_halt(
    reason: str,
    job_id: str | None = None,
    hub_url: str | None = None,
    bearer_token: str | None = None,
    sqlite_db_path: Path | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> dict[str, bool]:
    """
    Menetapkan status job menjadi `FAILED_INTEGRITY_HALT` pada:
    1. Database SQLite lokal (`/srv/ag/ssd-state/hub.db`) jika tersedia dan `job_id` diketahui.
    2. Endpoint Hub Control Plane (`POST /api/jobs/{job_id}/transition`) jika `hub_url` tersedia.
    """
    updated_db = False
    updated_api = False

    db_candidate = sqlite_db_path or (
        Path(os.environ["AG_SQLITE_DB_PATH"]) if os.environ.get("AG_SQLITE_DB_PATH") else None
    )
    if job_id and db_candidate and db_candidate.is_file():
        try:
            conn = sqlite3.connect(str(db_candidate), timeout=5.0)
            try:
                cur = conn.execute(
                    """
                    UPDATE jobs
                       SET state = ?,
                           error_code = 'ARCHIVE_INTEGRITY_HALT',
                           error_message = ?
                     WHERE job_id = ?
                    """,
                    (STATE_FAILED_INTEGRITY_HALT, reason[:500], job_id),
                )
                conn.commit()
                updated_db = cur.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error:
            updated_db = False

    resolved_hub = (hub_url or os.environ.get("AG_HUB_BASE_URL", "")).rstrip("/")
    resolved_token = bearer_token or os.environ.get("AG_DEVICE_BEARER_TOKEN", "")
    if job_id and resolved_hub:
        body = json.dumps(
            {
                "state": STATE_FAILED_INTEGRITY_HALT,
                "error_code": "ARCHIVE_INTEGRITY_HALT",
                "error_message": reason[:500],
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if resolved_token:
            headers["Authorization"] = f"Bearer {resolved_token}"

        req = urllib.request.Request(
            url=f"{resolved_hub}/api/jobs/{job_id}/transition",
            data=body,
            method="POST",
            headers=headers,
        )
        open_fn = http_opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=10) as resp:
                status = getattr(resp, "status", 200)
                updated_api = 200 <= int(status) < 300
        except (OSError, urllib.error.URLError):
            updated_api = False

    return {"sqlite_updated": updated_db, "hub_api_updated": updated_api}


def _encode_multipart_formdata(
    fields: dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
) -> tuple[bytes, str]:
    boundary = f"----AGPackBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, val in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n{val}\r\n'.encode("utf-8")
        )

    chunks.append(f"--{boundary}\r\n".encode("utf-8"))
    chunks.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'.encode(
            "utf-8"
        )
    )
    chunks.append(b"Content-Type: application/zip\r\n\r\n")
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))

    body = b"".join(chunks)
    content_type = f"multipart/form-data; boundary={boundary}"
    return body, content_type


def dispatch_archive_to_target(
    archive_path: Path,
    sha256_sidecar_path: Path,
    manifest_data: dict[str, Any],
    dest_dir: Path | None = None,
    hub_url: str | None = None,
    bearer_token: str | None = None,
    target_device_id: str | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """
    Mengirim paket `.agpack.zip` + `.sha256` ke:
    - Direktori inbox/outbox target (`dest_dir`), dan/atau
    - Endpoint Control Plane Hub (`POST {hub_url}/api/jobs` dengan Bearer Token).
    """
    result: dict[str, Any] = {"copied_to_dir": None, "hub_response": None}

    if dest_dir is not None:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dst_zip = dest_dir / archive_path.name
        dst_sha = dest_dir / sha256_sidecar_path.name
        if dst_zip.resolve() != archive_path.resolve():
            shutil.copy2(archive_path, dst_zip)
        if dst_sha.resolve() != sha256_sidecar_path.resolve():
            shutil.copy2(sha256_sidecar_path, dst_sha)
        result["copied_to_dir"] = str(dst_zip)

    if hub_url:
        base_url = hub_url.rstrip("/")
        token = bearer_token or os.environ.get("AG_DEVICE_BEARER_TOKEN", "")
        fields = {
            "manifest_json": json.dumps(manifest_data),
            "archive_sha256": sha256_sidecar_path.read_text(encoding="utf-8").split()[0],
        }
        if target_device_id:
            fields["target_device_id"] = target_device_id

        body, content_type = _encode_multipart_formdata(
            fields=fields,
            file_field="archive",
            filename=archive_path.name,
            file_bytes=archive_path.read_bytes(),
        )
        headers = {"Content-Type": content_type}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        req = urllib.request.Request(
            url=f"{base_url}/api/jobs",
            data=body,
            method="POST",
            headers=headers,
        )
        open_fn = http_opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=60) as resp:
                raw_resp = resp.read().decode("utf-8", errors="replace")
                try:
                    result["hub_response"] = json.loads(raw_resp)
                except json.JSONDecodeError:
                    result["hub_response"] = {"raw": raw_resp}
        except (OSError, urllib.error.URLError) as exc:
            raise ScaffolderError(f"Gagal mengirim paket ke Hub ({base_url}/api/jobs): {exc}") from exc

    return result


def download_or_copy_archive(
    destination_archive: Path,
    source_url: str | None = None,
    upstream_file: Path | None = None,
    bearer_token: str | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> Path:
    """Menarik ulang file arsip `.agpack.zip` dari Hub HTTP endpoint atau file sumber upstream."""
    destination_archive.parent.mkdir(parents=True, exist_ok=True)

    if source_url:
        headers: dict[str, str] = {}
        token = bearer_token or os.environ.get("AG_DEVICE_BEARER_TOKEN", "")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url=source_url, method="GET", headers=headers)
        open_fn = http_opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=60) as resp, open(destination_archive, "wb") as out_fp:
                shutil.copyfileobj(resp, out_fp)
        except (OSError, urllib.error.URLError) as exc:
            raise ScaffolderError(f"Gagal mengunduh arsip dari '{source_url}': {exc}") from exc
        return destination_archive

    if upstream_file is not None:
        if not upstream_file.is_file():
            raise ScaffolderError(f"Sumber arsip upstream tidak ditemukan: {upstream_file}")
        if upstream_file.resolve() != destination_archive.resolve():
            shutil.copy2(upstream_file, destination_archive)
        return destination_archive

    return destination_archive
