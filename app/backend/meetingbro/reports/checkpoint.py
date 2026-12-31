"""Atomic disk checkpoint persistence for resumable multi-hour report generation."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Sequence

from ..schemas import TranscriptSegment

_LOGGER = logging.getLogger(__name__)


def compute_checkpoint_key(
    segments: Sequence[TranscriptSegment],
    *,
    language: str,
    summary_kind: str,
    archetype: str,
    primary_model: str,
    fast_model: str,
) -> str:
    """Compute a deterministic 24-hex checkpoint key for a transcript + generation settings."""
    payload = {
        "version": "phase1-v1",
        "language": language,
        "summary_kind": summary_kind,
        "archetype": archetype,
        "primary_model": primary_model,
        "fast_model": fast_model,
        "segments": [
            [
                s.id,
                round(float(s.start_time), 3),
                round(float(s.end_time), 3),
                s.speaker_id or "",
                s.text,
            ]
            for s in segments
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


class CheckpointStore:
    """Atomic JSON checkpoint store; no-op when checkpoint_dir is None."""

    def __init__(self, checkpoint_dir: Path | str | None, key: str) -> None:
        self.key = key
        if checkpoint_dir is None:
            self.path: Path | None = None
        else:
            self.path = Path(checkpoint_dir) / f"summary_ckpt_{key}.json"

    def load(self) -> dict | None:
        if self.path is None or not self.path.exists():
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            _LOGGER.warning("Failed to load checkpoint %s: %s", self.path, exc)
            return None
        if not isinstance(data, dict) or data.get("key") != self.key or data.get("version") != 1:
            _LOGGER.warning("Ignoring incompatible checkpoint %s", self.path)
            return None
        return data

    def save(self, state: dict) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            **state,
            "version": 1,
            "key": self.key,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        tmp = self.path.with_name(f"{self.path.name}.tmp.{os.getpid()}")
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(encoded)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, self.path)

    def clear(self) -> None:
        if self.path is None:
            return
        if os.environ.get("MEETINGBRO_KEEP_CHECKPOINTS") == "1":
            return
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            _LOGGER.warning("Failed to remove checkpoint %s: %s", self.path, exc)
