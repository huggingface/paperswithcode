const MINUTE_MS = 60_000;
const HOUR_MS = 3_600_000;
const DAY_MS = 86_400_000;

/**
 * Compact "5m ago" / "3h ago" / "2d ago" label for a timestamp in the past.
 * Returns `null` once the timestamp is at least `maxDays` old, so callers can
 * fall back to an absolute date in their own format.
 */
export function relativeTimeAgo(date: Date, maxDays: number, justNow = "just now"): string | null {
  const diffMs = Date.now() - date.getTime();
  if (diffMs < MINUTE_MS) return justNow;
  if (diffMs < HOUR_MS) return `${Math.floor(diffMs / MINUTE_MS)}m ago`;
  if (diffMs < DAY_MS) return `${Math.floor(diffMs / HOUR_MS)}h ago`;
  const days = Math.floor(diffMs / DAY_MS);
  return days < maxDays ? `${days}d ago` : null;
}

/** Parses an API timestamp, returning `null` when it is not a valid date. */
export function parseTimestamp(value: string): Date | null {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}
