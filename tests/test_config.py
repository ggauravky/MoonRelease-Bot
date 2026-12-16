"""Tests for environment configuration loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.config import ConfigError, load_config


def test_missing_required_env_vars_raises_config_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "YOUTUBE_CHANNEL_ID"):
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(ConfigError) as exc_info:
        load_config(env_path=tmp_path / "nonexistent.env")

    message = str(exc_info.value)
    assert "TELEGRAM_BOT_TOKEN" in message
    assert "TELEGRAM_CHAT_ID" in message
    assert "YOUTUBE_CHANNEL_ID" in message
    assert ".env.example" in message


def test_loads_env_file_and_supports_multiple_channels(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for key in (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "YOUTUBE_CHANNEL_ID",
        "BRAND_NAME",
        "INCLUDE_THUMBNAIL",
    ):
        monkeypatch.delenv(key, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "TELEGRAM_BOT_TOKEN=123456:token_abc\n"
        "TELEGRAM_CHAT_ID=@moondevs_test\n"
        "YOUTUBE_CHANNEL_ID=UC_alpha, UC_beta, UC_alpha\n"
        "BRAND_NAME=Moon Studio\n"
        "INCLUDE_THUMBNAIL=false\n",
        encoding="utf-8",
    )

    config = load_config(env_path=env_file)
    assert config.telegram_bot_token == "123456:token_abc"
    assert config.telegram_chat_id == "@moondevs_test"
    assert config.youtube_channel_ids == ("UC_alpha", "UC_beta")
    assert config.youtube_channel_id == "UC_alpha"
    assert config.brand_name == "Moon Studio"
    assert config.include_thumbnail is False


def test_rejects_youtube_url_or_handle_as_channel_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@moondevs")
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "https://www.youtube.com/@moondevs")

    with pytest.raises(ConfigError, match="not a full YouTube URL or @handle"):
        load_config(env_path=tmp_path / "missing.env")


def test_rejects_invalid_message_template_placeholder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@moondevs")
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC_alpha")
    monkeypatch.setenv("MESSAGE_TEMPLATE", "New video: {unknown_field}")

    with pytest.raises(ConfigError, match="Invalid MESSAGE_TEMPLATE placeholder"):
        load_config(env_path=tmp_path / "missing.env")


def test_rejects_unmodified_example_placeholders(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:replace-with-your-botfather-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "@moondevs")
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC_alpha")

    with pytest.raises(ConfigError, match="Placeholder value"):
        load_config(env_path=tmp_path / "missing.env")
