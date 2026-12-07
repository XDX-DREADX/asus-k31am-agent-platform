"""
Async EventBus untuk SSE & WebSocket streaming serta Notifier `ntfy.sh` aman.
"""

from __future__ import annotations

import asyncio
import json
import re
import urllib.error
import urllib.request
from typing import Any, AsyncIterator, Callable

from .config import NTFY_TOPIC_REGEX, HubSettings

FORBIDDEN_NTFY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"/srv/", re.IGNORECASE),
    re.compile(r"[A-Za-z]:\\"),
    re.compile(r"```"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]+", re.IGNORECASE),
    re.compile(r"\b(?:10|192\.168|100\.64)\.\d{1,3}\.\d{1,3}\b"),
)


class HubEventBus:
    """Pub/Sub in-memory ringan untuk menyiarkan perubahan job & transcript ke SSE/WS."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def publish_nowait(self, event_type: str, data: dict[str, Any]) -> None:
        envelope = {"event": event_type, "data": data}
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(envelope)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(q)
        try:
            while True:
                item = await q.get()
                yield item
        finally:
            self._subscribers.discard(q)


def format_sse_frame(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload)}\n\n"


def send_safe_ntfy_notification(
    settings: HubSettings,
    title: str,
    message: str,
    priority: int = 3,
    tags: list[str] | None = None,
    http_opener: Callable[..., Any] | None = None,
) -> bool:
    """
    Mengirim push notification ke `ntfy.sh` dengan menegakkan guardrail `shared/contract.yaml`:
    - Topik wajib acak >=24..64 karakter (`^[A-Za-z0-9_-]{24,64}$`).
    - Dilarang memuat secret, token, IP internal, path sistem, maupun blok kode.
    """
    if not settings.ntfy_enabled:
        return False
    topic = settings.ntfy_topic.strip()
    if not topic or topic.startswith("CHANGE_ME_") or not NTFY_TOPIC_REGEX.fullmatch(topic):
        return False

    clean_title = title.strip()[:80]
    clean_msg = message.strip()[:280]
    for pat in FORBIDDEN_NTFY_PATTERNS:
        if pat.search(clean_title) or pat.search(clean_msg):
            return False

    body = json.dumps(
        {
            "topic": topic,
            "title": clean_title,
            "message": clean_msg,
            "priority": max(1, min(5, int(priority))),
            "tags": tags or ["terminal"],
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        url=f"{settings.ntfy_server}/",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    open_fn = http_opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=8) as resp:
            code = int(getattr(resp, "status", 200))
            return 200 <= code < 300
    except (OSError, urllib.error.URLError):
        return False
