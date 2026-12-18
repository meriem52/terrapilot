"""Append-only audit trail: one JSON line per tool call, decision or approval."""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any


class AuditLog:
    def __init__(self, path: Path, actor: str = "unknown", session_id: str | None = None) -> None:
        self.path = Path(path)
        self.actor = actor
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, **data: Any) -> dict[str, Any]:
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "session": self.session_id,
            "actor": self.actor,
            "event": event,
            **data,
        }
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with self._lock, self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return entry

    def entries(self, session_only: bool = True) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            if not session_only or entry.get("session") == self.session_id:
                out.append(entry)
        return out
