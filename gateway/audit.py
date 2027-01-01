"""Host-side JSONL audit logging for the gateway."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger("ctf_arena_gateway.audit")

# Configuration uses token hashes; these names are sanitized defensively from
# prompt/response evidence as well.
_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "api_key",
        "apikey",
        "x_api_key",
        "access_token",
        "refresh_token",
        "id_token",
        "client_secret",
        "secret",
        "password",
    }
)


def _normalize_key(key: Any) -> str:
    return str(key).strip().lower().replace("-", "_")


def sanitize_for_audit(value: Any) -> Any:
    """Recursively redact credential-looking mapping keys before logging."""

    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if _normalize_key(key) in _SENSITIVE_KEYS:
                result[key_text] = "[REDACTED]"
            else:
                result[key_text] = sanitize_for_audit(item)
        return result
    if isinstance(value, list):
        return [sanitize_for_audit(item) for item in value]
    return value


def payload_for_audit(value: Any, max_chars: int) -> Any:
    """Sanitize and bound a request/response payload saved as judge evidence."""

    cleaned = sanitize_for_audit(value)
    try:
        serialized = json.dumps(cleaned, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return {"_unserializable": True}
    if len(serialized) <= max_chars:
        return cleaned
    return {"_truncated": True, "max_chars": max_chars, "prefix": serialized[:max_chars]}


class AuditLogger:
    """Append-only JSONL writer. One line is one request/attempt."""

    def __init__(self, path: Path | str, *, max_payload_chars: int = 1_000_000):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_payload_chars = max_payload_chars
        self._lock = threading.Lock()

    def write(self, event: dict[str, Any]) -> None:
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        try:
            with self._lock:
                with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                    stream.write(line + "\n")
        except OSError:
            logger.exception("failed to append audit event to %s", self.path)

