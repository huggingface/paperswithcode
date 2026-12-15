import type { LeaderboardRankSummary } from "@/lib/api/papers.types";

export type CopyableLeaderboardRank = LeaderboardRankSummary & {
  dataset_slug: string;
  task_slug: string;
};

export function copyableLeaderboardRanks(
  ranks: LeaderboardRankSummary[] | null | undefined,
): CopyableLeaderboardRank[] {
  return (ranks ?? []).filter(
    (rank): rank is CopyableLeaderboardRank => Boolean(rank.dataset_slug && rank.task_slug),
  );
}

export function leaderboardBadgeImagePath(paperId: string, rank: CopyableLeaderboardRank): string {
  const evaluationId = encodeURIComponent(rank.evaluation_id);
  return `/api/v1/papers/${encodeURIComponent(paperId)}/leaderboard-badge.svg?eval=${evaluationId}&live=1`;
}

export function leaderboardBadgeAlt(rank: CopyableLeaderboardRank): string {
  const placement = rank.best_rank === 1 ? "SOTA" : `#${rank.best_rank}`;
  return `Papers with Code: ${placement} on ${rank.dataset_name}`;
}

export function leaderboardBadgeMarkdown(
  paperId: string,
  ranks: CopyableLeaderboardRank[],
  siteOrigin = "https://paperswithcode.co",
): string {
  return ranks
    .map((rank) => {
      const evaluationId = encodeURIComponent(rank.evaluation_id);
      const badgeUrl = `${siteOrigin}${leaderboardBadgeImagePath(paperId, rank)}`;
      const badgeLinkUrl = `${siteOrigin}/api/v1/papers/${encodeURIComponent(paperId)}/leaderboard-badge-link?eval=${evaluationId}`;
      return `[![${leaderboardBadgeAlt(rank)}](${badgeUrl})](${badgeLinkUrl})`;
    })
    .join("\n");
}
