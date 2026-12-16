"""CLI entrypoint and orchestration for the MoonRelease YouTube-to-Telegram bot."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import sys
from typing import Sequence

from src.config import AppConfig, ConfigError, configure_logging, load_config
from src.state import (
    ReleaseState,
    StateError,
    append_release_history,
    load_state,
    save_state,
)
from src.telegram import TelegramClient, TelegramError, format_release_message
from src.youtube import Video, YouTubeFetchError, fetch_channel_videos, get_latest_video

logger = logging.getLogger(__name__)


@dataclass
class RunReport:
    """Structured execution summary for logging and GitHub Actions step summaries."""

    mode: str
    channels_checked: int = 0
    videos_fetched: int = 0
    initialized_channels: list[str] = field(default_factory=list)
    initialized_videos_count: int = 0
    new_videos_detected: int = 0
    notifications_sent: list[tuple[Video, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def build_arg_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser with explicit operational modes."""
    parser = argparse.ArgumentParser(
        prog="moonrelease",
        description="Automated YouTube RSS to Telegram release notification bot.",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--run",
        action="store_true",
        help="Run normal release monitoring (default mode).",
    )
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview pending release notifications or initialization without sending or saving state.",
    )
    mode_group.add_argument(
        "--test",
        action="store_true",
        help="Send a clearly marked test notification to Telegram.",
    )
    mode_group.add_argument(
        "--preview-latest",
        action="store_true",
        help="Fetch and display the latest YouTube video and its formatted message preview.",
    )
    mode_group.add_argument(
        "--demo-latest",
        action="store_true",
        help="Intentionally send the latest YouTube video notification to Telegram for demonstration.",
    )
    mode_group.add_argument(
        "--init",
        action="store_true",
        help="Initialize persistent state from current YouTube uploads without sending alerts.",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional path to a .env configuration file.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="Override persistent JSON state file path.",
    )
    parser.add_argument(
        "--history-file",
        type=Path,
        default=None,
        help="Override human-readable release history Markdown path.",
    )
    return parser


def _resolve_mode(args: argparse.Namespace) -> str:
    if args.dry_run:
        return "dry-run"
    if args.test:
        return "test"
    if args.preview_latest:
        return "preview-latest"
    if args.demo_latest:
        return "demo-latest"
    if args.init:
        return "init"
    return "run"


def _write_github_summary(report: RunReport) -> None:
    summary_path = os.getenv("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "## MoonRelease Execution Summary",
        "",
        f"- **Mode:** `{report.mode}`",
        f"- **Timestamp:** `{now_utc}`",
        f"- **Channels Checked:** {report.channels_checked}",
        f"- **Videos Fetched:** {report.videos_fetched}",
        f"- **New Uploads Detected:** {report.new_videos_detected}",
        f"- **Notifications Sent:** {len(report.notifications_sent)}",
    ]

    if report.initialized_channels:
        lines.append(
            f"- **Initialized Channels:** `{', '.join(report.initialized_channels)}` "
            f"({report.initialized_videos_count} existing video(s) recorded)"
        )
    if report.mode == "test" and not report.errors:
        lines.append("- **Test Notification:** Delivered")

    if report.notifications_sent:
        lines.extend(
            [
                "",
                "| Channel | Title | Video ID | Delivery |",
                "| --- | --- | --- | --- |",
            ]
        )
        for video, delivery_mode in report.notifications_sent:
            safe_ch = video.channel_name.replace("|", "\\|")
            safe_title = video.title.replace("|", "\\|")
            lines.append(
                f"| {safe_ch} | [{safe_title}]({video.url}) | `{video.video_id}` | `{delivery_mode}` |"
            )

    if report.errors:
        lines.extend(["", "### Errors"])
        for err in report.errors:
            lines.append(f"- {err}")

    lines.append("")
    try:
        with Path(summary_path).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines))
    except OSError as exc:
        logger.warning("Failed to write GitHub step summary: %s", exc)


def _print_video_preview(video: Video, config: AppConfig) -> None:
    rendered = format_release_message(video, config)
    print("=" * 60)
    print(f"Video ID   : {video.video_id}")
    print(f"Title      : {video.title}")
    print(f"Channel    : {video.channel_name} ({video.channel_id})")
    print(f"Published  : {video.published_display}")
    print(f"URL        : {video.url}")
    print(f"Thumbnail  : {video.thumbnail_url or 'None'}")
    print("-" * 60)
    print("Formatted Telegram Preview (HTML):")
    print(rendered)
    print(f"[Inline Button] {config.watch_button_text} -> {video.url}")
    print("=" * 60)


