"""Tests for JSON persistent state validation, atomic writes, and deduplication."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.state import (
    ReleaseState,
    StateError,
    append_release_history,
    load_state,
    save_state,
)
from src.youtube import Video


def _video(video_id: str, title: str = "Sample Video") -> Video:
    return Video(
        video_id=video_id,
        title=title,
        channel_id="UC_chan1",
        channel_name="Moon Devs",
        published_at="2026-12-16T12:00:00Z",
        url=f"https://www.youtube.com/watch?v={video_id}",
    )


def test_load_missing_state_returns_uninitialized_state(tmp_path: Path) -> None:
    state = load_state(tmp_path / "missing.json")
    assert state.initialized is False
    assert state.posted_video_ids == []
    assert state.is_channel_initialized("UC_chan1") is False


def test_save_and_load_state_roundtrip(tmp_path: Path) -> None:
    state_path = tmp_path / "data" / "posted_videos.json"
    state = ReleaseState()
    state.record_video(_video("v1"), status="sent", delivery_mode="photo")
    state.mark_channel_initialized("UC_chan1")

    save_state(state, state_path)

    loaded = load_state(state_path)
    assert loaded.initialized is True
    assert loaded.initialized_channels == ["UC_chan1"]
    assert loaded.posted_video_ids == ["v1"]
    assert loaded.videos["v1"]["delivery_mode"] == "photo"
    assert loaded.has_video("v1") is True
    # Ensure no leftover atomic temp files
    assert [p.name for p in state_path.parent.iterdir()] == ["posted_videos.json"]


def test_filter_new_videos_prevents_duplicates_and_batch_repeats() -> None:
    state = ReleaseState(initialized=True, posted_video_ids=["v1"])
    candidates = [_video("v1"), _video("v2"), _video("v2"), _video("v3")]

    new_videos = state.filter_new_videos(candidates)
    assert [v.video_id for v in new_videos] == ["v2", "v3"]


def test_multi_channel_initialization_tracks_channels_independently() -> None:
    state = ReleaseState()
    state.mark_channel_initialized("UC_chan1")

    assert state.is_channel_initialized("UC_chan1") is True
    assert state.is_channel_initialized("UC_chan2") is False


def test_invalid_json_and_invalid_schema_raise_state_error(tmp_path: Path) -> None:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(StateError, match="invalid JSON"):
        load_state(bad_json)

    wrong_root = tmp_path / "list.json"
    wrong_root.write_text("[]", encoding="utf-8")
    with pytest.raises(StateError, match="must contain a JSON object"):
        load_state(wrong_root)

    wrong_ids = tmp_path / "bad_ids.json"
    wrong_ids.write_text(json.dumps({"posted_video_ids": [123]}), encoding="utf-8")
    with pytest.raises(StateError, match="posted_video_ids"):
        load_state(wrong_ids)

    wrong_init = tmp_path / "bad_init.json"
    wrong_init.write_text(json.dumps({"initialized": "yes"}), encoding="utf-8")
    with pytest.raises(StateError, match="initialized"):
        load_state(wrong_init)


def test_append_release_history_escapes_markdown_pipes(tmp_path: Path) -> None:
    history_path = tmp_path / "release_history.md"
    append_release_history(
        history_path,
        _video("vid1", title="Part 1 | Setup\nGuide"),
        delivery_mode="photo",
        notified_at="2026-12-16 15:00 UTC",
    )

    content = history_path.read_text(encoding="utf-8")
    assert "| Notified At (UTC) |" in content
    assert "Part 1 \\| Setup Guide" in content
    assert "`vid1`" in content
