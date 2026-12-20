"""Parse X (formerly Twitter) post URLs and capture link previews.

Previews come from X's public embed syndication endpoint, the same source the
official embed widget uses, so no API credentials are needed. When syndication
refuses a request, the FxTwitter API supplies the same preview; when that is
unavailable too, X's oEmbed endpoint supplies the author and text and the post
time comes from the post ID. They are stored when a post is linked to a paper;
paper pages never call X.
"""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser

import httpx

from backend.services.catalog_errors import CatalogValidationError

MAX_X_THREADS_PER_PAPER = 10
SYNDICATION_URL = "https://cdn.syndication.twimg.com/tweet-result"
OEMBED_URL = "https://publish.x.com/oembed"
FXTWITTER_URL = "https://api.fxtwitter.com/status/{tweet_id}"
FXTWITTER_HEADERS = {"User-Agent": "paperswithcode-x-previews/1.0"}
SNOWFLAKE_EPOCH_MS = 1288834974657
FIRST_SNOWFLAKE_ID = 10**11

_POST_URL = re.compile(
    r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/"
    r"(?:(?P<handle>[A-Za-z0-9_]{1,15})|i/web|i)/status(?:es)?/(?P<id>\d{1,25})"
    r"(?:[/?#].*)?$"
)


@dataclass(frozen=True)
class XPostPreview:
    tweet_id: str
    url: str
    author_name: str
    author_handle: str
    author_avatar_url: str | None
    text: str
    posted_at: datetime | None
    like_count: int | None
    reply_count: int | None
    media_url: str | None
    media_type: str | None
    video_url: str | None
    fetched_at: datetime


X_THREAD_FIELDS = (
    "tweet_id",
    "url",
    "author_name",
    "author_handle",
    "author_avatar_url",
    "text",
    "posted_at",
    "like_count",
    "reply_count",
    "media_url",
    "media_type",
    "video_url",
    "fetched_at",
)


def parse_x_post_id(url: str) -> str:
    """Return the post ID of an x.com or twitter.com status URL."""
    match = _POST_URL.match((url or "").strip())
    if not match:
        raise CatalogValidationError(
            f"Not an X post URL: {url!r} (expected https://x.com/<user>/status/<id>)"
        )
    return match.group("id")


def _display_text(post: dict) -> str:
    text = post.get("text") or ""
    start, end = post.get("display_text_range") or (0, len(text))
    visible = text[start:end]
    for entity in (post.get("entities") or {}).get("urls", []):
        if entity.get("url") and entity.get("expanded_url"):
            visible = visible.replace(entity["url"], entity["expanded_url"])
    return html.unescape(visible).strip()


_MAX_PREVIEW_VIDEO_BITRATE = 1_000_000


def _video_url(media: dict) -> str | None:
    """Pick the best MP4 at or below the preview bitrate, else the smallest."""
    mp4s = sorted(
        (
            variant
            for variant in (media.get("video_info") or {}).get("variants", [])
            if variant.get("content_type") == "video/mp4" and variant.get("url")
        ),
        key=lambda variant: variant.get("bitrate") or 0,
    )
    if not mp4s:
        return None
    fitting = [
        variant
        for variant in mp4s
        if (variant.get("bitrate") or 0) <= _MAX_PREVIEW_VIDEO_BITRATE
    ]
    return (fitting[-1] if fitting else mp4s[0])["url"]


def _media(post: dict) -> tuple[str | None, str | None, str | None]:
    for media in post.get("mediaDetails") or []:
        if media.get("media_url_https"):
            if media.get("type") == "photo":
                return media["media_url_https"], "photo", None
            return media["media_url_https"], "video", _video_url(media)
    return None, None, None


