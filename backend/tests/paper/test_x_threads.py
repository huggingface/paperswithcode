from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.models.database import PaperXThread
from backend.services.x_social import threads as x_thread_service
from backend.services.catalog_errors import CatalogValidationError
from backend.services.papers.association import PaperAssociationService
from backend.services.pending_edits.errors import PendingEditError
from backend.services.pending_edits.payloads import payload_is_noop, validate_payload
from backend.services.x_social.threads import (
    X_THREAD_FIELDS,
    fetch_x_post_preview,
    parse_x_post_id,
    preview_from_fxtwitter,
    preview_from_oembed,
    preview_from_syndication,
)

TEXT = (
    "Introducing RoboJEPA &amp; friends.\n\nCode: https://t.co/Dk9zq7zN1k "
    "https://t.co/HVb4W0Ahkg"
)
POST = {
    "__typename": "Tweet",
    "id_str": "2108983104178213096",
    "created_at": "2026-10-10T18:08:49.000Z",
    "favorite_count": 729,
    "conversation_count": 34,
    "display_text_range": [0, TEXT.index(" https://t.co/HVb")],
    "text": TEXT,
    "entities": {
        "urls": [
            {
                "url": "https://t.co/Dk9zq7zN1k",
                "expanded_url": "https://robojepa.github.io",
            }
        ]
    },
    "user": {
        "name": "Artem Zholus",
        "screen_name": "artemZholus",
        "profile_image_url_https": "https://pbs.twimg.com/profile_images/1/a_normal.jpg",
    },
    "mediaDetails": [
        {
            "type": "video",
            "media_url_https": "https://pbs.twimg.com/amplify_video_thumb/1/img/x.jpg",
            "video_info": {
                "variants": [
                    {
                        "content_type": "application/x-mpegURL",
                        "url": "https://video.twimg.com/1/pl/x.m3u8",
                    },
                    {
                        "bitrate": 2176000,
                        "content_type": "video/mp4",
                        "url": "https://video.twimg.com/1/vid/1280x720/x.mp4",
                    },
                    {
                        "bitrate": 832000,
                        "content_type": "video/mp4",
                        "url": "https://video.twimg.com/1/vid/640x360/x.mp4",
                    },
                    {
                        "bitrate": 256000,
                        "content_type": "video/mp4",
                        "url": "https://video.twimg.com/1/vid/480x270/x.mp4",
                    },
                ]
            },
        }
    ],
}


@pytest.mark.parametrize(
    "url",
    [
        "https://x.com/artemZholus/status/2108983104178213096",
        "https://twitter.com/artemZholus/status/2108983104178213096?s=20",
        "https://mobile.twitter.com/artemZholus/status/2108983104178213096/photo/1",
        "http://www.x.com/i/web/status/2108983104178213096",
        "  https://x.com/artemZholus/statuses/2108983104178213096#reply  ",
    ],
)
def test_parse_x_post_id_accepts_status_urls(url):
    assert parse_x_post_id(url) == "2108983104178213096"


@pytest.mark.parametrize(
    "url",
    [
        "https://x.com/artemZholus",
        "https://example.com/artemZholus/status/2108983104178213096",
        "https://x.com.evil.example/a/status/1",
        "2108983104178213096",
    ],
)
def test_parse_x_post_id_rejects_other_urls(url):
    with pytest.raises(CatalogValidationError):
        parse_x_post_id(url)


def test_preview_expands_links_and_drops_media_shortlink():
    preview = preview_from_syndication(POST)

    assert preview.url == "https://x.com/artemZholus/status/2108983104178213096"
    assert preview.text == (
        "Introducing RoboJEPA & friends.\n\nCode: https://robojepa.github.io"
    )
    assert preview.author_avatar_url.endswith("/a_bigger.jpg")
    assert preview.posted_at == datetime(2026, 10, 10, 18, 8, 49, tzinfo=UTC)
    assert (preview.like_count, preview.reply_count) == (729, 34)
    assert preview.media_type == "video"
    assert preview.video_url == "https://video.twimg.com/1/vid/640x360/x.mp4"


@pytest.mark.parametrize(
    ("media", "video_url"),
    [
        (
            {
                "type": "animated_gif",
                "media_url_https": "https://pbs.twimg.com/tweet_video_thumb/g.jpg",
                "video_info": {
                    "variants": [
                        {
                            "bitrate": 0,
                            "content_type": "video/mp4",
                            "url": "https://video.twimg.com/tweet_video/g.mp4",
                        }
                    ]
                },
            },
            "https://video.twimg.com/tweet_video/g.mp4",
        ),
        (
            {
                "type": "video",
                "media_url_https": "https://pbs.twimg.com/v.jpg",
                "video_info": {
                    "variants": [
                        {
                            "bitrate": 10368000,
                            "content_type": "video/mp4",
                            "url": "https://video.twimg.com/1080.mp4",
                        },
                        {
                            "bitrate": 2176000,
                            "content_type": "video/mp4",
                            "url": "https://video.twimg.com/720.mp4",
                        },
                    ]
                },
            },
            "https://video.twimg.com/720.mp4",
        ),
        ({"type": "photo", "media_url_https": "https://pbs.twimg.com/p.jpg"}, None),
    ],
)
def test_preview_picks_a_sidebar_sized_video(media, video_url):
    preview = preview_from_syndication(POST | {"mediaDetails": [media]})

    assert preview.video_url == video_url


