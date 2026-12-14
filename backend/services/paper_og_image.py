"""Landscape Open Graph card for a paper page.

LinkedIn, X and Slack crop portrait share images, which cut the title off a
paper's first-page thumbnail. The card keeps the whole first page on the left
and sets the paper's title and authors beside it at 1200x630.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from backend.services.brand import (
    DOMAIN,
    LIGHT,
    draw_tracked,
    draw_wordmark,
    font,
    tracked_length,
    wrap_text,
)

OG_WIDTH = 1200
OG_HEIGHT = 630
OG_MIME = "image/jpeg"

_PAD = 40
_MAX_PAGE_WIDTH = 500
_GAP = 56
_RIGHT = 64
_TITLE_SIZES = (56, 50, 44, 40)
_TITLE_LINES = 5


def _page(thumbnail_path: Path) -> Image.Image:
    with Image.open(thumbnail_path) as source:
        page = ImageOps.exif_transpose(source).convert("RGB")
    page.thumbnail((_MAX_PAGE_WIDTH, OG_HEIGHT - 2 * _PAD), Image.Resampling.LANCZOS)
    return page


def _paste_page(canvas: Image.Image, page: Image.Image) -> int:
    x = _PAD
    y = (OG_HEIGHT - page.height) // 2
    shadow = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(shadow).rectangle(
        (x + 4, y + 8, x + page.width + 4, y + page.height + 8), fill=70
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(12))
    canvas.paste(Image.new("RGB", canvas.size, LIGHT.ink_faint), mask=shadow)
    canvas.paste(page, (x, y))
    ImageDraw.Draw(canvas).rectangle(
        (x - 1, y - 1, x + page.width, y + page.height), outline=LIGHT.hairline_strong
    )
    return x + page.width


def _authors_text(authors: tuple[str, ...]) -> str:
    if len(authors) <= 4:
        return ", ".join(authors)
    return f"{', '.join(authors[:4])} et al."


def _title_block(
    draw: ImageDraw.ImageDraw, title: str, width: int
) -> tuple[int, list[str]]:
    for size in _TITLE_SIZES[:-1]:
        title_font = font("serif", size, 500)
        lines = wrap_text(draw, title, title_font, width, _TITLE_LINES)
        words_fit = all(
            draw.textlength(word, font=title_font) <= width for word in title.split()
        )
        if len(lines) <= 3 and words_fit:
            return size, lines
    size = _TITLE_SIZES[-1]
    return size, wrap_text(draw, title, font("serif", size, 500), width, _TITLE_LINES)


@lru_cache(maxsize=64)
def _render(
    thumbnail_path: str,
    mtime_ns: int,
    title: str,
    authors: tuple[str, ...],
    eyebrow: str,
) -> bytes:
    canvas = Image.new("RGB", (OG_WIDTH, OG_HEIGHT), LIGHT.bg)
    page_right = _paste_page(canvas, _page(Path(thumbnail_path)))
    draw = ImageDraw.Draw(canvas)
    left = page_right + _GAP
    width = OG_WIDTH - _RIGHT - left

    y = 72
    if eyebrow:
        draw_tracked(
            draw,
            (left, y),
            eyebrow.upper(),
            font=font("mono", 18, 500),
            fill=LIGHT.ink_faint,
            tracking=0.12,
        )
        y += 44

    size, lines = _title_block(draw, title, width)
    title_font = font("serif", size, 500)
    for line in lines:
        draw.text((left, y), line, font=title_font, fill=LIGHT.ink)
        y += round(size * 1.15)

    if authors:
        authors_font = font("sans", 24)
        y += 18
        for line in wrap_text(draw, _authors_text(authors), authors_font, width, 2):
            draw.text((left, y), line, font=authors_font, fill=LIGHT.ink_soft)
            y += round(24 * 1.4)

    footer_y = OG_HEIGHT - 112
    draw.line((left, footer_y, OG_WIDTH - _RIGHT, footer_y), fill=LIGHT.hairline)
    draw_wordmark(draw, (left, footer_y + 32), 26, LIGHT)
    domain_font = font("mono", 18)
    domain_width = tracked_length(draw, DOMAIN, font=domain_font, tracking=0.02)
    if left + 300 + domain_width <= OG_WIDTH - _RIGHT:
        draw_tracked(
            draw,
            (OG_WIDTH - _RIGHT - domain_width, footer_y + 40),
            DOMAIN,
            font=domain_font,
            fill=LIGHT.ink_faint,
            tracking=0.02,
        )

    buffer = io.BytesIO()
    canvas.save(buffer, format="JPEG", quality=88, optimize=True, progressive=True)
    return buffer.getvalue()


def render_paper_og_image(
    thumbnail_path: Path, title: str, authors: list[str], eyebrow: str = ""
) -> bytes:
    """Return the 1200x630 JPEG card for a paper's on-disk thumbnail."""
    return _render(
        str(thumbnail_path),
        thumbnail_path.stat().st_mtime_ns,
        " ".join(title.split()),
        tuple(a for a in authors if a),
        eyebrow,
    )
