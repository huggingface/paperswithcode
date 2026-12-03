import { useEffect, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { FeedFilter } from "@/components/FollowBubbles";
import { researchApi } from "@/lib/api/research";
import { paperFeedKeys, researchQueries } from "@/lib/api/queries";
import { readFollowingNewSince, recordFollowingVisit } from "@/lib/followingVisit";

// The most new papers the badge counts, all listed first on Following.
const NEW_COUNT_LIMIT = 100;

interface Options {
  userSubject: string | undefined;
  following: boolean;
  hasFeed: boolean;
  filter: FeedFilter & { topicOnly: boolean };
}

/**
 * The "New" badge on the following tab and the new papers Following lists first: papers added since
 * the visit before this one. It stays through the whole visit, across reloads and tab switches,
 * until Following is opened an hour later.
 */
export function useFollowingNewPapers({ userSubject, following, hasFeed, filter }: Options) {
  const signedIn = !!userSubject;
  const [followingSeen] = useState(() => readFollowingNewSince());
  useEffect(() => {
    if (signedIn && (following || hasFeed)) recordFollowingVisit(following);
  }, [signedIn, following, hasFeed]);
  const newCount = useQuery({
    ...researchQueries.followingNewCount(userSubject, followingSeen ?? ""),
    enabled: signedIn && hasFeed && !!followingSeen,
  });
  // Following lists the new papers first, newest first, then the rest by trending. Fetched alongside
  // the feed, all the badge can count, and kept across bubble changes so the list never blanks.
  const pinnedFilters = { ...filter, addedAfter: followingSeen ?? undefined };
  const pinnedNew = useQuery({
    queryKey: [...paperFeedKeys.following(userSubject), "new", pinnedFilters],
    queryFn: () => researchApi.following(0, pinnedFilters, NEW_COUNT_LIMIT),
    enabled: following && signedIn && !!followingSeen,
    staleTime: 5 * 60 * 1000,
    placeholderData: keepPreviousData,
  });
  return {
    // Counted from the previous visit, so the badge stays while Following is open.
    newPapers: newCount.data?.count ?? 0,
    // Read before this visit overwrites it, so Following can mark what arrived since.
    markNewAfter: following && followingSeen ? Date.parse(followingSeen) : NaN,
    pinnedNew,
  };
}