def _initialize_channel(
    state: ReleaseState,
    channel_id: str,
    videos: list[Video],
    state_file: Path,
) -> int:
    added = 0
    for video in videos:
        if not state.has_video(video.video_id):
            if state.record_video(video, status="initialized"):
                added += 1
    state.mark_channel_initialized(channel_id)
    save_state(state, state_file)
    return added


def _fetch_channel_or_record_error(
    channel_id: str,
    config: AppConfig,
    report: RunReport,
) -> list[Video] | None:
    """Fetch videos for a channel, logging and recording errors in report on failure."""
    report.channels_checked += 1
    try:
        videos = fetch_channel_videos(
            channel_id,
            timeout=config.request_timeout,
            max_retries=config.max_retries,
        )
    except YouTubeFetchError as exc:
        logger.error("Channel %s fetch failed: %s", channel_id, exc)
        report.errors.append(f"Channel `{channel_id}`: {exc}")
        return None
    report.videos_fetched += len(videos)
    return videos


def _persist_delivered_video(
    state: ReleaseState,
    video: Video,
    delivery_mode: str,
    config: AppConfig,
    report: RunReport,
    *,
    force_record: bool = True,
    history_label: str | None = None,
) -> bool:
    """Persist state and release history after Telegram confirms delivery."""
    if force_record or not state.has_video(video.video_id):
        try:
            state.record_video(video, status="sent", delivery_mode=delivery_mode)
            save_state(state, config.state_file)
        except StateError as exc:
            logger.critical(
                "Telegram delivered video %s, but saving state failed (%s). "
                "A duplicate notification may occur on the next run.",
                video.video_id,
                exc,
            )
            report.errors.append(
                f"State save failed after delivering `{video.video_id}`: {exc}"
            )
            return False

    append_release_history(config.history_file, video, history_label or delivery_mode)
    report.notifications_sent.append((video, delivery_mode))
    return True


def _run_monitoring(
    config: AppConfig,
    telegram_client: TelegramClient,
    report: RunReport,
) -> int:
    state = load_state(config.state_file)

    for channel_id in config.youtube_channel_ids:
        videos = _fetch_channel_or_record_error(channel_id, config, report)
        if videos is None:
            continue

        if not state.is_channel_initialized(channel_id):
            added = _initialize_channel(state, channel_id, videos, config.state_file)
            report.initialized_channels.append(channel_id)
            report.initialized_videos_count += added
            logger.info(
                "First-run initialization completed for channel %s: recorded %d existing video(s) without sending notifications.",
                channel_id,
                added,
            )
            continue

        new_videos = state.filter_new_videos(videos)
        report.new_videos_detected += len(new_videos)

        if not new_videos:
            logger.info("No new releases detected for channel %s.", channel_id)
            continue

        logger.info(
            "Detected %d new release(s) for channel %s.",
            len(new_videos),
            channel_id,
        )
        for video in new_videos:
            try:
                delivery_mode = telegram_client.send_video_notification(video, config)
            except TelegramError as exc:
                logger.error(
                    "Failed to deliver notification for video %s (%s): %s",
                    video.video_id,
                    video.title,
                    exc,
                )
                report.errors.append(f"Telegram delivery failed for `{video.video_id}`: {exc}")
                # Stop remaining sends for this channel to preserve chronological order.
                break

            if not _persist_delivered_video(state, video, delivery_mode, config, report):
                return 1
            logger.info(
                "Sent %s notification for '%s' (%s) and updated state.",
                delivery_mode,
                video.title,
                video.video_id,
            )

    return 1 if report.errors else 0


def _run_dry_run(config: AppConfig, report: RunReport) -> int:
    state = load_state(config.state_file)

    for channel_id in config.youtube_channel_ids:
        videos = _fetch_channel_or_record_error(channel_id, config, report)
        if videos is None:
            continue

        if not state.is_channel_initialized(channel_id):
            logger.info(
                "[DRY-RUN] Channel %s is uninitialized. Would record %d existing video(s) without sending notifications.",
                channel_id,
                len(videos),
            )
            print(
                f"[DRY-RUN] Channel {channel_id}: first-run initialization would record "
                f"{len(videos)} video(s) silently."
            )
            continue

        new_videos = state.filter_new_videos(videos)
        report.new_videos_detected += len(new_videos)
        if not new_videos:
            logger.info("[DRY-RUN] No new releases for channel %s.", channel_id)
            print(f"[DRY-RUN] Channel {channel_id}: no new releases detected.")
            continue

        print(f"[DRY-RUN] Channel {channel_id}: {len(new_videos)} new release(s) would be sent:")
        for video in new_videos:
            _print_video_preview(video, config)

    return 1 if report.errors else 0


