"""Tests for YouTube RSS fetching and Atom XML parsing."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from src.youtube import (
    Video,
    YouTubeFetchError,
    fetch_channel_videos,
    get_latest_video,
    parse_rss_feed,
)

SAMPLE_FEED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom">
  <id>yt:channel:UC_moondevs_test</id>
  <title>The Moon Devs</title>
  <author>
    <name>The Moon Devs</name>
  </author>
  <entry>
    <id>yt:video:vid_newer</id>
    <yt:videoId>vid_newer</yt:videoId>
    <yt:channelId>UC_moondevs_test</yt:channelId>
    <title>Newer Video &amp; Deep Dive &lt;AI&gt;</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=vid_newer"/>
    <author>
      <name>The Moon Devs</name>
    </author>
    <published>2026-12-16T14:30:00+00:00</published>
    <media:group>
      <media:thumbnail url="https://i.ytimg.com/vi/vid_newer/hqdefault.jpg" width="480" height="360"/>
      <media:description>Build &amp; ship &lt;fast&gt; automations.</media:description>
    </media:group>
  </entry>
  <entry>
    <id>yt:video:vid_older</id>
    <yt:videoId>vid_older</yt:videoId>
    <yt:channelId>UC_moondevs_test</yt:channelId>
    <title>Older Release</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=vid_older"/>
    <author>
      <name>The Moon Devs</name>
    </author>
    <published>2026-12-15T09:00:00+00:00</published>
    <media:group>
      <media:description>Earlier upload.</media:description>
    </media:group>
  </entry>
</feed>
"""


def test_parse_rss_feed_extracts_and_orders_chronologically() -> None:
    videos = parse_rss_feed(SAMPLE_FEED_XML, channel_id="UC_moondevs_test")

    assert [v.video_id for v in videos] == ["vid_older", "vid_newer"]
    older, newer = videos

    assert older.title == "Older Release"
    assert older.thumbnail_url is None
    assert older.published_display == "2026-12-15 09:00 UTC"

    assert newer.title == "Newer Video & Deep Dive <AI>"
    assert newer.channel_name == "The Moon Devs"
    assert newer.url == "https://www.youtube.com/watch?v=vid_newer"
    assert newer.thumbnail_url == "https://i.ytimg.com/vi/vid_newer/hqdefault.jpg"
    assert newer.description == "Build & ship <fast> automations."
    assert newer.published_display == "2026-12-16 14:30 UTC"


def test_get_latest_video_returns_newest() -> None:
    videos = parse_rss_feed(SAMPLE_FEED_XML, channel_id="UC_moondevs_test")
    latest = get_latest_video(videos)
    assert latest is not None
    assert latest.video_id == "vid_newer"
    assert get_latest_video([]) is None


def test_parse_empty_rss_feed_returns_empty_list() -> None:
    empty_feed = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Empty Channel</title>
    </feed>
    """
    assert parse_rss_feed(empty_feed, channel_id="UC_empty") == []


def test_parse_invalid_xml_raises_youtube_fetch_error() -> None:
    with pytest.raises(YouTubeFetchError, match="Failed to parse YouTube RSS XML"):
        parse_rss_feed("<feed><broken></feed>", channel_id="UC_bad")


def test_parse_rejects_entity_expansion_xxe() -> None:
    malicious_xml = """<?xml version="1.0"?>
    <!DOCTYPE lolz [
      <!ENTITY lol "lol">
      <!ENTITY lol2 "&lol;&lol;&lol;">
    ]>
    <feed xmlns="http://www.w3.org/2005/Atom"><title>&lol2;</title></feed>
    """
    with pytest.raises(YouTubeFetchError):
        parse_rss_feed(malicious_xml, channel_id="UC_xxe")


def test_parse_skips_entry_without_video_id() -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
          xmlns="http://www.w3.org/2005/Atom">
      <title>Channel</title>
      <entry>
        <title>Invalid Entry</title>
      </entry>
      <entry>
        <id>yt:video:fallback123</id>
        <title>Valid Fallback ID</title>
        <published>2026-12-16T10:00:00Z</published>
      </entry>
    </feed>
    """
    videos = parse_rss_feed(xml, channel_id="UC_test")
    assert len(videos) == 1
    assert videos[0].video_id == "fallback123"
    assert videos[0].url == "https://www.youtube.com/watch?v=fallback123"


def test_fetch_channel_videos_retries_transient_failures_with_backoff() -> None:
    ok_response = MagicMock()
    ok_response.status_code = 200
    ok_response.content = SAMPLE_FEED_XML.encode("utf-8")

    server_err_response = MagicMock()
    server_err_response.status_code = 503

    session = MagicMock(spec=requests.Session)
    session.get.side_effect = [
        requests.Timeout("timed out"),
        server_err_response,
        ok_response,
    ]
    sleeps: list[float] = []

    videos = fetch_channel_videos(
        "UC_moondevs_test",
        timeout=5.0,
        max_retries=3,
        session=session,
        sleep_fn=sleeps.append,
    )

    assert len(videos) == 2
    assert sleeps == [1.0, 2.0]


def test_fetch_channel_videos_404_fails_without_retrying() -> None:
    not_found = MagicMock()
    not_found.status_code = 404
    session = MagicMock(spec=requests.Session)
    session.get.return_value = not_found

    with pytest.raises(YouTubeFetchError, match="404"):
        fetch_channel_videos("UC_missing", session=session, max_retries=3)

    assert session.get.call_count == 1
