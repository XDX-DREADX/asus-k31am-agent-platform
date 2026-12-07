"""
ux_healthcheck.py — Pemeriksa Read-Only Harian Sesi Google Stitch & UX Pilot.

Menggunakan Playwright Chromium dengan Persistent Browser Profile di
`/srv/ag/ssd-state/chromium-ux-profile` pada sesi X11 (`DISPLAY=:0`).
Apabila salah satu sesi terdeteksi kedaluwarsa (login redirect / unauthenticated),
status di-update ke `SESSION_EXPIRED` dan alert aman dikirim ke `ntfy.sh`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import signal
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

from .config import NodeConfig
from .hub_client import HubClient

LOGIN_REDIRECT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"accounts\.google\.com/(?:ServiceLogin|v3/signin|InteractiveLogin)", re.IGNORECASE),
    re.compile(r"/(?:login|signin|sign-in|auth/login)(?:[/?#]|$)", re.IGNORECASE),
)

UNAUTH_DOM_MARKERS: tuple[str, ...] = (
    'data-ag-auth="expired"',
    'input[type="password"]',
    "Sign in to continue",
    "Log in to UX Pilot",
)


class BrowserPageProtocol(Protocol):
    @property
    def url(self) -> str: ...
    def goto(self, url: str, **kwargs: Any) -> Any: ...
    def content(self) -> str: ...
    def close(self) -> None: ...


class BrowserContextProtocol(Protocol):
    def new_page(self) -> Any: ...
    def cookies(self, urls: list[str] | None = None) -> list[dict[str, Any]]: ...
    def close(self) -> None: ...


@dataclass
class UXHealthResult:
    overall_status: str  # "VALID" | "SESSION_EXPIRED" | "LOCKED" | "ERROR"
    stitch: str  # "VALID" | "EXPIRED" | "ERROR" | "SKIPPED"
    ux_pilot: str  # "VALID" | "EXPIRED" | "ERROR" | "SKIPPED"
    expired_providers: list[str]
    ntfy_alert_sent: bool
    playwright_cleanly_closed: bool
    checked_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def find_lingering_chromium_profile_pids(
    profile_path: Path,
    proc_root: Path = Path("/proc"),
) -> list[int]:
    """
    Memindai `/proc/<pid>/cmdline` di Linux (tanpa shell/ps) untuk mencari proses
    Chromium/Playwright yang masih memegang `--user-data-dir=<profile_path>`.
    """
    if not proc_root.is_dir():
        return []

    my_pid = os.getpid()
    profile_str = str(profile_path.resolve())
    pids: list[int] = []

    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        cmdline_file = entry / "cmdline"
        try:
            raw = cmdline_file.read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        cmd_text = raw.decode("utf-8", errors="ignore")
        if profile_str in cmd_text and (
            "chrom" in cmd_text.lower() or "playwright" in cmd_text.lower()
        ):
            pids.append(pid)

    return sorted(pids)


def ensure_playwright_chromium_terminated(
    profile_path: Path,
    proc_root: Path = Path("/proc"),
    grace_timeout_sec: float = 4.0,
) -> bool:
    """
    Menjamin seluruh proses Chromium Playwright pada `profile_path` telah berhenti
    100% bersih (SIGTERM ramah untuk flush profil SSD -> SIGKILL bila membandel)
    sebelum Antigravity GUI diizinkan bekerja.
    """
    lingering = find_lingering_chromium_profile_pids(profile_path, proc_root=proc_root)
    if not lingering:
        return True

    sigterm = getattr(signal, "SIGTERM", 15)
    sigkill = getattr(signal, "SIGKILL", sigterm)

    for pid in lingering:
        try:
            os.kill(pid, sigterm)
        except OSError:
            pass

    deadline = time.monotonic() + grace_timeout_sec
    while time.monotonic() < deadline:
        still_alive = find_lingering_chromium_profile_pids(profile_path, proc_root=proc_root)
        if not still_alive:
            return True
        time.sleep(0.15)

    for pid in find_lingering_chromium_profile_pids(profile_path, proc_root=proc_root):
        try:
            os.kill(pid, sigkill)
        except OSError:
            pass
    time.sleep(0.1)

    # Bersihkan SingletonLock yatim bila seluruh proses sudah mati
    remaining = find_lingering_chromium_profile_pids(profile_path, proc_root=proc_root)
    if not remaining:
        singleton_lock = profile_path / "SingletonLock"
        if singleton_lock.is_symlink() or singleton_lock.exists():
            try:
                singleton_lock.unlink()
            except OSError:
                pass
        return True
    return False


@contextmanager
def default_playwright_persistent_context(
    config: NodeConfig,
    headless: bool = True,
    device_scale_factor: int = 1,
    viewport: dict[str, int] | None = None,
) -> Iterator[Any]:
    """
    Membuka Persistent Browser Profile Chromium di `/srv/ag/ssd-state/chromium-ux-profile`
    pada sesi X11 (`DISPLAY=:0`) dan menjamin penutupan penuh di blok `finally`.
    """
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Paket 'playwright' belum terpasang. Instal dengan: pip install 'ag-agent-orchestrator[ux]'"
        ) from exc

    config.chromium_ux_profile.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("DISPLAY", config.x11_display)

    pw = sync_playwright().start()
    context = None
    try:
        context = pw.chromium.launch_persistent_context(
            user_data_dir=str(config.chromium_ux_profile),
            headless=headless,
            device_scale_factor=device_scale_factor,
            viewport=viewport or {"width": 1440, "height": 900},
            args=[
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
            ],
        )
        yield context
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                pass
        try:
            pw.stop()
        except Exception:
            pass
        ensure_playwright_chromium_terminated(config.chromium_ux_profile)


def is_page_session_expired(
    final_url: str,
    html_content: str,
    cookies: list[dict[str, Any]],
    provider: str,
) -> bool:
    """Mengevaluasi secara read-only apakah halaman telah terlempar ke login wall."""
    for pat in LOGIN_REDIRECT_PATTERNS:
        if pat.search(final_url):
            return True

    lower_html = html_content.lower()
    for marker in UNAUTH_DOM_MARKERS:
        if marker.lower() in lower_html:
            return True

    # Untuk Google Stitch, cek minimal adanya cookie sesi Google jika tidak ada elemen workspace eksplisit
    if provider == "stitch" and "data-stitch-authenticated" not in lower_html:
        cookie_names = {str(c.get("name", "")) for c in cookies}
        google_auth_cookies = {"SID", "SSID", "HSID", "__Secure-1PSID", "__Secure-3PSID"}
        if cookies and not (cookie_names & google_auth_cookies):
            return True

    if provider == "ux_pilot" and "data-uxpilot-authenticated" not in lower_html:
        if 'href="/login"' in lower_html and "dashboard" not in lower_html:
            return True

    return False


def run_ux_healthcheck(
    config: NodeConfig,
    hub_client: HubClient | None = None,
    context_factory: Callable[..., Any] | None = None,
    headless: bool = True,
    job_id: str | None = None,
) -> UXHealthResult:
    """
    Menjalankan pemeriksaan read-only sesi Google Stitch & UX Pilot.
    Jika salah satu expired, meng-update status `SESSION_EXPIRED` dan mengirim alert `ntfy.sh`.
    """
    client = hub_client or HubClient(config)
    now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    config.runtime_dir.mkdir(parents=True, exist_ok=True)

    if config.chromium_lock_file.is_file():
        locked_res = UXHealthResult(
            overall_status="LOCKED",
            stitch="SKIPPED",
            ux_pilot="SKIPPED",
            expired_providers=[],
            ntfy_alert_sent=False,
            playwright_cleanly_closed=True,
            checked_at=now_utc,
        )
        return locked_res

    config.chromium_lock_file.write_text(f"healthcheck:{os.getpid()}:{now_utc}\n", encoding="utf-8")
    open_ctx = context_factory or default_playwright_persistent_context

    stitch_status = "ERROR"
    ux_pilot_status = "ERROR"
    expired_list: list[str] = []
    cleanly_closed = False

    try:
        with open_ctx(config=config, headless=headless) as browser_ctx:
            for provider_key, target_url in (
                ("stitch", config.stitch_url),
                ("ux_pilot", config.ux_pilot_url),
            ):
                page = browser_ctx.new_page()
                try:
                    page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
                    final_url = str(page.url)
                    html = str(page.content())
                    cookies = list(browser_ctx.cookies([target_url]))
                    expired = is_page_session_expired(
                        final_url=final_url,
                        html_content=html,
                        cookies=cookies,
                        provider=provider_key,
                    )
                    state_str = "EXPIRED" if expired else "VALID"
                    if expired:
                        expired_list.append(provider_key)
                except Exception:
                    state_str = "ERROR"
                finally:
                    try:
                        page.close()
                    except Exception:
                        pass

                if provider_key == "stitch":
                    stitch_status = state_str
                else:
                    ux_pilot_status = state_str
    finally:
        cleanly_closed = ensure_playwright_chromium_terminated(config.chromium_ux_profile)
        config.chromium_lock_file.unlink(missing_ok=True)

    if expired_list:
        overall = "SESSION_EXPIRED"
    elif stitch_status == "VALID" and ux_pilot_status == "VALID":
        overall = "VALID"
    else:
        overall = "ERROR"

    ntfy_sent = False
    details = {
        "stitch": stitch_status,
        "ux_pilot": ux_pilot_status,
        "expired_providers": expired_list,
        "checked_at": now_utc,
    }

    # Sinkronkan ke tabel ux_sessions di SQLite (stitch & chromium_ux)
    client.record_ux_session_sqlite(
        provider="stitch",
        status="EXPIRED" if stitch_status == "EXPIRED" else ("IDLE" if stitch_status == "VALID" else "ERROR"),
        details=details,
        job_id=job_id,
    )
    client.record_ux_session_sqlite(
        provider="chromium_ux",
        status="EXPIRED" if expired_list else ("IDLE" if overall == "VALID" else "ERROR"),
        details=details,
        job_id=job_id,
    )

    if overall == "SESSION_EXPIRED":
        if job_id:
            client.transition_job_state(
                job_id=job_id,
                new_state="SESSION_EXPIRED",
                error_code="UX_SESSION_EXPIRED",
                error_message=f"Expired UX sessions: {', '.join(expired_list)}",
            )
        providers_label = ", ".join(expired_list)
        ntfy_sent = client.send_ntfy_alert(
            title="[AG-UX] SESSION_EXPIRED",
            message=(
                f"Sesi browser UX ({providers_label}) pada node {config.device_id} "
                "kedaluwarsa (SESSION_EXPIRED). Silakan perbarui login pada sesi X11."
            ),
            priority=4,
            tags=["key", "warning"],
        )

    result = UXHealthResult(
        overall_status=overall,
        stitch=stitch_status,
        ux_pilot=ux_pilot_status,
        expired_providers=expired_list,
        ntfy_alert_sent=ntfy_sent,
        playwright_cleanly_closed=cleanly_closed,
        checked_at=now_utc,
    )
    config.ux_health_file.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ag-ux-healthcheck",
        description="Read-only healthcheck sesi Google Stitch & UX Pilot pada profil Chromium SSD.",
    )
    parser.add_argument("--env-file", type=Path, default=None, help="Path ke /etc/ag/ag.env")
    parser.add_argument("--headed", action="store_true", help="Jalankan dengan jendela X11 terlihat")
    parser.add_argument("--job-id", default=None, help="ID job opsional bila dipanggil pre-flight")
    args = parser.parse_args(argv)

    cfg = NodeConfig.from_env(args.env_file)
    res = run_ux_healthcheck(cfg, headless=not args.headed, job_id=args.job_id)
    print(json.dumps(res.to_dict(), indent=2))
    return 0 if res.overall_status == "VALID" else 2


if __name__ == "__main__":
    sys.exit(main())
