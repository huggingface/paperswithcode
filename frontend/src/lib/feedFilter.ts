import type { FeedFilter } from "@/components/FollowBubbles";
import { withSearch, withSearchParams } from "@/lib/searchParams";

export const NO_FEED_FILTER: FeedFilter = { topicIds: [], follows: [] };

const FOLLOW_KEY = /^(task|method|benchmark|author|organization):\d+$/;

/** The bubbles selected by each `?topic=<id>` and `?follow=<kind>:<id>`; the feed shows papers matching any. */
export function readFeedFilter(searchParams: URLSearchParams): FeedFilter {
  return {
    topicIds: [...new Set(searchParams.getAll("topic").map(Number).filter(Number.isInteger))],
    follows: [...new Set(searchParams.getAll("follow").filter((value) => FOLLOW_KEY.test(value)))],
  };
}

export const isFiltering = (filter: FeedFilter) => filter.topicIds.length > 0 || filter.follows.length > 0;

/** The Following feed showing `filter`, keeping the other query parameters. `?only=topic` (older links) is dropped. */
export function feedFilterHref(searchParams: URLSearchParams, filter: FeedFilter): string {
  const next = withSearchParams(searchParams, { only: null, topic: null, follow: null });
  filter.topicIds.forEach((id) => next.append("topic", String(id)));
  filter.follows.forEach((follow) => next.append("follow", follow));
  return withSearch("/following", next);
}