def test_unavailable_post_is_rejected():
    with pytest.raises(CatalogValidationError, match="unavailable"):
        preview_from_syndication({"__typename": "TweetTombstone"})


OEMBED = {
    "author_name": "Artem Zholus",
    "author_url": "https://x.com/artemZholus",
    "html": (
        '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">'
        "Introducing RoboJEPA &amp; friends.<br><br>Code: "
        '<a href="https://t.co/Dk9zq7zN1k">https://t.co/Dk9zq7zN1k</a> '
        '<a href="https://t.co/HVb4W0Ahkg">pic.twitter.com/HVb4W0Ahkg</a></p>'
        "&mdash; Artem Zholus (@artemZholus) "
        '<a href="https://x.com/artemZholus/status/2108983104178213096">'
        "October 10, 2026</a></blockquote>"
    ),
}


def test_oembed_preview_reads_author_text_and_post_time():
    preview = preview_from_oembed("2108983104178213096", OEMBED)

    assert preview.url == "https://x.com/artemZholus/status/2108983104178213096"
    assert preview.author_name == "Artem Zholus"
    assert preview.author_handle == "artemZholus"
    assert (
        preview.text
        == "Introducing RoboJEPA & friends.\n\nCode: https://t.co/Dk9zq7zN1k"
    )
    assert preview.posted_at == datetime(2026, 10, 10, 18, 8, 49, 704000, tzinfo=UTC)
    assert preview.author_avatar_url is None
    assert preview.media_url is None
    assert preview.like_count is None


def test_oembed_preview_has_no_time_for_pre_snowflake_posts():
    assert preview_from_oembed("20", OEMBED).posted_at is None


def _response(status, body=None, content_type="application/json"):
    return SimpleNamespace(
        status_code=status,
        headers={"content-type": content_type},
        json=lambda: body,
    )


FX_URL = x_thread_service.FXTWITTER_URL.format(tweet_id="2108983104178213096")
FXTWITTER = {
    "code": 200,
    "message": "OK",
    "tweet": {
        "id": "2108983104178213096",
        "text": "Introducing RoboJEPA &amp; friends.\n\nCode: http://robojepa.github.io",
        "created_timestamp": 1791655729,
        "likes": 814,
        "replies": 39,
        "author": {
            "name": "Artem Zholus",
            "screen_name": "artemZholus",
            "avatar_url": "https://pbs.twimg.com/profile_images/1/a_200x200.jpg",
        },
        "media": {
            "all": [
                {
                    "type": "video",
                    "url": "https://video.twimg.com/1/vid/1920x1080/x.mp4",
                    "thumbnail_url": "https://pbs.twimg.com/amplify_video_thumb/1/img/x.jpg",
                    "variants": [
                        {
                            "bitrate": 0,
                            "content_type": "application/x-mpegURL",
                            "url": "https://video.twimg.com/1/pl/x.m3u8",
                        },
                        {
                            "bitrate": 832000,
                            "content_type": "video/mp4",
                            "url": "https://video.twimg.com/1/vid/640x360/x.mp4",
                        },
                        {
                            "bitrate": 2176000,
                            "content_type": "video/mp4",
                            "url": "https://video.twimg.com/1/vid/1280x720/x.mp4",
                        },
                    ],
                }
            ]
        },
    },
}


def test_fxtwitter_preview_has_avatar_media_and_counts():
    preview = preview_from_fxtwitter(FXTWITTER)

    assert preview.url == "https://x.com/artemZholus/status/2108983104178213096"
    assert preview.author_handle == "artemZholus"
    assert preview.author_avatar_url == (
        "https://pbs.twimg.com/profile_images/1/a_200x200.jpg"
    )
    assert preview.text == (
        "Introducing RoboJEPA & friends.\n\nCode: http://robojepa.github.io"
    )
    assert preview.posted_at == datetime(2026, 10, 10, 18, 8, 49, tzinfo=UTC)
    assert (preview.like_count, preview.reply_count) == (814, 39)
    assert preview.media_type == "video"
    assert preview.media_url == "https://pbs.twimg.com/amplify_video_thumb/1/img/x.jpg"
    assert preview.video_url == "https://video.twimg.com/1/vid/640x360/x.mp4"


