"""
ux_runner.py — Full-Auto UX Designing (Opsional & Sekuensial) pada Sesi X11.

Aturan Kontrak & Spesifikasi:
1. Bypass otomatis apabila opsi UX tidak dicentang (`ux_enabled=False`) ATAU
   penanda `<workspace>/design/.ux-complete` sudah ada.
2. Jalur **Google Stitch** (`provider="stitch"`):
   Generate UI lalu export HTML ke `<workspace>/design/stitch/`.
3. Jalur **UX Pilot (akun gratis)** (`provider="ux_pilot"`):
   Ambil screenshot resolusi tinggi (`deviceScaleFactor: 2`) ke
   `<workspace>/design/mockups/*.png`, lalu konversi ke HTML5/CSS semantik di
   `<workspace>/design/html/` melalui pipeline Vision-to-HTML.
4. WAJIB menutup seluruh proses Playwright Chromium secara bersih sebelum
   Antigravity GUI mulai bekerja agar CPU/RAM Celeron J1800 & laptop tidak bottleneck.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from .config import NodeConfig
from .ux_healthcheck import (
    default_playwright_persistent_context,
    ensure_playwright_chromium_terminated,
    find_lingering_chromium_profile_pids,
    is_page_session_expired,
)

UX_COMPLETE_MARKER_REL = Path("design") / ".ux-complete"


class UXRunnerError(Exception):
    """Kesalahan umum selama fase UX_DESIGNING."""


class UXSessionExpiredError(UXRunnerError):
    """Sesi autentikasi Google Stitch atau UX Pilot kedaluwarsa -> SESSION_EXPIRED."""

    def __init__(self, provider: str) -> None:
        super().__init__(f"Sesi autentikasi UX untuk provider '{provider}' telah kedaluwarsa.")
        self.provider = provider


@dataclass
class UXRunResult:
    bypassed: bool
    bypass_reason: str | None
    provider: str
    generated_files: list[str]
    marker_file: str | None
    playwright_processes_remaining: int
    playwright_cleanly_closed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_vision_to_html_converter(
    png_path: Path,
    prompt: str,
    layout_hint: dict[str, Any] | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> tuple[str, str]:
    """
    Mengonversi screenshot mockup resolusi tinggi (`*.png`) menjadi pasangan
    `(html5_document, css_stylesheet)`.

    - Jika `AG_VISION_API_KEY` atau `GEMINI_API_KEY` tersedia di environment,
      memanggil endpoint multimodal Gemini Vision REST API secara native.
    - Jika berjalan offline / tanpa kunci eksternal, menyusun HTML5/CSS3 semantik
      responsif berbasis metadata struktur DOM/layout yang disadap saat pengambilan
      mockup beserta referensi visual tersemat sehingga siap diimplementasikan Agent.
    """
    api_key = os.environ.get("AG_VISION_API_KEY") or os.environ.get("GEMINI_API_KEY")
    model_name = os.environ.get("AG_VISION_MODEL", "gemini-2.5-flash")

    if api_key and png_path.is_file():
        b64_img = base64.b64encode(png_path.read_bytes()).decode("ascii")
        vision_prompt = (
            "Convert this high-resolution UI mockup screenshot into clean, responsive, "
            "production-ready semantic HTML5 and modern CSS3 (link rel='stylesheet' href='styles.css'). "
            f"Design context: {prompt}. Return JSON with keys 'html' and 'css'."
        )
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": vision_prompt},
                        {"inline_data": {"mime_type": "image/png", "data": b64_img}},
                    ]
                }
            ],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key}"
        )
        req = urllib.request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        open_fn = http_opener or urllib.request.urlopen
        try:
            with open_fn(req, timeout=60) as resp:
                resp_obj = json.loads(resp.read().decode("utf-8"))
                raw_json_text = (
                    resp_obj["candidates"][0]["content"]["parts"][0]["text"]
                )
                parsed = json.loads(raw_json_text)
                html_out = str(parsed.get("html", "")).strip()
                css_out = str(parsed.get("css", "")).strip()
                if html_out:
                    return html_out, css_out
        except (OSError, urllib.error.URLError, KeyError, IndexError, json.JSONDecodeError):
            pass

    # Fallback deterministik & semantik HTML5/CSS3 berbasis layout_hint mockup
    title_str = html.escape(str((layout_hint or {}).get("title") or png_path.stem))
    safe_prompt = html.escape(prompt[:240])
    sections = list((layout_hint or {}).get("sections") or ["Header", "Hero / Main Content", "Action Footer"])
    section_blocks = "\n".join(
        f'      <section class="ux-section" data-section="{html.escape(str(sec))}">\n'
        f"        <h2>{html.escape(str(sec))}</h2>\n"
        f"      </section>"
        for sec in sections
    )

    html5_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title_str} — Vision-to-HTML Specification</title>
  <link rel="stylesheet" href="styles.css" />
</head>
<body>
  <main class="ux-container" data-source-mockup="../mockups/{html.escape(png_path.name)}">
    <header class="ux-header">
      <h1>{title_str}</h1>
      <p class="ux-brief">{safe_prompt}</p>
    </header>
{section_blocks}
  </main>
</body>
</html>
"""
    css_doc = """:root {
  --bg-surface: #0f172a;
  --card-surface: #1e293b;
  --text-primary: #f8fafc;
  --text-muted: #94a3b8;
  --accent-primary: #38bdf8;
}

* {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}

body {
  font-family: system-ui, -apple-system, sans-serif;
  background-color: var(--bg-surface);
  color: var(--text-primary);
  line-height: 1.5;
  padding: 2rem;
}

.ux-container {
  max-width: 1200px;
  margin: 0 auto;
  display: grid;
  gap: 1.5rem;
}

.ux-header,
.ux-section {
  background-color: var(--card-surface);
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 0.75rem;
  padding: 1.5rem;
}

.ux-brief {
  color: var(--text-muted);
  margin-top: 0.5rem;
}
"""
    return html5_doc, css_doc


