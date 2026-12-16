"""End-to-end CLI orchestration tests with mocked YouTube RSS and Telegram APIs."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src import main as cli
from src.state import load_state
from src.telegram import TelegramError
from src.youtube import Video


def _set_valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:mock_token_xyz")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@moondevs_channel")
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC_channel_1")


def _make_video(video_id: str, title: str, published_at: str) -> Video:
    return Video(
        video_id=video_id,
        title=title,
        channel_id="UC_channel_1",
        channel_name="The Moon Devs",
        published_at=published_at,
        url=f"https://www.youtube.com/watch?v={video_id}",
        thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
    )


def test_first_run_initializes_silently_without_flooding_telegram(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_valid_env(monkeypatch)
    state_file = tmp_path / "posted_videos.json"
    history_file = tmp_path / "release_history.md"

    existing_videos = [
        _make_video("old1", "Old Video 1", "2026-12-10T10:00:00Z"),
        _make_video("old2", "Old Video 2", "2026-12-12T10:00:00Z"),
    ]
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda *a, **kw: existing_videos)
    mock_client = MagicMock()
    monkeypatch.setattr(cli, "TelegramClient", lambda *a, **kw: mock_client)

    code = cli.main(
        ["--state-file", str(state_file), "--history-file", str(history_file)]
    )

    assert code == 0
    mock_client.send_video_notification.assert_not_called()
    state = load_state(state_file)
    assert state.initialized is True
    assert state.posted_video_ids == ["old1", "old2"]
    assert not history_file.exists()


def test_subsequent_run_detects_multiple_uploads_and_prevents_duplicates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_valid_env(monkeypatch)
    state_file = tmp_path / "posted_videos.json"
    history_file = tmp_path / "release_history.md"

    v1 = _make_video("v1", "Existing", "2026-12-14T10:00:00Z")
    v2 = _make_video("v2", "New First", "2026-12-15T10:00:00Z")
    v3 = _make_video("v3", "New Second", "2026-12-16T10:00:00Z")

    mock_client = MagicMock()
    mock_client.send_video_notification.return_value = "photo"
    monkeypatch.setattr(cli, "TelegramClient", lambda *a, **kw: mock_client)

    # First run initializes with v1
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda *a, **kw: [v1])
    assert cli.main(["--state-file", str(state_file), "--history-file", str(history_file)]) == 0
    mock_client.send_video_notification.assert_not_called()

    # Second run detects v2 and v3
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda *a, **kw: [v1, v2, v3])
    assert cli.main(["--state-file", str(state_file), "--history-file", str(history_file)]) == 0

    sent_ids = [
        call.args[0].video_id
        for call in mock_client.send_video_notification.call_args_list
    ]
    assert sent_ids == ["v2", "v3"]
    assert load_state(state_file).posted_video_ids == ["v1", "v2", "v3"]
    assert "New First" in history_file.read_text(encoding="utf-8")

    # Third run with same feed sends nothing
    mock_client.send_video_notification.reset_mock()
    assert cli.main(["--state-file", str(state_file), "--history-file", str(history_file)]) == 0
    mock_client.send_video_notification.assert_not_called()


def test_partial_delivery_failure_saves_confirmed_video_and_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_valid_env(monkeypatch)
    state_file = tmp_path / "posted_videos.json"
    history_file = tmp_path / "release_history.md"

    v1 = _make_video("v1", "Baseline", "2026-12-14T10:00:00Z")
    v2 = _make_video("v2", "Confirmed Upload", "2026-12-15T10:00:00Z")
    v3 = _make_video("v3", "Failed Upload", "2026-12-16T10:00:00Z")

    # Initialize with v1
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda *a, **kw: [v1])
    monkeypatch.setattr(cli, "TelegramClient", lambda *a, **kw: MagicMock())
    assert cli.main(["--init", "--state-file", str(state_file), "--history-file", str(history_file)]) == 0

    # v2 succeeds, v3 fails
    mock_client = MagicMock()
    mock_client.send_video_notification.side_effect = ["photo", TelegramError("network down")]
    monkeypatch.setattr(cli, "TelegramClient", lambda *a, **kw: mock_client)
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda *a, **kw: [v1, v2, v3])

    exit_code = cli.main(["--state-file", str(state_file), "--history-file", str(history_file)])
    assert exit_code == 1
    assert load_state(state_file).posted_video_ids == ["v1", "v2"]

    # Retry posts only v3
    mock_client.send_video_notification.reset_mock()
    mock_client.send_video_notification.side_effect = ["text"]
    assert cli.main(["--state-file", str(state_file), "--history-file", str(history_file)]) == 0
    assert [
        call.args[0].video_id
        for call in mock_client.send_video_notification.call_args_list
    ] == ["v3"]
    assert load_state(state_file).posted_video_ids == ["v1", "v2", "v3"]


def test_dry_run_preview_latest_test_and_demo_latest_modes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _set_valid_env(monkeypatch)
    state_file = tmp_path / "posted_videos.json"
    history_file = tmp_path / "release_history.md"
    summary_file = tmp_path / "step_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))

    v1 = _make_video("v1", "Launch Trailer", "2026-12-16T12:00:00Z")
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda *a, **kw: [v1])
    mock_client = MagicMock()
    mock_client.send_video_notification.return_value = "photo"
    monkeypatch.setattr(cli, "TelegramClient", lambda *a, **kw: mock_client)

    # --preview-latest does not send or create state
    assert cli.main(["--preview-latest", "--state-file", str(state_file)]) == 0
    assert "Launch Trailer" in capsys.readouterr().out
    assert not state_file.exists()
    mock_client.send_video_notification.assert_not_called()

    # --dry-run on uninitialized state reports initialization without writing state
    assert cli.main(["--dry-run", "--state-file", str(state_file)]) == 0
    assert "first-run initialization" in capsys.readouterr().out
    assert not state_file.exists()

    # --init followed by --dry-run with a new video previews without sending or saving
    assert cli.main(["--init", "--state-file", str(state_file)]) == 0
    v2 = _make_video("v2", "Dry Run Preview Release", "2026-12-16T14:00:00Z")
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda *a, **kw: [v1, v2])
    assert cli.main(["--dry-run", "--state-file", str(state_file)]) == 0
    dry_out = capsys.readouterr().out
    assert "Dry Run Preview Release" in dry_out
    assert load_state(state_file).posted_video_ids == ["v1"]
    mock_client.send_video_notification.assert_not_called()

    # Reset feed to v1 for remaining checks
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda *a, **kw: [v1])
    state_file.unlink()

    # --test calls send_test_notification without modifying state
    assert cli.main(["--test", "--state-file", str(state_file)]) == 0
    mock_client.send_test_notification.assert_called_once()
    assert not state_file.exists()

    # --demo-latest sends latest video and persists its ID
    assert (
        cli.main(
            [
                "--demo-latest",
                "--state-file",
                str(state_file),
                "--history-file",
                str(history_file),
            ]
        )
        == 0
    )
    mock_client.send_video_notification.assert_called_once()
    assert load_state(state_file).posted_video_ids == ["v1"]
    assert "MoonRelease Execution Summary" in summary_file.read_text(encoding="utf-8")


def test_corrupted_state_and_keyboard_interrupt_exit_codes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _set_valid_env(monkeypatch)
    bad_state = tmp_path / "bad_state.json"
    bad_state.write_text("{corrupt", encoding="utf-8")

    assert cli.main(["--state-file", str(bad_state)]) == 1

    good_state = tmp_path / "good.json"
    monkeypatch.setattr(
        cli,
        "fetch_channel_videos",
        MagicMock(side_effect=KeyboardInterrupt()),
    )
    assert cli.main(["--state-file", str(good_state)]) == 130


def test_multi_channel_monitoring_and_incremental_channel_onboarding(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:mock_token_xyz")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@moondevs_channel")
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC_chan_a,UC_chan_b")

    state_file = tmp_path / "posted_videos.json"
    history_file = tmp_path / "release_history.md"

    chan_a_v1 = _make_video("a1", "Channel A Old", "2026-12-10T10:00:00Z")
    chan_a_v2 = _make_video("a2", "Channel A New", "2026-12-16T10:00:00Z")
    chan_b_v1 = _make_video("b1", "Channel B Historical", "2026-12-11T10:00:00Z")

    # Start with only UC_chan_a initialized
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC_chan_a")
    monkeypatch.setattr(cli, "fetch_channel_videos", lambda cid, **kw: [chan_a_v1])
    mock_client = MagicMock()
    mock_client.send_video_notification.return_value = "photo"
    monkeypatch.setattr(cli, "TelegramClient", lambda *a, **kw: mock_client)
    assert cli.main(["--state-file", str(state_file), "--history-file", str(history_file)]) == 0
    mock_client.send_video_notification.assert_not_called()

    # Now enable both UC_chan_a and UC_chan_b:
    # UC_chan_a should send a2, while newly added UC_chan_b should initialize b1 silently!
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC_chan_a,UC_chan_b")
    monkeypatch.setattr(
        cli,
        "fetch_channel_videos",
        lambda cid, **kw: [chan_a_v1, chan_a_v2] if cid == "UC_chan_a" else [chan_b_v1],
    )
    assert cli.main(["--state-file", str(state_file), "--history-file", str(history_file)]) == 0

    sent_ids = [
        call.args[0].video_id
        for call in mock_client.send_video_notification.call_args_list
    ]
    assert sent_ids == ["a2"]
    loaded = load_state(state_file)
    assert loaded.initialized_channels == ["UC_chan_a", "UC_chan_b"]
    assert loaded.posted_video_ids == ["a1", "a2", "b1"]
