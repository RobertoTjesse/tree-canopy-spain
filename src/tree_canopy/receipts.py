"""Append-only JSONL receipts ledger: lets a rerun skip completed work items."""

from __future__ import annotations

import json
import os
from pathlib import Path


class Receipts:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._items: dict[str, dict] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    self._items[rec["key"]] = rec

    def done(self, key: str) -> bool:
        return self._items.get(key, {}).get("status") == "done"

    def get(self, key: str) -> dict | None:
        return self._items.get(key)

    def record(self, key: str, status: str = "done", **info) -> dict:
        rec = {"key": key, "status": status, **info}
        self._items[key] = rec
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return rec

    def forget(self, key: str) -> None:
        """Invalidate ONE item (--force on a tile must not touch the others)."""
        self._items.pop(key, None)
        self.record(key, status="invalidated")

    def keys(self, status: str = "done") -> list[str]:
        return [k for k, v in self._items.items() if v.get("status") == status]
