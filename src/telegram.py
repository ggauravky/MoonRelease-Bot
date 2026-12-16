"""Telegram Bot API client, HTML message formatting, and thumbnail fallback delivery."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import logging
import time
from typing import Any, Callable

import requests

from src.config import AppConfig, sanitize_secrets
from src.youtube import Video

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org"
TELEGRAM_CAPTION_MAX_LENGTH = 1024
TELEGRAM_TEXT_MAX_LENGTH = 4096
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class TelegramError(Exception):
    """Raised when a Telegram Bot API call fails permanently."""


def escape_html(text: str) -> str:
    """Escape HTML special characters required by Telegram HTML parse_mode."""
    return html.escape(text, quote=False)


def truncate_text(text: str, max_length: int, suffix: str = "...") -> str:
    """Truncate text cleanly without exceeding max_length."""
    if len(text) <= max_length:
        return text
    if max_length <= len(suffix):
        return text[:max_length]
    cutoff = max_length - len(suffix)
    return text[:cutoff].rstrip() + suffix


def format_release_message(video: Video, config: AppConfig) -> str:
    """Format a Telegram HTML notification for a YouTube video release."""
    escaped_description = escape_html(video.description) if video.description else ""
    context = {
        "header": escape_html(config.notification_header),
        "title": escape_html(video.title),
        "channel_name": escape_html(video.channel_name),
        "published_at": escape_html(video.published_display),
        "url": escape_html(video.url),
        "video_id": escape_html(video.video_id),
        "description": truncate_text(escaped_description, 600),
        "short_description": truncate_text(escaped_description, 200),
        "brand": escape_html(config.brand_name),
    }
    return config.message_template.format(**context)


def format_test_message(config: AppConfig) -> str:
    """Format a clearly labelled test notification distinct from release alerts."""
    channels = (
        ", ".join(escape_html(cid) for cid in config.youtube_channel_ids)
        if config.youtube_channel_ids
        else "Not configured yet"
    )
    sent_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return (
        f"🧪 <b>Test Notification — {escape_html(config.brand_name)}</b>\n\n"
        "✅ Your Telegram bot integration is configured and working properly.\n\n"
        f"📺 <b>Monitored Channel(s):</b> {channels}\n"
        f"🕒 <b>Sent At:</b> {sent_at}\n\n"
        "<i>This is a manual test message, not an actual YouTube release alert.</i>"
    )


def build_watch_keyboard(video_url: str, button_text: str = "Watch on YouTube") -> dict[str, Any]:
    """Build inline keyboard markup containing the YouTube watch button."""
    return {
        "inline_keyboard": [
            [
                {
                    "text": button_text,
                    "url": video_url,
                }
            ]
        ]
    }


class TelegramClient:
    """Resilient Telegram Bot API wrapper with retries and secret redaction."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        timeout: float = 15.0,
        max_retries: int = 3,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.sleep_fn = sleep_fn

    def _endpoint(self, method: str) -> str:
        return f"{TELEGRAM_API_BASE}/bot{self.bot_token}/{method}"

    def _sanitize(self, text: str) -> str:
        return sanitize_secrets(text, [self.bot_token])

    def _post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = self._endpoint(method)
        last_error = "Unknown Telegram error"

        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.post(url, json=payload, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_error = self._sanitize(str(exc))
                logger.warning(
                    "Telegram %s request failed (attempt %d/%d): %s",
                    method,
                    attempt,
                    self.max_retries,
                    last_error,
                )
            except requests.RequestException as exc:
                raise TelegramError(
                    f"Telegram {method} request error: {self._sanitize(str(exc))}"
                ) from exc
            else:
                try:
                    data = response.json()
                except ValueError:
                    data = None

                if response.status_code == 200 and isinstance(data, dict) and data.get("ok") is True:
                    return data

                description = ""
                retry_after: float | None = None
                if isinstance(data, dict):
                    description = str(data.get("description", "")).strip()
                    params = data.get("parameters")
                    if isinstance(params, dict) and "retry_after" in params:
                        try:
                            retry_after = float(params["retry_after"])
                        except (TypeError, ValueError):
                            retry_after = None

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = self._sanitize(
                        description or f"HTTP {response.status_code}"
                    )
                    logger.warning(
                        "Telegram %s returned %s (attempt %d/%d): %s",
                        method,
                        response.status_code,
                        attempt,
                        self.max_retries,
                        last_error,
                    )
                    if attempt < self.max_retries:
                        header_retry = response.headers.get("Retry-After")
                        if retry_after is None and header_retry:
                            try:
                                retry_after = float(header_retry)
                            except ValueError:
                                retry_after = None
                        delay = (
                            min(max(retry_after, 0.5), 30.0)
                            if retry_after is not None
                            else float(2 ** (attempt - 1))
                        )
                        self.sleep_fn(delay)
                        continue
                    break

                error_detail = self._sanitize(
                    description or f"HTTP {response.status_code}"
                )
                raise TelegramError(
                    f"Telegram {method} failed (status {response.status_code}): {error_detail}"
                )

            if attempt < self.max_retries:
                self.sleep_fn(float(2 ** (attempt - 1)))

        raise TelegramError(
            f"Telegram {method} failed after {self.max_retries} attempt(s): {last_error}"
        )

    def send_video_notification(self, video: Video, config: AppConfig) -> str:
        """Send a formatted release alert with optional thumbnail and text fallback.

        Returns "photo" when delivered via sendPhoto, or "text" when delivered via sendMessage.
        """
        message = format_release_message(video, config)
        reply_markup = build_watch_keyboard(video.url, config.watch_button_text)

        if config.include_thumbnail and video.thumbnail_url:
            if len(message) <= TELEGRAM_CAPTION_MAX_LENGTH:
                try:
                    self._post(
                        "sendPhoto",
                        {
                            "chat_id": self.chat_id,
                            "photo": video.thumbnail_url,
                            "caption": message,
                            "parse_mode": "HTML",
                            "reply_markup": reply_markup,
                        },
                    )
                    return "photo"
                except TelegramError as exc:
                    logger.warning(
                        "Thumbnail delivery failed for video %s (%s); falling back to text message.",
                        video.video_id,
                        exc,
                    )
            else:
                logger.info(
                    "Formatted caption for video %s exceeds %d chars; sending text notification.",
                    video.video_id,
                    TELEGRAM_CAPTION_MAX_LENGTH,
                )

        self._post(
            "sendMessage",
            {
                "chat_id": self.chat_id,
                "text": truncate_text(message, TELEGRAM_TEXT_MAX_LENGTH),
                "parse_mode": "HTML",
                "reply_markup": reply_markup,
                "disable_web_page_preview": False,
            },
        )
        return "text"

    def send_test_notification(self, config: AppConfig) -> None:
        """Send a clearly marked test notification to verify Telegram setup."""
        self._post(
            "sendMessage",
            {
                "chat_id": self.chat_id,
                "text": format_test_message(config),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )
