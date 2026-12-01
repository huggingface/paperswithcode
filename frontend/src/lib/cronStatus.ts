import type { CronJobHealth } from "@/lib/api/operations";
import { parseTimestamp, relativeTimeAgo } from "@/lib/relativeTime";

/** Visual severity shared by the admin dashboards' status chips and cards. */
export type Tone = CronJobHealth;

export const toneClass = (tone: Tone): string => `cron-status--${tone}`;

export const formatUsd = (usd: number): string => `$${usd.toFixed(2)}`;

export const formatMicroUsd = (microusd: number): string => formatUsd(microusd / 1_000_000);

export function formatCronDate(dateString: string | null): string {
  if (!dateString) return "Never";
  const date = parseTimestamp(dateString);
  if (!date) return dateString;
  return relativeTimeAgo(date, 7, "Just now") ?? date.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