def test_fxtwitter_photo_drops_size_query():
    media = {"type": "photo", "url": "https://pbs.twimg.com/media/p.jpg?name=orig"}
    payload = FXTWITTER | {"tweet": FXTWITTER["tweet"] | {"media": {"all": [media]}}}

    preview = preview_from_fxtwitter(payload)

    assert (preview.media_url, preview.media_type, preview.video_url) == (
        "https://pbs.twimg.com/media/p.jpg",
        "photo",
        None,
    )


def test_refused_syndication_falls_back_to_fxtwitter(monkeypatch):
    responses = {
        x_thread_service.SYNDICATION_URL: _response(403, {"error": "Forbidden."}),
        FX_URL: _response(200, FXTWITTER),
    }
    monkeypatch.setattr(x_thread_service.httpx, "get", lambda url, **_: responses[url])

    assert fetch_x_post_preview("2108983104178213096").like_count == 814


def test_unavailable_fxtwitter_falls_back_to_oembed(monkeypatch):
    responses = {
        x_thread_service.SYNDICATION_URL: _response(403, {"error": "Forbidden."}),
        FX_URL: _response(200, "<html>", content_type="text/html"),
        x_thread_service.OEMBED_URL: _response(200, OEMBED),
    }
    monkeypatch.setattr(x_thread_service.httpx, "get", lambda url, **_: responses[url])

    preview = fetch_x_post_preview("2108983104178213096")

    assert preview.author_handle == "artemZholus"


def test_syndication_preview_is_used_when_available(monkeypatch):
    get = Mock(return_value=_response(200, POST))
    monkeypatch.setattr(x_thread_service.httpx, "get", get)

    assert fetch_x_post_preview("2108983104178213096").like_count == 729
    assert get.call_count == 1


def test_missing_post_is_rejected_by_both_sources(monkeypatch):
    responses = {
        x_thread_service.SYNDICATION_URL: _response(403, {"error": "Forbidden."}),
        x_thread_service.FXTWITTER_URL.format(tweet_id="1"): _response(
            200, {"code": 404, "message": "NOT_FOUND"}
        ),
        x_thread_service.OEMBED_URL: _response(404, content_type="text/html"),
    }
    monkeypatch.setattr(x_thread_service.httpx, "get", lambda url, **_: responses[url])

    with pytest.raises(CatalogValidationError, match="not found"):
        fetch_x_post_preview("1")


def test_pending_edit_payload_validates_and_detects_noop():
    url = "https://x.com/artemZholus/status/2108983104178213096"
    assert validate_payload("x_threads", {"x_threads": [f" {url} "]}) == {
        "x_threads": [url]
    }
    with pytest.raises(PendingEditError):
        validate_payload("x_threads", {"x_threads": ["https://x.com/someone"]})
    assert payload_is_noop(
        "x_threads",
        {"x_threads": ["https://twitter.com/a/status/2108983104178213096"]},
        {"x_threads": [{"url": url}]},
    )


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *_args):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def delete(self):
        self.rows.clear()

    def __iter__(self):
        return iter(list(self.rows))


class _Session:
    def __init__(self, paper, threads):
        self.paper = paper
        self.threads = threads
        self.added = []

    def query(self, model):
        return _Query(self.threads if model is PaperXThread else [self.paper])

    def add(self, row):
        self.added.append(row)

    def flush(self):
        pass


def _row(tweet_id: str, **overrides) -> dict:
    return {
        field: overrides.get(field, f"{field}-{tweet_id}") for field in X_THREAD_FIELDS
    } | {"tweet_id": tweet_id}


def test_update_reuses_stored_previews_and_fetches_only_new_posts(monkeypatch):
    stored = SimpleNamespace(**_row("111", author_name="Stored"))
    db = _Session(SimpleNamespace(id=1), [stored])
    fetch = Mock(side_effect=lambda tweet_id: _row(tweet_id, author_name="Fresh"))
    monkeypatch.setattr(x_thread_service, "fetch_x_post_row", fetch)

    PaperAssociationService(db, Mock()).update_x_threads(
        1,
        [
            "https://x.com/b/status/222",
            "https://x.com/a/status/111",
            "https://twitter.com/b/status/222",
        ],
        commit=False,
    )

    fetch.assert_called_once_with("222")
    assert [(row.tweet_id, row.position, row.author_name) for row in db.added] == [
        ("222", 0, "Fresh"),
        ("111", 1, "Stored"),
    ]


def test_update_rejects_more_than_ten_threads(monkeypatch):
    db = _Session(SimpleNamespace(id=1), [])
    monkeypatch.setattr(x_thread_service, "fetch_x_post_row", Mock())

    with pytest.raises(CatalogValidationError, match="at most 10"):
        PaperAssociationService(db, Mock()).update_x_threads(
            1, [f"https://x.com/a/status/{i}" for i in range(11)], commit=False
        )