def _run_init(config: AppConfig, report: RunReport) -> int:
    state = load_state(config.state_file)

    for channel_id in config.youtube_channel_ids:
        videos = _fetch_channel_or_record_error(channel_id, config, report)
        if videos is None:
            continue

        added = _initialize_channel(state, channel_id, videos, config.state_file)
        report.initialized_channels.append(channel_id)
        report.initialized_videos_count += added
        logger.info(
            "Initialized channel %s: %d newly recorded video(s), %d total fetched.",
            channel_id,
            added,
            len(videos),
        )

    return 1 if report.errors else 0


def _run_preview_latest(config: AppConfig, report: RunReport) -> int:
    for channel_id in config.youtube_channel_ids:
        videos = _fetch_channel_or_record_error(channel_id, config, report)
        if videos is None:
            continue

        latest = get_latest_video(videos)
        if latest is None:
            print(f"Channel {channel_id}: RSS feed currently contains 0 videos.")
            continue
        _print_video_preview(latest, config)

    return 1 if report.errors else 0


def _run_demo_latest(
    config: AppConfig,
    telegram_client: TelegramClient,
    report: RunReport,
) -> int:
    state = load_state(config.state_file)
    all_videos: list[Video] = []

    for channel_id in config.youtube_channel_ids:
        videos = _fetch_channel_or_record_error(channel_id, config, report)
        if videos is not None:
            all_videos.extend(videos)

    latest = get_latest_video(all_videos)
    if latest is None:
        if not report.errors:
            msg = "No videos found in configured YouTube RSS feed(s) to send for demo."
            logger.error(msg)
            report.errors.append(msg)
        return 1

    delivery_mode = telegram_client.send_video_notification(latest, config)
    if not _persist_delivered_video(
        state,
        latest,
        delivery_mode,
        config,
        report,
        force_record=False,
        history_label=f"{delivery_mode} (demo)",
    ):
        return 1
    logger.info(
        "Demo notification delivered via %s for latest video '%s' (%s).",
        delivery_mode,
        latest.title,
        latest.video_id,
    )
    return 1 if report.errors else 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    mode = _resolve_mode(args)

    require_telegram = mode in {"run", "dry-run", "test", "demo-latest"}
    require_youtube = mode in {"run", "dry-run", "preview-latest", "demo-latest", "init"}

    configure_logging("INFO")

    try:
        config = load_config(
            env_path=args.env_file,
            require_telegram=require_telegram,
            require_youtube=require_youtube,
            state_file=args.state_file,
            history_file=args.history_file,
        )
    except ConfigError as exc:
        logger.error("Configuration error:\n%s", exc)
        return 1

    configure_logging(
        config.log_level,
        secrets=[config.telegram_bot_token] if config.telegram_bot_token else None,
    )

    report = RunReport(mode=mode)
    telegram_client = (
        TelegramClient(
            bot_token=config.telegram_bot_token,
            chat_id=config.telegram_chat_id,
            timeout=config.request_timeout,
            max_retries=config.max_retries,
        )
        if require_telegram
        else None
    )

    try:
        if mode == "test":
            assert telegram_client is not None
            telegram_client.send_test_notification(config)
            logger.info("Test notification sent successfully to Telegram.")
            exit_code = 0
        elif mode == "preview-latest":
            exit_code = _run_preview_latest(config, report)
        elif mode == "init":
            exit_code = _run_init(config, report)
        elif mode == "dry-run":
            exit_code = _run_dry_run(config, report)
        elif mode == "demo-latest":
            assert telegram_client is not None
            exit_code = _run_demo_latest(config, telegram_client, report)
        else:
            assert telegram_client is not None
            exit_code = _run_monitoring(config, telegram_client, report)
    except (StateError, TelegramError, YouTubeFetchError) as exc:
        logger.error("Execution failed: %s", exc)
        report.errors.append(str(exc))
        exit_code = 1
    except KeyboardInterrupt:
        logger.warning("Execution interrupted by user. Exiting cleanly.")
        report.errors.append("Interrupted by user (KeyboardInterrupt).")
        exit_code = 130

    _write_github_summary(report)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
