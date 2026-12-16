"""YouTube RSS feed fetching and Atom XML parsing."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import time
from typing import Callable
from xml.etree import ElementTree as StdET

from defusedxml import DefusedXmlException
import defusedxml.ElementTree as SafeET
import requests

logger = logging.getLogger(__name__)

YOUTUBE_RSS_URL_TEMPLATE = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_ATOM_NS = "http://www.w3.org/2005/Atom"
_YT_NS = "http://www.youtube.com/xml/schemas/2015"
_MEDIA_NS = "http://search.yahoo.com/mrss/"
_NS = {
    "atom": _ATOM_NS,
    "yt": _YT_NS,
    "media": _MEDIA_NS,
}


class YouTubeFetchError(Exception):
    """Raised when a YouTube RSS feed cannot be fetched or parsed."""


@dataclass(frozen=True)
class Video:
    """Structured metadata for a single YouTube upload."""

    video_id: str
    title: str
    channel_id: str
    channel_name: str
    published_at: str
    url: str
    thumbnail_url: str | None = None
    description: str = ""

    @property
    def published_display(self) -> str:
        """Return a human-readable UTC timestamp for Telegram notifications."""
        if not self.published_at:
            return "Unknown"
        parsed = _parse_iso_datetime(self.published_at)
        if parsed is None:
            return self.published_at
        return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    @property
    def sort_timestamp(self) -> float:
        """Return epoch timestamp for chronological ordering (0.0 if unparseable)."""
        parsed = _parse_iso_datetime(self.published_at)
        return parsed.timestamp() if parsed is not None else 0.0


def _parse_iso_datetime(raw: str) -> datetime | None:
    if not raw:
        return None
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _get_text(element: StdET.Element | None, path: str) -> str:
    if element is None:
        return ""
    found = element.find(path, _NS)
    if found is None or found.text is None:
        return ""
    return found.text.strip()


def _extract_video_url(entry: StdET.Element, video_id: str) -> str:
    for link in entry.findall("atom:link", _NS):
        if link.attrib.get("rel", "alternate") == "alternate":
            href = link.attrib.get("href", "").strip()
            if href:
                return href
    for link in entry.findall("atom:link", _NS):
        href = link.attrib.get("href", "").strip()
        if href:
            return href
    return f"https://www.youtube.com/watch?v={video_id}"


def _extract_thumbnail_url(entry: StdET.Element) -> str | None:
    thumbnail = entry.find("media:group/media:thumbnail", _NS)
    if thumbnail is None:
        thumbnail = entry.find("media:thumbnail", _NS)
    if thumbnail is None:
        return None
    url = thumbnail.attrib.get("url", "").strip()
    return url or None


def parse_rss_feed(xml_content: str | bytes, channel_id: str) -> list[Video]:
    """Parse a YouTube Atom RSS XML payload into chronologically ordered Video objects."""
    if not xml_content or (isinstance(xml_content, str) and not xml_content.strip()):
        raise YouTubeFetchError(
            f"Received empty response body from YouTube RSS feed for channel '{channel_id}'."
        )

    try:
        root = SafeET.fromstring(xml_content)
    except (StdET.ParseError, DefusedXmlException) as exc:
        raise YouTubeFetchError(
            f"Failed to parse YouTube RSS XML for channel '{channel_id}': {exc}"
        ) from exc

    if not root.tag.endswith("feed"):
        raise YouTubeFetchError(
            f"Unexpected XML root tag '{root.tag}' in YouTube RSS feed for channel '{channel_id}'."
        )

    feed_channel_name = (
        _get_text(root, "atom:author/atom:name")
        or _get_text(root, "atom:title")
        or channel_id
    )

    entries = root.findall("atom:entry", _NS)
    if not entries:
        logger.info("YouTube RSS feed for channel %s contains 0 entries.", channel_id)
        return []

    parsed_videos: list[tuple[int, Video]] = []
    total_entries = len(entries)

    for index, entry in enumerate(entries):
        video_id = _get_text(entry, "yt:videoId")
        if not video_id:
            raw_id = _get_text(entry, "atom:id")
            if raw_id.startswith("yt:video:"):
                video_id = raw_id.split("yt:video:", 1)[1].strip()
        if not video_id:
            logger.warning(
                "Skipping RSS entry %d in channel %s: missing <yt:videoId>.",
                index,
                channel_id,
            )
            continue

        title = _get_text(entry, "atom:title") or "Untitled Video"
        entry_channel_id = _get_text(entry, "yt:channelId") or channel_id
        channel_name = _get_text(entry, "atom:author/atom:name") or feed_channel_name
        published_at = _get_text(entry, "atom:published") or _get_text(entry, "atom:updated")
        url = _extract_video_url(entry, video_id)
        thumbnail_url = _extract_thumbnail_url(entry)
        description = _get_text(entry, "media:group/media:description")

        video = Video(
            video_id=video_id,
            title=title,
            channel_id=entry_channel_id,
            channel_name=channel_name,
            published_at=published_at,
            url=url,
            thumbnail_url=thumbnail_url,
            description=description,
        )
        # Preserve reversed feed position as tie-breaker so older uploads precede newer ones.
        parsed_videos.append((total_entries - index, video))

    parsed_videos.sort(key=lambda item: (item[1].sort_timestamp, item[0]))
    return [item[1] for item in parsed_videos]


def get_latest_video(videos: list[Video]) -> Video | None:
    """Return the newest video from a parsed list of videos, or None if empty."""
    if not videos:
        return None
    return max(
        enumerate(videos),
        key=lambda pair: (pair[1].sort_timestamp, pair[0]),
    )[1]


def fetch_channel_videos(
    channel_id: str,
    *,
    timeout: float = 15.0,
    max_retries: int = 3,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[Video]:
    """Fetch and parse recent uploads from a YouTube channel RSS feed with retries."""
    url = YOUTUBE_RSS_URL_TEMPLATE.format(channel_id=channel_id)
    headers = {"User-Agent": "MoonRelease/1.0 (+https://github.com)"}
    session_ctx = nullcontext(session) if session is not None else requests.Session()

    last_error: str = "Unknown error"
    with session_ctx as http:
        for attempt in range(1, max_retries + 1):
            try:
                response = http.get(url, timeout=timeout, headers=headers)
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_error = str(exc)
                logger.warning(
                    "YouTube RSS request failed for channel %s (attempt %d/%d): %s",
                    channel_id,
                    attempt,
                    max_retries,
                    exc,
                )
            except requests.RequestException as exc:
                raise YouTubeFetchError(
                    f"YouTube RSS request error for channel '{channel_id}': {exc}"
                ) from exc
            else:
                if response.status_code == 200:
                    return parse_rss_feed(response.content, channel_id=channel_id)

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = f"HTTP {response.status_code}"
                    logger.warning(
                        "YouTube RSS returned %s for channel %s (attempt %d/%d).",
                        response.status_code,
                        channel_id,
                        attempt,
                        max_retries,
                    )
                elif response.status_code == 404:
                    raise YouTubeFetchError(
                        f"YouTube channel '{channel_id}' was not found (HTTP 404). "
                        "Verify YOUTUBE_CHANNEL_ID is a valid channel ID starting with 'UC'."
                    )
                else:
                    raise YouTubeFetchError(
                        f"YouTube RSS returned unexpected HTTP {response.status_code} "
                        f"for channel '{channel_id}'."
                    )

            if attempt < max_retries:
                delay = float(2 ** (attempt - 1))
                sleep_fn(delay)

    raise YouTubeFetchError(
        f"Failed to fetch YouTube RSS feed for channel '{channel_id}' "
        f"after {max_retries} attempt(s): {last_error}"
    )
