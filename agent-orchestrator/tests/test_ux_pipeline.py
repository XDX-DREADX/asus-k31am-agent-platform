"""
Unit test `ux_healthcheck.py` dan `ux_runner.py`:
- Read-only session check Google Stitch & UX Pilot -> deteksi `SESSION_EXPIRED` + `ntfy.sh`.
- Bypass `ux_runner` saat tidak dicentang atau `design/.ux-complete` sudah ada.
- Jalur Google Stitch -> `<workspace>/design/stitch/*.html`.
- Jalur UX Pilot (akun gratis) -> `deviceScaleFactor: 2` screenshot ke `<workspace>/design/mockups/*.png`
  + Vision-to-HTML ke `<workspace>/design/html/*.html`, dengan jaminan Playwright tertutup bersih
  sebelum langkah berikutnya berjalan.
"""

from __future__ import annotations

import io
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ag_orchestrator.config import NodeConfig
from ag_orchestrator.hub_client import HubClient
from ag_orchestrator.ux_healthcheck import run_ux_healthcheck
from ag_orchestrator.ux_runner import UX_COMPLETE_MARKER_REL, run_ux_design


class FakePage:
    def __init__(self, pages_map: dict[str, tuple[str, str]], state_tracker: dict[str, Any]) -> None:
        self._pages_map = pages_map
        self._tracker = state_tracker
        self.url = "about:blank"
        self._html = "<html></html>"
        self.closed = False

    def goto(self, url: str, **kwargs: Any) -> None:
        final_url, html_body = self._pages_map.get(url, (url, "<html data-stitch-authenticated='1'></html>"))
        self.url = final_url
        self._html = html_body

    def content(self) -> str:
        return self._html

    def ag_generate_stitch_html(self, prompt: str) -> dict[str, str]:
        return {
            "index.html": f"<!DOCTYPE html><html><body><h1>Stitch UI: {prompt}</h1></body></html>"
        }

    def screenshot(self, path: str, full_page: bool = True) -> None:
        # Tulis header PNG minimal valid
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\nFAKE_HIDPI_SCREENSHOT_2X")

    def evaluate(self, script: str) -> list[str]:
        return ["Navigation Bar", "Telemetry Grid", "Node Controls"]

    def close(self) -> None:
        self.closed = True


class FakeBrowserContext:
    def __init__(
        self,
        pages_map: dict[str, tuple[str, str]],
        cookies_list: list[dict[str, Any]],
        tracker: dict[str, Any],
    ) -> None:
        self._pages_map = pages_map
        self._cookies = cookies_list
        self._tracker = tracker
        self.pages_created: list[FakePage] = []

    def new_page(self) -> FakePage:
        p = FakePage(self._pages_map, self._tracker)
        self.pages_created.append(p)
        return p

    def cookies(self, urls: list[str] | None = None) -> list[dict[str, Any]]:
        return list(self._cookies)

    def close(self) -> None:
        self._tracker["context_closed"] = True


def _init_hub_db(db_path: Path, device_id: str) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    schema_sql = (repo_root / "shared" / "schema.sql").read_text(encoding="utf-8")
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(schema_sql)
        conn.execute(
            """
            INSERT INTO devices (device_id, name, role, is_laptop, status, auth_token_hash)
            VALUES (?, 'ASUS K31AM-J', 'HUB_AGENT', 0, 'ONLINE', 'hash_hub')
            """,
            (device_id,),
        )
        conn.commit()
    finally:
        conn.close()


def test_ux_healthcheck_detects_expired_session_updates_db_and_sends_ntfy(tmp_path: Path) -> None:
    db_path = tmp_path / "hub.db"
    _init_hub_db(db_path, "hub-k31am")

    cfg = NodeConfig(
        device_id="hub-k31am",
        ssd_state_root=tmp_path / "ssd-state",
        chromium_ux_profile=tmp_path / "ssd-state" / "chromium-ux-profile",
        sqlite_db_path=db_path,
        ntfy_enabled=True,
        ntfy_topic="ag_ux_alert_random_topic_9876543210abcd",
    )

    ntfy_calls: list[dict[str, Any]] = []

    class DummyResp(io.BytesIO):
        status = 200

        def __enter__(self) -> "DummyResp":
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def fake_opener(req: object, timeout: int = 10) -> DummyResp:
        url = getattr(req, "full_url")
        if "ntfy.sh" in url:
            ntfy_calls.append(json.loads((getattr(req, "data") or b"{}").decode("utf-8")))
        return DummyResp(b"{}")

    tracker: dict[str, Any] = {"context_closed": False}

    @contextmanager
    def fake_ctx_factory(**kwargs: Any) -> Iterator[FakeBrowserContext]:
        pages = {
            cfg.stitch_url: (
                "https://accounts.google.com/ServiceLogin?continue=stitch",
                "<html><body>Sign in to continue</body></html>",
            ),
            cfg.ux_pilot_url: (
                cfg.ux_pilot_url,
                "<html data-uxpilot-authenticated='1'><body>Workspace</body></html>",
            ),
        }
        ctx = FakeBrowserContext(pages, cookies_list=[], tracker=tracker)
        try:
            yield ctx
        finally:
            ctx.close()

    hub = HubClient(cfg, http_opener=fake_opener)
    res = run_ux_healthcheck(cfg, hub_client=hub, context_factory=fake_ctx_factory)

    assert res.overall_status == "SESSION_EXPIRED"
    assert res.stitch == "EXPIRED"
    assert res.ux_pilot == "VALID"
    assert res.expired_providers == ["stitch"]
    assert res.ntfy_alert_sent is True
    assert tracker["context_closed"] is True
    assert len(ntfy_calls) == 1
    assert ntfy_calls[0]["priority"] == 4

    conn = sqlite3.connect(str(db_path))
    try:
        rows = dict(conn.execute("SELECT provider, status FROM ux_sessions").fetchall())
    finally:
        conn.close()
    assert rows["stitch"] == "EXPIRED"
    assert rows["chromium_ux"] == "EXPIRED"


