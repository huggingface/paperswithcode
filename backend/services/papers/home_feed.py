from datetime import date, timedelta
from html import escape
from urllib.parse import urlencode

HOME_PAGE_SIZE = 30
HOME_WINDOW_DAYS = 6


def trending_preload(today: date) -> str:
    """Match the URL and credential mode of trendingFeed's first request."""
    query = urlencode(
        {
            "start_date": today - timedelta(days=HOME_WINDOW_DAYS),
            "end_date": today,
            "page": 1,
            "page_size": HOME_PAGE_SIZE,
            "include_resources": "true",
            "order_by": "trending",
            "order_dir": "desc",
            "latest_only": "true",
        }
    )
    return (
        '<link rel="preload" as="fetch" crossorigin="use-credentials" '
        f'href="/api/v1/papers/?{escape(query)}">'
    )
