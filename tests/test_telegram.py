"""Tests for Telegram notification formatting, delivery, fallback, and secret masking."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest
import requests

from src.config import AppConfig, configure_logging
from src.telegram import (
    TelegramClient,
    TelegramError,
    build_watch_keyboard,
    escape_html,
    format_release_message,
    format_test_message,
)
from src.youtube import Video


def _make_config(**overrides: object) -> AppConfig:
    defaults: dict[str, object] = {
        "telegram_bot_token": "123456789:ABCdefGHIjklMNOpqrsTUVwxyz12345",
        "telegram_chat_id": "@moondevs_releases",
        "youtube_channel_ids": ("UC_moondevs",),
    }
    defaults.update(overrides)
    return AppConfig(**defaults)  # type: ignore[arg-type]


def _make_video(**overrides: object) -> Video:
    defaults: dict[str, object] = {
        "video_id": "abc123xyz",
        "title": "AI Automation <v2> & Demo",
        "channel_id": "UC_moondevs",
        "channel_name": "Moon Devs & Co",
        "published_at": "2026-12-16T15:00:00+00:00",
        "url": "https://www.youtube.com/watch?v=abc123xyz",
        "thumbnail_url": "https://i.ytimg.com/vi/abc123xyz/hqdefault.jpg",
        "description": "Learn <tag> & deploy cleanly.",
    }
    defaults.update(overrides)
    return Video(**defaults)  # type: ignore[arg-type]


def test_escape_html_escapes_special_characters() -> None:
    assert escape_html("A & B <tag> 'ok'") == "A &amp; B &lt;tag&gt; 'ok'"


def test_format_release_message_matches_expected_layout_and_escapes() -> None:
    config = _make_config()
    video = _make_video()

    rendered = format_release_message(video, config)

    assert "<b>🎬 New Release Alert!</b>" in rendered
    assert "🎥 <b>Title:</b> AI Automation &lt;v2&gt; &amp; Demo" in rendered
    assert "👤 <b>Channel:</b> Moon Devs &amp; Co" in rendered
    assert "📅 <b>Published:</b> 2026-12-16 15:00 UTC" in rendered


def test_format_release_message_supports_custom_template_and_branding() -> None:
    config = _make_config(
        brand_name="The Moon Devs Studio",
        notification_header="🚀 Studio Drop",
        message_template="{header} [{brand}]\n{title}\n{short_description}",
    )
    video = _make_video()

    rendered = format_release_message(video, config)

    assert "🚀 Studio Drop [The Moon Devs Studio]" in rendered
    assert "AI Automation &lt;v2&gt; &amp; Demo" in rendered
    assert "Learn &lt;tag&gt; &amp; deploy cleanly." in rendered


def test_format_test_message_is_clearly_distinguished() -> None:
    config = _make_config()
    test_msg = format_test_message(config)

    assert "Test Notification" in test_msg
    assert "not an actual YouTube release alert" in test_msg
    assert "UC_moondevs" in test_msg


def test_build_watch_keyboard() -> None:
    keyboard = build_watch_keyboard("https://www.youtube.com/watch?v=abc123xyz")
    assert keyboard == {
        "inline_keyboard": [
            [{"text": "Watch on YouTube", "url": "https://www.youtube.com/watch?v=abc123xyz"}]
        ]
    }


def test_send_video_notification_with_thumbnail_succeeds() -> None:
    config = _make_config()
    video = _make_video()
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"ok": True, "result": {"message_id": 42}}

    session = MagicMock(spec=requests.Session)
    session.post.return_value = ok_resp

    client = TelegramClient(
        config.telegram_bot_token,
        config.telegram_chat_id,
        session=session,
    )
    mode = client.send_video_notification(video, config)

    assert mode == "photo"
    assert session.post.call_count == 1
    called_url, called_kwargs = session.post.call_args.args[0], session.post.call_args.kwargs
    assert called_url.endswith("/sendPhoto")
    assert called_kwargs["json"]["photo"] == video.thumbnail_url
    assert called_kwargs["json"]["reply_markup"]["inline_keyboard"][0][0]["text"] == "Watch on YouTube"


def test_send_video_notification_falls_back_to_text_when_thumbnail_fails() -> None:
    config = _make_config()
    video = _make_video()

    bad_photo_resp = MagicMock()
    bad_photo_resp.status_code = 400
    bad_photo_resp.json.return_value = {
        "ok": False,
        "description": "Bad Request: failed to get HTTP URL content",
    }
    ok_text_resp = MagicMock()
    ok_text_resp.status_code = 200
    ok_text_resp.json.return_value = {"ok": True, "result": {"message_id": 43}}

    session = MagicMock(spec=requests.Session)
    session.post.side_effect = [bad_photo_resp, ok_text_resp]

    client = TelegramClient(
        config.telegram_bot_token,
        config.telegram_chat_id,
        session=session,
    )
    mode = client.send_video_notification(video, config)

    assert mode == "text"
    assert session.post.call_count == 2
    assert session.post.call_args_list[0].args[0].endswith("/sendPhoto")
    assert session.post.call_args_list[1].args[0].endswith("/sendMessage")


def test_send_video_notification_retries_429_and_raises_on_permanent_failure() -> None:
    config = _make_config()
    video = _make_video(thumbnail_url=None)

    rate_limit_resp = MagicMock()
    rate_limit_resp.status_code = 429
    rate_limit_resp.headers = {}
    rate_limit_resp.json.return_value = {
        "ok": False,
        "description": "Too Many Requests",
        "parameters": {"retry_after": 1},
    }
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"ok": True}

    session = MagicMock(spec=requests.Session)
    session.post.side_effect = [rate_limit_resp, ok_resp]
    sleeps: list[float] = []

    client = TelegramClient(
        config.telegram_bot_token,
        config.telegram_chat_id,
        session=session,
        sleep_fn=sleeps.append,
    )
    mode = client.send_video_notification(video, config)
    assert mode == "text"
    assert sleeps == [1.0]

    # Permanent 401 failure raises TelegramError immediately
    unauth_resp = MagicMock()
    unauth_resp.status_code = 401
    unauth_resp.json.return_value = {"ok": False, "description": "Unauthorized"}
    session.post.side_effect = None
    session.post.return_value = unauth_resp

    with pytest.raises(TelegramError, match="401"):
        client.send_video_notification(video, config)


def test_bot_token_is_redacted_from_exceptions_and_logs(caplog: pytest.LogCaptureFixture) -> None:
    secret_token = "987654321:SUPER_SECRET_BOT_TOKEN_XYZ"
    configure_logging("WARNING", secrets=[secret_token])

    session = MagicMock(spec=requests.Session)
    session.post.side_effect = requests.Timeout(
        f"HTTPSConnectionPool: Max retries exceeded with url: /bot{secret_token}/sendMessage"
    )

    client = TelegramClient(
        secret_token,
        "@moondevs",
        max_retries=2,
        session=session,
        sleep_fn=lambda _: None,
    )

    with caplog.at_level(logging.WARNING):
        with pytest.raises(TelegramError) as exc_info:
            client.send_test_notification(_make_config(telegram_bot_token=secret_token))

    assert secret_token not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)
    for record in caplog.records:
        rendered = logging.getLogger().handlers[0].formatter.format(record)
        assert secret_token not in rendered