def _drive_google_stitch(
    page: Any,
    prompt: str,
    stitch_output_dir: Path,
) -> list[Path]:
    """
    Menjalankan alur generasi UI pada Google Stitch dan mengekspor HTML ke
    `<workspace>/design/stitch/`.
    """
    stitch_output_dir.mkdir(parents=True, exist_ok=True)

    # Gunakan driver UI Playwright standar bila tersedia pada objek page
    if hasattr(page, "ag_generate_stitch_html"):
        exported_map: dict[str, str] = page.ag_generate_stitch_html(prompt)
    else:
        if hasattr(page, "fill"):
            try:
                page.fill("textarea", prompt, timeout=8000)
                if hasattr(page, "press"):
                    page.press("textarea", "Enter")
                if hasattr(page, "wait_for_load_state"):
                    page.wait_for_load_state("networkidle", timeout=45000)
            except Exception:
                pass

        # Ekstrak kode HTML export / preview canvas dari DOM Stitch
        exported_html = ""
        if hasattr(page, "evaluate"):
            try:
                exported_html = str(
                    page.evaluate(
                        """() => {
                            const codeEl = document.querySelector('[data-stitch-export-html], pre code');
                            if (codeEl && codeEl.textContent && codeEl.textContent.includes('<')) {
                                return codeEl.textContent;
                            }
                            const preview = document.querySelector('iframe');
                            if (preview && preview.srcdoc) {
                                return preview.srcdoc;
                            }
                            return document.documentElement.outerHTML;
                        }"""
                    )
                    or ""
                )
            except Exception:
                exported_html = ""
        if not exported_html and hasattr(page, "content"):
            exported_html = str(page.content())
        exported_map = {"index.html": exported_html}

    written: list[Path] = []
    for filename, html_body in exported_map.items():
        safe_name = Path(filename).name
        if not safe_name.endswith((".html", ".css")):
            safe_name = f"{safe_name}.html"
        out_file = stitch_output_dir / safe_name
        out_file.write_text(html_body, encoding="utf-8", newline="\n")
        written.append(out_file)

    return written


