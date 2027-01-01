from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


def utc_now_iso() -> str:
    """Return a UTC timestamp with millisecond precision."""

    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def clip_text(value: Any, limit: int) -> str:
    """Convert *value* to text and cap it at *limit* characters.

    If truncation is needed, a short marker is included inside the limit so the
    returned string never exceeds ``limit`` characters.
    """

    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    elif isinstance(value, bytes):
        text = value.decode("utf-8", errors="replace")
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:
            text = str(value)

    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text

    marker = f"\n...[truncated {len(text) - limit} chars]"
    if len(marker) >= limit:
        return text[:limit]
    return text[: limit - len(marker)] + marker