def _posted_at(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def preview_from_syndication(post: dict) -> XPostPreview:
    """Normalize one syndication `tweet-result` payload."""
    if post.get("__typename") != "Tweet" or not post.get("user"):
        raise CatalogValidationError(
            "This X post is unavailable (deleted, protected, or age-restricted)"
        )
    user = post["user"]
    tweet_id = post["id_str"]
    avatar = user.get("profile_image_url_https")
    media_url, media_type, video_url = _media(post)
    return XPostPreview(
        tweet_id=tweet_id,
        url=f"https://x.com/{user['screen_name']}/status/{tweet_id}",
        author_name=user.get("name") or user["screen_name"],
        author_handle=user["screen_name"],
        author_avatar_url=avatar.replace("_normal.", "_bigger.") if avatar else None,
        text=_display_text(post),
        posted_at=_posted_at(post.get("created_at")),
        like_count=post.get("favorite_count"),
        reply_count=post.get("conversation_count"),
        media_url=media_url,
        media_type=media_type,
        video_url=video_url,
        fetched_at=datetime.now(UTC),
    )


def fetch_x_post_row(tweet_id: str) -> dict:
    """Fetch a public X post preview as a `paper_x_threads` row."""
    return asdict(fetch_x_post_preview(tweet_id))


class _OembedText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.depth = 0
        self.link: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "p" and self.depth == 0:
            self.depth = 1
        elif self.depth and tag == "br":
            self.parts.append("\n")
        elif self.depth and tag == "a":
            self.link = []

    def handle_endtag(self, tag):
        if tag == "p" and self.depth:
            self.depth = -1
        elif tag == "a" and self.link is not None:
            text = "".join(self.link)
            if not text.startswith(("pic.twitter.com/", "pic.x.com/")):
                self.parts.append(text)
            self.link = None

    def handle_data(self, data):
        if self.depth == 1:
            (self.link if self.link is not None else self.parts).append(data)


def _snowflake_time(tweet_id: str) -> datetime | None:
    if int(tweet_id) < FIRST_SNOWFLAKE_ID:
        return None
    milliseconds = (int(tweet_id) >> 22) + SNOWFLAKE_EPOCH_MS
    return datetime.fromtimestamp(milliseconds / 1000, UTC)


def _fxtwitter_media(tweet: dict) -> tuple[str | None, str | None, str | None]:
    for media in (tweet.get("media") or {}).get("all") or []:
        if media.get("type") == "photo" and media.get("url"):
            return media["url"].split("?")[0], "photo", None
        if media.get("thumbnail_url"):
            video = {"video_info": {"variants": media.get("variants") or []}}
            return media["thumbnail_url"], "video", _video_url(video)
    return None, None, None


def preview_from_fxtwitter(payload: dict) -> XPostPreview:
    """Normalize one FxTwitter `status` payload."""
    tweet = payload["tweet"]
    author = tweet["author"]
    media_url, media_type, video_url = _fxtwitter_media(tweet)
    timestamp = tweet.get("created_timestamp")
    return XPostPreview(
        tweet_id=tweet["id"],
        url=f"https://x.com/{author['screen_name']}/status/{tweet['id']}",
        author_name=author.get("name") or author["screen_name"],
        author_handle=author["screen_name"],
        author_avatar_url=author.get("avatar_url"),
        text=html.unescape(tweet.get("text") or "").strip(),
        posted_at=datetime.fromtimestamp(timestamp, UTC) if timestamp else None,
        like_count=tweet.get("likes"),
        reply_count=tweet.get("replies"),
        media_url=media_url,
        media_type=media_type,
        video_url=video_url,
        fetched_at=datetime.now(UTC),
    )


def preview_from_oembed(tweet_id: str, embed: dict) -> XPostPreview:
    """Normalize an oEmbed payload, which has no avatar, media, or counts."""
    handle = embed["author_url"].rstrip("/").rsplit("/", 1)[-1]
    parser = _OembedText()
    parser.feed(embed.get("html") or "")
    return XPostPreview(
        tweet_id=tweet_id,
        url=f"https://x.com/{handle}/status/{tweet_id}",
        author_name=embed.get("author_name") or handle,
        author_handle=handle,
        author_avatar_url=None,
        text="".join(parser.parts).strip(),
        posted_at=_snowflake_time(tweet_id),
        like_count=None,
        reply_count=None,
        media_url=None,
        media_type=None,
        video_url=None,
        fetched_at=datetime.now(UTC),
    )


def _get(url: str, params: dict, tweet_id: str) -> httpx.Response:
    try:
        return httpx.get(url, params=params, timeout=10, follow_redirects=True)
    except httpx.HTTPError as error:
        raise CatalogValidationError(
            f"Could not reach X to preview post {tweet_id}: {error}"
        ) from error


def _is_json(response: httpx.Response) -> bool:
    return response.headers.get("content-type", "").startswith("application/json")


def fetch_x_post_preview(tweet_id: str) -> XPostPreview:
    """Fetch a public X post preview, raising a validation error if unavailable."""
    response = _get(
        SYNDICATION_URL, {"id": tweet_id, "lang": "en", "token": "a"}, tweet_id
    )
    if response.status_code == 200 and _is_json(response):
        return preview_from_syndication(response.json())
    if response.status_code == 404:
        raise CatalogValidationError(f"X post {tweet_id} was not found")
    return fetch_x_post_fxtwitter(tweet_id) or fetch_x_post_oembed(tweet_id)


def fetch_x_post_fxtwitter(tweet_id: str) -> XPostPreview | None:
    """Fetch a full preview from FxTwitter, or None when it cannot serve one."""
    try:
        response = httpx.get(
            FXTWITTER_URL.format(tweet_id=tweet_id),
            headers=FXTWITTER_HEADERS,
            timeout=10,
            follow_redirects=True,
        )
    except httpx.HTTPError:
        return None
    if response.status_code != 200 or not _is_json(response):
        return None
    payload = response.json()
    if payload.get("code") != 200 or not payload.get("tweet"):
        return None
    return preview_from_fxtwitter(payload)


def fetch_x_post_oembed(tweet_id: str) -> XPostPreview:
    """Fetch the oEmbed preview of a public X post."""
    response = _get(
        OEMBED_URL,
        {"url": f"https://x.com/i/status/{tweet_id}", "omit_script": "1"},
        tweet_id,
    )
    if response.status_code == 404 or (
        response.status_code == 200 and not _is_json(response)
    ):
        raise CatalogValidationError(f"X post {tweet_id} was not found")
    if response.status_code != 200:
        raise CatalogValidationError(
            f"X returned HTTP {response.status_code} for post {tweet_id}"
        )
    return preview_from_oembed(tweet_id, response.json())
