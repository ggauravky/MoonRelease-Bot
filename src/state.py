"""JSON persistent state management, validation, atomic writes, and release history."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Any, Sequence

from src.youtube import Video

logger = logging.getLogger(__name__)

STATE_SCHEMA_VERSION = 1
_HISTORY_HEADER = (
    "# MoonRelease — Release Notification History\n\n"
    "This file is automatically updated by MoonRelease whenever release notifications are delivered to Telegram.\n\n"
    "| Notified At (UTC) | Channel | Title | Video ID | Delivery Mode | Watch |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)


class StateError(Exception):
    """Raised when persistent state is corrupted, invalid, or cannot be written."""


@dataclass
class ReleaseState:
    """In-memory representation of processed YouTube releases and initialization state."""

    schema_version: int = STATE_SCHEMA_VERSION
    initialized: bool = False
    initialized_channels: list[str] = field(default_factory=list)
    posted_video_ids: list[str] = field(default_factory=list)
    videos: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._seen_ids: set[str] = set(self.posted_video_ids)

    def is_channel_initialized(self, channel_id: str) -> bool:
        """Return True if a channel has already completed first-run initialization."""
        if channel_id in self.initialized_channels:
            return True
        if self.initialized and not self.initialized_channels:
            return True
        return False

    def mark_channel_initialized(self, channel_id: str) -> None:
        """Mark a channel as initialized without deleting existing records."""
        self.initialized = True
        if channel_id and channel_id not in self.initialized_channels:
            self.initialized_channels.append(channel_id)

    def has_video(self, video_id: str) -> bool:
        """Return True if video_id has already been processed."""
        return video_id in self._seen_ids

    def filter_new_videos(self, videos: Sequence[Video]) -> list[Video]:
        """Return unseen videos while deduplicating within the input batch."""
        new_videos: list[Video] = []
        batch_seen: set[str] = set()
        for video in videos:
            if video.video_id in self._seen_ids or video.video_id in batch_seen:
                continue
            batch_seen.add(video.video_id)
            new_videos.append(video)
        return new_videos

    def record_video(
        self,
        video: Video,
        *,
        status: str = "sent",
        delivery_mode: str | None = None,
    ) -> bool:
        """Record a processed video ID and metadata. Returns True if newly added."""
        already_seen = video.video_id in self._seen_ids
        if not already_seen:
            self._seen_ids.add(video.video_id)
            self.posted_video_ids.append(video.video_id)

        entry: dict[str, Any] = {
            "video_id": video.video_id,
            "channel_id": video.channel_id,
            "channel_name": video.channel_name,
            "title": video.title,
            "url": video.url,
            "published_at": video.published_at,
            "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": status,
        }
        if delivery_mode:
            entry["delivery_mode"] = delivery_mode
        self.videos[video.video_id] = entry
        return not already_seen

    def to_dict(self) -> dict[str, Any]:
        """Serialize state into a JSON-compatible dictionary."""
        return {
            "schema_version": self.schema_version,
            "initialized": self.initialized,
            "initialized_channels": list(self.initialized_channels),
            "posted_video_ids": list(self.posted_video_ids),
            "videos": dict(self.videos),
        }


def load_state(path: Path) -> ReleaseState:
    """Load and validate persistent state from JSON. Creates empty state if file is absent."""
    if not path.exists():
        logger.info("State file %s does not exist yet; starting with empty state.", path)
        return ReleaseState()

    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StateError(f"Unable to read state file '{path}': {exc}") from exc

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise StateError(
            f"State file '{path}' contains invalid JSON (line {exc.lineno}, col {exc.colno}): {exc.msg}"
        ) from exc

    if not isinstance(payload, dict):
        raise StateError(
            f"State file '{path}' must contain a JSON object, got {type(payload).__name__}."
        )

    schema_version = payload.get("schema_version", STATE_SCHEMA_VERSION)
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise StateError(
            f"Invalid 'schema_version' in '{path}': expected integer."
        )

    raw_video_ids = payload.get("posted_video_ids", [])
    if not isinstance(raw_video_ids, list) or not all(
        isinstance(vid, str) and vid.strip() for vid in raw_video_ids
    ):
        raise StateError(
            f"Invalid 'posted_video_ids' in '{path}': expected list of video ID strings."
        )

    if "initialized" in payload:
        initialized = payload["initialized"]
        if not isinstance(initialized, bool):
            raise StateError(
                f"Invalid 'initialized' flag in '{path}': expected boolean."
            )
    else:
        initialized = bool(raw_video_ids)

    initialized_channels = payload.get("initialized_channels", [])
    if not isinstance(initialized_channels, list) or not all(
        isinstance(ch, str) and ch.strip() for ch in initialized_channels
    ):
        raise StateError(
            f"Invalid 'initialized_channels' in '{path}': expected list of strings."
        )

    deduped_ids: list[str] = []
    seen: set[str] = set()
    for vid in raw_video_ids:
        if vid not in seen:
            seen.add(vid)
            deduped_ids.append(vid)

    videos = payload.get("videos", {})
    if not isinstance(videos, dict):
        raise StateError(f"Invalid 'videos' mapping in '{path}': expected JSON object.")

    return ReleaseState(
        schema_version=schema_version,
        initialized=initialized,
        initialized_channels=list(dict.fromkeys(initialized_channels)),
        posted_video_ids=deduped_ids,
        videos=dict(videos),
    )


def save_state(state: ReleaseState, path: Path) -> None:
    """Atomically persist state to JSON using a temporary file and os.replace."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StateError(
            f"Failed to create directory '{path.parent}' for state file: {exc}"
        ) from exc

    serialized = json.dumps(state.to_dict(), indent=2, ensure_ascii=False) + "\n"
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".posted_videos_",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            tmp_file.write(serialized)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, path)
    except OSError as exc:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise StateError(f"Failed to save state file '{path}': {exc}") from exc


def _escape_markdown_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def append_release_history(
    history_path: Path,
    video: Video,
    delivery_mode: str,
    *,
    notified_at: str | None = None,
) -> None:
    """Append a human-readable Markdown row for a delivered release notification."""
    timestamp = notified_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    row = (
        f"| {_escape_markdown_cell(timestamp)} "
        f"| {_escape_markdown_cell(video.channel_name)} "
        f"| {_escape_markdown_cell(video.title)} "
        f"| `{_escape_markdown_cell(video.video_id)}` "
        f"| {_escape_markdown_cell(delivery_mode)} "
        f"| [YouTube]({video.url}) |\n"
    )
    try:
        history_path.parent.mkdir(parents=True, exist_ok=True)
        if not history_path.exists() or not history_path.read_text(encoding="utf-8").strip():
            history_path.write_text(_HISTORY_HEADER + row, encoding="utf-8")
        else:
            with history_path.open("a", encoding="utf-8") as handle:
                handle.write(row)
    except OSError as exc:
        logger.warning("Could not update release history file %s: %s", history_path, exc)
