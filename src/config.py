"""Configuration management, validation, and secret-safe logging."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
from typing import Iterable, Sequence

from dotenv import load_dotenv

DEFAULT_BRAND_NAME = "MoonRelease"
DEFAULT_NOTIFICATION_HEADER = "🎬 New Release Alert!"
DEFAULT_WATCH_BUTTON_TEXT = "Watch on YouTube"
DEFAULT_MESSAGE_TEMPLATE = (
    "<b>{header}</b>\n\n"
    "🎥 <b>Title:</b> {title}\n\n"
    "👤 <b>Channel:</b> {channel_name}\n\n"
    "📅 <b>Published:</b> {published_at}"
)
DEFAULT_STATE_FILE = Path("data/posted_videos.json")
DEFAULT_HISTORY_FILE = Path("data/release_history.md")
DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_MAX_RETRIES = 3

_CHANNEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_PLACEHOLDER_VALUES = {
    "TELEGRAM_BOT_TOKEN": "123456789:replace-with-your-botfather-token",
    "TELEGRAM_CHAT_ID": "@your_channel_or_-1001234567890",
    "YOUTUBE_CHANNEL_ID": "UC_replace_with_youtube_channel_id",
}
_TELEGRAM_BOT_URL_TOKEN_PATTERN = re.compile(r"bot\d+:[A-Za-z0-9_-]{10,}")
_RAW_TELEGRAM_TOKEN_PATTERN = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
_ALLOWED_TEMPLATE_KEYS = {
    "header": "header",
    "title": "title",
    "channel_name": "channel_name",
    "published_at": "published_at",
    "url": "url",
    "video_id": "video_id",
    "description": "description",
    "short_description": "short_description",
    "brand": "brand",
}


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


def sanitize_secrets(text: str, extra_secrets: Iterable[str] | None = None) -> str:
    """Redact bot tokens and explicit secret strings from text before logging."""
    if not text:
        return text

    sanitized = text
    if extra_secrets:
        for secret in extra_secrets:
            if secret and len(secret.strip()) >= 4:
                sanitized = sanitized.replace(secret, "[REDACTED]")

    sanitized = _TELEGRAM_BOT_URL_TOKEN_PATTERN.sub("bot[REDACTED]", sanitized)
    sanitized = _RAW_TELEGRAM_TOKEN_PATTERN.sub("[REDACTED]", sanitized)
    return sanitized


class RedactingFormatter(logging.Formatter):
    """Logging formatter that masks sensitive tokens in messages and tracebacks."""

    def __init__(
        self,
        fmt: str | None = None,
        datefmt: str | None = None,
        secrets: Sequence[str] | None = None,
    ) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self._secrets: list[str] = [s for s in (secrets or ()) if s]

    def add_secret(self, secret: str) -> None:
        """Register an additional secret string for redaction."""
        if secret and secret not in self._secrets:
            self._secrets.append(secret)

    def format(self, record: logging.LogRecord) -> str:
        formatted = super().format(record)
        return sanitize_secrets(formatted, self._secrets)


def configure_logging(
    level_name: str = "INFO",
    secrets: Sequence[str] | None = None,
) -> None:
    """Configure structured root logging with secret redaction."""
    level = getattr(logging, level_name.upper(), None)
    if not isinstance(level, int):
        raise ConfigError(
            f"Invalid LOG_LEVEL '{level_name}'. Expected DEBUG, INFO, WARNING, or ERROR."
        )

    formatter = RedactingFormatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        secrets=secrets,
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Replace existing handlers so repeated CLI invocations in tests remain clean.
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    root_logger.addHandler(stream_handler)


@dataclass(frozen=True)
class AppConfig:
    """Validated runtime configuration for MoonRelease."""

    telegram_bot_token: str
    telegram_chat_id: str
    youtube_channel_ids: tuple[str, ...]
    state_file: Path = DEFAULT_STATE_FILE
    history_file: Path = DEFAULT_HISTORY_FILE
    brand_name: str = DEFAULT_BRAND_NAME
    notification_header: str = DEFAULT_NOTIFICATION_HEADER
    watch_button_text: str = DEFAULT_WATCH_BUTTON_TEXT
    include_thumbnail: bool = True
    message_template: str = DEFAULT_MESSAGE_TEMPLATE
    request_timeout: float = DEFAULT_TIMEOUT_SECONDS
    max_retries: int = DEFAULT_MAX_RETRIES
    log_level: str = "INFO"

    @property
    def youtube_channel_id(self) -> str:
        """Return the primary (first) configured YouTube channel ID."""
        return self.youtube_channel_ids[0] if self.youtube_channel_ids else ""


def _parse_bool(raw_value: str | None, default: bool, var_name: str) -> bool:
    if raw_value is None or not raw_value.strip():
        return default
    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(
        f"Invalid boolean value for {var_name}: '{raw_value}'. Use 'true' or 'false'."
    )


def _parse_positive_float(
    raw_value: str | None, default: float, var_name: str
) -> float:
    if raw_value is None or not raw_value.strip():
        return default
    try:
        parsed = float(raw_value.strip())
    except ValueError as exc:
        raise ConfigError(
            f"Invalid numeric value for {var_name}: '{raw_value}'."
        ) from exc
    if parsed <= 0:
        raise ConfigError(f"{var_name} must be greater than 0 (got {parsed}).")
    return parsed


def _parse_channel_ids(raw_value: str) -> tuple[str, ...]:
    candidates = [part.strip() for part in raw_value.split(",") if part.strip()]
    if not candidates:
        return ()

    unique_ids: list[str] = []
    seen: set[str] = set()
    for channel_id in candidates:
        if (
            channel_id.startswith(("http://", "https://", "@"))
            or "/" in channel_id
            or "?" in channel_id
        ):
            raise ConfigError(
                f"Invalid YOUTUBE_CHANNEL_ID entry '{channel_id}'. "
                "Provide the channel ID (typically starting with 'UC', e.g. "
                "'UC_x5XG1OV2P6uZZ5FSM9Ttw'), not a full YouTube URL or @handle."
            )
        if not _CHANNEL_ID_PATTERN.match(channel_id):
            raise ConfigError(
                f"Invalid YOUTUBE_CHANNEL_ID entry '{channel_id}'. "
                "Channel IDs may only contain letters, numbers, underscores, and hyphens."
            )
        if channel_id not in seen:
            seen.add(channel_id)
            unique_ids.append(channel_id)

    return tuple(unique_ids)


def _validate_message_template(template: str) -> str:
    try:
        template.format(**_ALLOWED_TEMPLATE_KEYS)
    except KeyError as exc:
        raise ConfigError(
            f"Invalid MESSAGE_TEMPLATE placeholder {exc}. Allowed placeholders: "
            f"{', '.join(sorted(_ALLOWED_TEMPLATE_KEYS))}."
        ) from exc
    except (ValueError, IndexError) as exc:
        raise ConfigError(f"Malformed MESSAGE_TEMPLATE formatting: {exc}") from exc
    return template


def _missing_env_instructions(missing: Sequence[str]) -> str:
    descriptions = {
        "TELEGRAM_BOT_TOKEN": "Bot API token from @BotFather on Telegram",
        "TELEGRAM_CHAT_ID": "Target Telegram channel username (@channel) or numeric ID (-100...)",
        "YOUTUBE_CHANNEL_ID": "YouTube channel ID (e.g. UC_x5XG1OV2P6uZZ5FSM9Ttw, comma-separated for multiple)",
    }
    lines = [f"Missing required environment variable(s): {', '.join(missing)}."]
    for name in missing:
        lines.append(f"  - {name}: {descriptions.get(name, 'Required value')}")
    lines.extend(
        [
            "Setup instructions:",
            "  1. Local execution: copy .env.example to .env and fill in the missing values.",
            "  2. GitHub Actions: add them under Repository Settings -> Secrets and variables -> Actions -> Secrets.",
        ]
    )
    return "\n".join(lines)


def load_config(
    env_path: str | Path | None = None,
    *,
    require_telegram: bool = True,
    require_youtube: bool = True,
    state_file: Path | None = None,
    history_file: Path | None = None,
) -> AppConfig:
    """Load and validate configuration from environment variables and optional .env file."""
    target_env = Path(env_path) if env_path is not None else Path(".env")
    if target_env.is_file():
        load_dotenv(dotenv_path=target_env, override=False)

    telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    raw_youtube_ids = os.getenv("YOUTUBE_CHANNEL_ID", "").strip()

    missing: list[str] = []
    if require_telegram:
        if not telegram_bot_token:
            missing.append("TELEGRAM_BOT_TOKEN")
        if not telegram_chat_id:
            missing.append("TELEGRAM_CHAT_ID")
    if require_youtube and not raw_youtube_ids:
        missing.append("YOUTUBE_CHANNEL_ID")

    if missing:
        raise ConfigError(_missing_env_instructions(missing))

    placeholders_present = [
        name
        for name, val in (
            ("TELEGRAM_BOT_TOKEN", telegram_bot_token if require_telegram else ""),
            ("TELEGRAM_CHAT_ID", telegram_chat_id if require_telegram else ""),
            ("YOUTUBE_CHANNEL_ID", raw_youtube_ids if require_youtube else ""),
        )
        if val and val == _PLACEHOLDER_VALUES[name]
    ]
    if placeholders_present:
        raise ConfigError(
            "Placeholder value(s) detected from .env.example for: "
            f"{', '.join(placeholders_present)}. Replace them with real credentials."
        )

    youtube_channel_ids = _parse_channel_ids(raw_youtube_ids) if raw_youtube_ids else ()
    if require_youtube and not youtube_channel_ids:
        raise ConfigError(_missing_env_instructions(["YOUTUBE_CHANNEL_ID"]))

    brand_name = os.getenv("BRAND_NAME", "").strip() or DEFAULT_BRAND_NAME
    notification_header = (
        os.getenv("NOTIFICATION_HEADER", "").strip() or DEFAULT_NOTIFICATION_HEADER
    )
    watch_button_text = (
        os.getenv("WATCH_BUTTON_TEXT", "").strip() or DEFAULT_WATCH_BUTTON_TEXT
    )
    include_thumbnail = _parse_bool(
        os.getenv("INCLUDE_THUMBNAIL"), True, "INCLUDE_THUMBNAIL"
    )
    raw_template = os.getenv("MESSAGE_TEMPLATE", "")
    message_template = (
        _validate_message_template(raw_template.replace("\\n", "\n"))
        if raw_template.strip()
        else DEFAULT_MESSAGE_TEMPLATE
    )
    request_timeout = _parse_positive_float(
        os.getenv("REQUEST_TIMEOUT_SECONDS"),
        DEFAULT_TIMEOUT_SECONDS,
        "REQUEST_TIMEOUT_SECONDS",
    )
    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
    if not isinstance(getattr(logging, log_level, None), int):
        raise ConfigError(
            f"Invalid LOG_LEVEL '{log_level}'. Expected DEBUG, INFO, WARNING, or ERROR."
        )

    resolved_state = state_file or Path(
        os.getenv("STATE_FILE", "").strip() or DEFAULT_STATE_FILE
    )
    resolved_history = history_file or Path(
        os.getenv("HISTORY_FILE", "").strip() or DEFAULT_HISTORY_FILE
    )

    return AppConfig(
        telegram_bot_token=telegram_bot_token,
        telegram_chat_id=telegram_chat_id,
        youtube_channel_ids=youtube_channel_ids,
        state_file=resolved_state,
        history_file=resolved_history,
        brand_name=brand_name,
        notification_header=notification_header,
        watch_button_text=watch_button_text,
        include_thumbnail=include_thumbnail,
        message_template=message_template,
        request_timeout=request_timeout,
        log_level=log_level,
    )