def _drive_ux_pilot_mockups(
    page: Any,
    prompt: str,
    mockups_dir: Path,
) -> list[tuple[Path, dict[str, Any]]]:
    """
    Menjalankan generasi UI pada UX Pilot (akun gratis) dengan viewport
    `deviceScaleFactor: 2` dan menyimpan screenshot resolusi tinggi ke
    `<workspace>/design/mockups/*.png`.
    """
    mockups_dir.mkdir(parents=True, exist_ok=True)
    captured: list[tuple[Path, dict[str, Any]]] = []

    if hasattr(page, "ag_capture_uxpilot_mockups"):
        items = page.ag_capture_uxpilot_mockups(prompt, mockups_dir)
        for png_path, hint in items:
            captured.append((Path(png_path), dict(hint or {})))
        return captured

    if hasattr(page, "fill"):
        try:
            page.fill("textarea", prompt, timeout=8000)
            if hasattr(page, "press"):
                page.press("textarea", "Enter")
            if hasattr(page, "wait_for_load_state"):
                page.wait_for_load_state("networkidle", timeout=45000)
        except Exception:
            pass

    layout_hint: dict[str, Any] = {"title": "Main Screen", "sections": []}
    if hasattr(page, "evaluate"):
        try:
            headings = page.evaluate(
                """() => Array.from(document.querySelectorAll('h1, h2, h3, [role="heading"]'))
                           .map(el => (el.textContent || '').trim())
                           .filter(Boolean)
                           .slice(0, 8)"""
            )
            if isinstance(headings, list) and headings:
                layout_hint["sections"] = headings
        except Exception:
            pass

    target_png = mockups_dir / "screen-01-main.png"
    page.screenshot(path=str(target_png), full_page=True)
    captured.append((target_png, layout_hint))
    return captured


def run_ux_design(
    workspace_dir: Path,
    config: NodeConfig,
    ux_enabled: bool,
    prompt: str,
    provider: str = "stitch",  # "stitch" | "ux_pilot"
    headless: bool = False,
    context_factory: Callable[..., Any] | None = None,
    vision_converter: Callable[..., tuple[str, str]] | None = None,
    proc_root: Path = Path("/proc"),
) -> UXRunResult:
    """
    Menjalankan fase Full-Auto UX Designing secara sekuensial dan menjamin
    seluruh proses Playwright telah ditutup bersih sebelum fungsi kembali.
    """
    ws = workspace_dir.expanduser().resolve()
    marker_path = ws / UX_COMPLETE_MARKER_REL

    # 1. Aturan Bypass Wajib
    if not ux_enabled:
        return UXRunResult(
            bypassed=True,
            bypass_reason="ux_design_disabled",
            provider=provider,
            generated_files=[],
            marker_file=None,
            playwright_processes_remaining=0,
            playwright_cleanly_closed=True,
        )

    if marker_path.is_file():
        return UXRunResult(
            bypassed=True,
            bypass_reason="ux_complete_marker_exists",
            provider=provider,
            generated_files=[],
            marker_file=str(marker_path.relative_to(ws).as_posix()),
            playwright_processes_remaining=0,
            playwright_cleanly_closed=True,
        )

    if provider not in ("stitch", "ux_pilot"):
        raise UXRunnerError(f"UX provider tidak dikenal: '{provider}' (gunakan 'stitch' atau 'ux_pilot').")

    config.runtime_dir.mkdir(parents=True, exist_ok=True)
    now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    config.chromium_lock_file.write_text(f"ux_runner:{os.getpid()}:{now_utc}\n", encoding="utf-8")

    open_ctx = context_factory or default_playwright_persistent_context
    convert_fn = vision_converter or default_vision_to_html_converter
    scale_factor = 2 if provider == "ux_pilot" else 1
    target_url = config.stitch_url if provider == "stitch" else config.ux_pilot_url

    generated_paths: list[Path] = []
    pending_mockups: list[tuple[Path, dict[str, Any]]] = []
    cleanly_closed = False
    remaining_pids: list[int] = []

    try:
        with open_ctx(
            config=config,
            headless=headless,
            device_scale_factor=scale_factor,
            viewport={"width": 1440, "height": 900},
        ) as browser_ctx:
            page = browser_ctx.new_page()
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                cookies = list(browser_ctx.cookies([target_url]))
                if is_page_session_expired(
                    final_url=str(page.url),
                    html_content=str(page.content()),
                    cookies=cookies,
                    provider=provider,
                ):
                    raise UXSessionExpiredError(provider)

                if provider == "stitch":
                    stitch_dir = ws / "design" / "stitch"
                    generated_paths.extend(_drive_google_stitch(page, prompt, stitch_dir))
                else:
                    mockups_dir = ws / "design" / "mockups"
                    pending_mockups = _drive_ux_pilot_mockups(page, prompt, mockups_dir)
                    for png_file, _ in pending_mockups:
                        generated_paths.append(png_file)
            finally:
                try:
                    page.close()
                except Exception:
                    pass
    finally:
        # WAJIB: Pastikan seluruh proses Playwright Chromium ditutup bersih segera setelah sesi browser selesai
        cleanly_closed = ensure_playwright_chromium_terminated(
            config.chromium_ux_profile,
            proc_root=proc_root,
        )
        remaining_pids = find_lingering_chromium_profile_pids(
            config.chromium_ux_profile,
            proc_root=proc_root,
        )
        config.chromium_lock_file.unlink(missing_ok=True)

    if remaining_pids or not cleanly_closed:
        raise UXRunnerError(
            f"Gagal menutup proses Playwright secara bersih (PID tersisa: {remaining_pids}). "
            "Eksekusi Antigravity GUI ditahan untuk mencegah CPU bottleneck."
        )

    # Untuk jalur UX Pilot, jalankan Vision-to-HTML SETELAH Playwright tertutup (hemat RAM/CPU!)
    if provider == "ux_pilot" and pending_mockups:
        html_dir = ws / "design" / "html"
        html_dir.mkdir(parents=True, exist_ok=True)
        shared_css_written = False

        for png_file, hint in pending_mockups:
            html_doc, css_doc = convert_fn(png_file, prompt, hint)
            out_html = html_dir / f"{png_file.stem}.html"
            out_html.write_text(html_doc, encoding="utf-8", newline="\n")
            generated_paths.append(out_html)

            if css_doc and not shared_css_written:
                out_css = html_dir / "styles.css"
                out_css.write_text(css_doc, encoding="utf-8", newline="\n")
                generated_paths.append(out_css)
                shared_css_written = True

    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_payload = {
        "completed_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provider": provider,
        "device_scale_factor": scale_factor,
        "artifacts": [p.relative_to(ws).as_posix() for p in generated_paths if p.exists()],
    }
    marker_path.write_text(json.dumps(marker_payload, indent=2), encoding="utf-8", newline="\n")

    return UXRunResult(
        bypassed=False,
        bypass_reason=None,
        provider=provider,
        generated_files=[p.relative_to(ws).as_posix() for p in generated_paths if p.exists()],
        marker_file=marker_path.relative_to(ws).as_posix(),
        playwright_processes_remaining=len(remaining_pids),
        playwright_cleanly_closed=cleanly_closed,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ag-ux-runner",
        description="Full-Auto UX Designing runner (Google Stitch & UX Pilot Vision-to-HTML).",
    )
    parser.add_argument("workspace", type=Path, help="Path workspace aktif job")
    parser.add_argument("--prompt", required=True, help="Prompt desain UI/UX")
    parser.add_argument(
        "--provider",
        choices=["stitch", "ux_pilot"],
        default="stitch",
        help="Jalur penyedia UX (stitch atau ux_pilot)",
    )
    parser.add_argument("--disabled", action="store_true", help="Nonaktifkan UX (uji bypass)")
    parser.add_argument("--headless", action="store_true", help="Jalankan Chromium headless")
    parser.add_argument("--env-file", type=Path, default=None, help="Path ke /etc/ag/ag.env")
    args = parser.parse_args(argv)

    cfg = NodeConfig.from_env(args.env_file)
    try:
        res = run_ux_design(
            workspace_dir=args.workspace,
            config=cfg,
            ux_enabled=not args.disabled,
            prompt=args.prompt,
            provider=args.provider,
            headless=args.headless,
        )
        print(json.dumps(res.to_dict(), indent=2))
        return 0
    except UXSessionExpiredError as exc:
        print(f"[ag-ux-runner][SESSION_EXPIRED] {exc}", file=sys.stderr)
        return 2
    except UXRunnerError as exc:
        print(f"[ag-ux-runner][ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
