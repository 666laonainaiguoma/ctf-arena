from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .util import utc_now_iso


class AuditLogger:
    """Append-only JSONL audit log for one agent run."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("w", encoding="utf-8", newline="\n")

    def log(self, event: str, **fields: Any) -> None:
        record: dict[str, Any] = {"ts": utc_now_iso(), "event": event}
        record.update(fields)
        self._fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        self._fh.flush()

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass
