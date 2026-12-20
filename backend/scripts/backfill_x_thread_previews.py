"""Refresh `paper_x_threads` previews saved from X oEmbed without an avatar.

Report-only unless --apply. Each distinct post is re-previewed once; posts that
are unavailable or again previewed without an avatar are skipped. Paper links
and display order are kept.
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import asdict

from sqlalchemy import select, update

from backend.database.connection import get_database_session
from backend.models.database import PaperXThread
from backend.services.catalog_errors import CatalogValidationError
from backend.services.x_social.threads import fetch_x_post_preview

logger = logging.getLogger("backfill_x_thread_previews")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write previews")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    session = get_database_session()
    db = next(session)
    try:
        tweet_ids = db.scalars(
            select(PaperXThread.tweet_id)
            .where(PaperXThread.author_avatar_url.is_(None))
            .distinct()
        ).all()
        found = 0
        for tweet_id in tweet_ids:
            try:
                preview = asdict(fetch_x_post_preview(tweet_id))
            except CatalogValidationError as error:
                logger.info("skip %s: %s", tweet_id, error)
                continue
            if not preview["author_avatar_url"]:
                logger.info("skip %s: no full preview", tweet_id)
                continue
            found += 1
            logger.info("%s %s %s", tweet_id, preview["media_type"], preview["url"])
            if args.apply:
                db.execute(
                    update(PaperXThread)
                    .where(PaperXThread.tweet_id == tweet_id)
                    .values(**preview)
                )
                db.commit()
        logger.info(
            "%s previews for %d of %d posts",
            "Wrote" if args.apply else "Found",
            found,
            len(tweet_ids),
        )
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