def test_ux_runner_bypass_stitch_and_ux_pilot_vision_to_html_sequential_close(tmp_path: Path) -> None:
    cfg = NodeConfig(
        device_id="hub-k31am",
        ssd_state_root=tmp_path / "ssd-state",
        chromium_ux_profile=tmp_path / "ssd-state" / "chromium-ux-profile",
    )

    # 1. Bypass saat tidak dicentang
    ws_disabled = tmp_path / "ws_disabled"
    ws_disabled.mkdir()
    r_disabled = run_ux_design(ws_disabled, cfg, ux_enabled=False, prompt="Dashboard")
    assert r_disabled.bypassed is True
    assert r_disabled.bypass_reason == "ux_design_disabled"

    # 2. Jalur Google Stitch -> design/stitch/index.html + design/.ux-complete
    ws_stitch = tmp_path / "ws_stitch"
    ws_stitch.mkdir()
    stitch_tracker: dict[str, Any] = {"context_closed": False, "scale_factor": None}

    @contextmanager
    def stitch_ctx_factory(**kwargs: Any) -> Iterator[FakeBrowserContext]:
        stitch_tracker["scale_factor"] = kwargs.get("device_scale_factor")
        ctx = FakeBrowserContext(
            {cfg.stitch_url: (cfg.stitch_url, "<html data-stitch-authenticated='1'></html>")},
            cookies_list=[{"name": "SID", "value": "ok"}],
            tracker=stitch_tracker,
        )
        try:
            yield ctx
        finally:
            ctx.close()

    r_stitch = run_ux_design(
        workspace_dir=ws_stitch,
        config=cfg,
        ux_enabled=True,
        prompt="Smart Home Control Hub",
        provider="stitch",
        context_factory=stitch_ctx_factory,
        proc_root=tmp_path / "empty_proc",
    )
    assert r_stitch.bypassed is False
    assert (ws_stitch / "design" / "stitch" / "index.html").is_file()
    assert (ws_stitch / UX_COMPLETE_MARKER_REL).is_file()
    assert stitch_tracker["context_closed"] is True

    # Panggilan kedua pada workspace yang sama WAJIB bypass karena design/.ux-complete sudah ada!
    r_stitch_again = run_ux_design(
        workspace_dir=ws_stitch,
        config=cfg,
        ux_enabled=True,
        prompt="Smart Home Control Hub",
        provider="stitch",
    )
    assert r_stitch_again.bypassed is True
    assert r_stitch_again.bypass_reason == "ux_complete_marker_exists"

    # 3. Jalur UX Pilot (akun gratis): deviceScaleFactor=2 -> design/mockups/*.png ->
    #    Playwright WAJIB sudah tertutup SAAT Vision-to-HTML berjalan -> design/html/*.html
    ws_pilot = tmp_path / "ws_pilot"
    ws_pilot.mkdir()
    pilot_tracker: dict[str, Any] = {"context_closed": False, "scale_factor": None}
    closed_before_vision: list[bool] = []

    @contextmanager
    def pilot_ctx_factory(**kwargs: Any) -> Iterator[FakeBrowserContext]:
        pilot_tracker["scale_factor"] = kwargs.get("device_scale_factor")
        ctx = FakeBrowserContext(
            {cfg.ux_pilot_url: (cfg.ux_pilot_url, "<html data-uxpilot-authenticated='1'></html>")},
            cookies_list=[],
            tracker=pilot_tracker,
        )
        try:
            yield ctx
        finally:
            ctx.close()

    def spy_vision_converter(png_path: Path, prompt: str, hint: dict[str, Any]) -> tuple[str, str]:
        # Pastikan Playwright context SUDAH ditutup bersih sebelum konversi Vision-to-HTML jalan!
        closed_before_vision.append(bool(pilot_tracker["context_closed"]))
        return (
            f"<!DOCTYPE html><html><body><section>{prompt}</section></body></html>",
            "body { background: #000; }",
        )

    r_pilot = run_ux_design(
        workspace_dir=ws_pilot,
        config=cfg,
        ux_enabled=True,
        prompt="Telemetry Mobile View",
        provider="ux_pilot",
        context_factory=pilot_ctx_factory,
        vision_converter=spy_vision_converter,
        proc_root=tmp_path / "empty_proc",
    )

    assert pilot_tracker["scale_factor"] == 2
    assert closed_before_vision == [True]
    assert r_pilot.playwright_cleanly_closed is True
    assert (ws_pilot / "design" / "mockups" / "screen-01-main.png").is_file()
    assert (ws_pilot / "design" / "html" / "screen-01-main.html").is_file()
    assert (ws_pilot / "design" / "html" / "styles.css").is_file()
