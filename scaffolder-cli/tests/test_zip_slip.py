"""
Unit test proteksi keamanan **Zip Slip** pada `ag-unpack` & `safe_extract_zip`.
"""

from __future__ import annotations

import io
import json
import stat
import zipfile
from pathlib import Path

import pytest

from ag_scaffolder.archive import safe_extract_zip, write_sha256_sidecar
from ag_scaffolder.contract import ZipSlipError
from ag_scaffolder.unpacker import unpack_project


def _build_malicious_zip(zip_path: Path, entries: list[tuple[str, bytes, int | None]]) -> Path:
    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, payload, unix_mode in entries:
            info = zipfile.ZipInfo(filename=arcname)
            if unix_mode is not None:
                info.external_attr = (unix_mode & 0xFFFF) << 16
            zf.writestr(info, payload)
    return zip_path


@pytest.mark.parametrize(
    "malicious_entry",
    [
        "../escaped.txt",
        "../../etc/cron.d/pwn",
        "subdir/../../escaped_from_sub.txt",
        "..\\windows_traversal.bat",
        "nested\\..\\..\\outside.dll",
        "/etc/passwd",
        "\\Windows\\System32\\drivers\\etc\\hosts",
        "C:/Windows/Temp/evil.exe",
        "C:\\Users\\Public\\evil.ps1",
        "normal.txt:ads_hidden_stream",
    ],
)
def test_safe_extract_rejects_all_zip_slip_vectors(tmp_path: Path, malicious_entry: str) -> None:
    malicious_zip = tmp_path / "malicious.agpack.zip"
    _build_malicious_zip(
        malicious_zip,
        [
            ("safe_file.txt", b"safe content", None),
            (malicious_entry, b"malicious payload", None),
        ],
    )

    target_dir = tmp_path / "unpack_target"
    sentinel_outside = tmp_path / "escaped.txt"

    with pytest.raises(ZipSlipError):
        safe_extract_zip(malicious_zip, target_dir)

    # Atomic pre-flight check: tidak boleh ada file safe_file.txt yang telanjur ditulis!
    assert not (target_dir / "safe_file.txt").exists()
    assert not sentinel_outside.exists()


def test_safe_extract_rejects_unix_symlink_inside_zip(tmp_path: Path) -> None:
    symlink_zip = tmp_path / "symlink_attack.agpack.zip"
    symlink_mode = stat.S_IFLNK | 0o777
    _build_malicious_zip(
        symlink_zip,
        [
            ("escape_link", b"/etc", symlink_mode),
            ("escape_link/passwd", b"overwritten", None),
        ],
    )

    target_dir = tmp_path / "target"
    with pytest.raises(ZipSlipError, match="symlink"):
        safe_extract_zip(symlink_zip, target_dir)


def test_unpack_project_zip_slip_triggers_integrity_halt_and_ntfy(tmp_path: Path) -> None:
    malicious_zip = tmp_path / "slip.agpack.zip"
    _build_malicious_zip(malicious_zip, [("../pwned.sh", b"echo pwned", None)])
    write_sha256_sidecar(malicious_zip)

    captured_requests: list[tuple[str, dict[str, object]]] = []

    class DummyResponse(io.BytesIO):
        status = 200

        def __enter__(self) -> "DummyResponse":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def fake_opener(req: object, timeout: int = 10) -> DummyResponse:
        url = getattr(req, "full_url")
        raw_data = getattr(req, "data") or b"{}"
        captured_requests.append((url, json.loads(raw_data.decode("utf-8"))))
        return DummyResponse(b'{"ok": true}')

    valid_topic = "ag_alert_random_9f8e7d6c5b4a3210_secure"

    with pytest.raises(ZipSlipError):
        unpack_project(
            archive_path=malicious_zip,
            target_dir=tmp_path / "dest",
            gemini_home=tmp_path / "gemini",
            job_id="job_slip_01",
            device_id="laptop-01",
            hub_url="http://100.64.0.1:8765",
            bearer_token="tok_test",
            ntfy_topic=valid_topic,
            skip_hydration=True,
            http_opener=fake_opener,
        )

    assert len(captured_requests) == 2
    transition_url, transition_body = captured_requests[0]
    assert transition_url.endswith("/api/jobs/job_slip_01/transition")
    assert transition_body["state"] == "FAILED_INTEGRITY_HALT"

    ntfy_url, ntfy_body = captured_requests[1]
    assert ntfy_url == "https://ntfy.sh/"
    assert ntfy_body["topic"] == valid_topic
    assert ntfy_body["priority"] == 5
