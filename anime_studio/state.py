"""Atomic JSON state store for resumable anime_studio runs."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


VALID_STATUSES = ("pending", "done", "failed", "needs_reconcile", "deferred")


@dataclass
class AssetRecord:
    status: str = "pending"
    media_id: str | None = None
    server_path: str | None = None
    local_path: str | None = None
    project_id: str | None = None
    idempotency_key: str | None = None
    take: int = 0
    model: str | None = None
    prompt: str | None = None
    route: str | None = None
    visibility: str | None = None
    qc: dict[str, Any] = field(default_factory=dict)
    credits: int = 0
    flagged: bool = False
    flag_reason: str | None = None
    error: str | None = None
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AssetRecord":
        known = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in raw.items() if k in known}
        return cls(**filtered)


class StateStore:
    """Thread-safe, atomically persisted ``state.json`` store."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self.meta: dict[str, Any] = {
            "version": 1,
            "credits_spent": 0,
            "credits_cap": 1500,
            "flow_project_id": None,
            "job_id": None,
        }
        self.assets: dict[str, AssetRecord] = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            if not self.path.is_file():
                return
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError(f"State file must be a JSON object: {self.path}")
            if isinstance(raw.get("meta"), dict):
                self.meta.update(raw["meta"])
            assets_raw = raw.get("assets") or {}
            if isinstance(assets_raw, dict):
                self.assets = {
                    str(k): AssetRecord.from_dict(v)
                    for k, v in assets_raw.items()
                    if isinstance(v, dict)
                }

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "meta": self.meta,
                "assets": {k: v.to_dict() for k, v in sorted(self.assets.items())},
            }
            data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
            fd, tmp_name = tempfile.mkstemp(
                prefix=".state_", suffix=".tmp", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_name, self.path)
            finally:
                if os.path.exists(tmp_name):
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass

    def get(self, asset_id: str) -> AssetRecord | None:
        with self._lock:
            return self.assets.get(asset_id)

    def is_done(self, asset_id: str, *, require_local: bool = False) -> bool:
        with self._lock:
            rec = self.assets.get(asset_id)
            if rec is None or rec.status != "done":
                return False
            if require_local:
                return bool(rec.local_path and Path(rec.local_path).is_file() and Path(rec.local_path).stat().st_size > 0)
            return True

    def is_needs_reconcile(self, asset_id: str) -> bool:
        with self._lock:
            rec = self.assets.get(asset_id)
            return rec is not None and rec.status == "needs_reconcile"

    def put(self, asset_id: str, record: AssetRecord, *, flush: bool = True) -> AssetRecord:
        if record.status not in VALID_STATUSES:
            raise ValueError(f"Invalid asset status: {record.status!r}")
        record.updated_at = time.time()
        with self._lock:
            self.assets[asset_id] = record
            if flush:
                self.save()
        return record

    def update(self, asset_id: str, *, flush: bool = True, **fields: Any) -> AssetRecord:
        with self._lock:
            rec = self.assets.get(asset_id) or AssetRecord()
            for key, value in fields.items():
                if hasattr(rec, key):
                    setattr(rec, key, value)
            if rec.status not in VALID_STATUSES:
                raise ValueError(f"Invalid asset status: {rec.status!r}")
            rec.updated_at = time.time()
            self.assets[asset_id] = rec
            if flush:
                self.save()
            return rec

    def add_credits(self, amount: int, *, flush: bool = True) -> int:
        with self._lock:
            total = max(0, int(self.meta.get("credits_spent") or 0)) + max(0, int(amount))
            self.meta["credits_spent"] = total
            if flush:
                self.save()
            return total

    def needs_reconcile_list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"asset_id": k, **v.to_dict()}
                for k, v in sorted(self.assets.items())
                if v.status == "needs_reconcile"
            ]

    def summary(self) -> dict[str, int]:
        with self._lock:
            counts: dict[str, int] = {s: 0 for s in VALID_STATUSES}
            for rec in self.assets.values():
                counts[rec.status] = counts.get(rec.status, 0) + 1
            return counts
