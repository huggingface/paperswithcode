import type { PendingEditStatus } from "@/lib/pendingEdits";
import { parseTimestamp, relativeTimeAgo } from "@/lib/relativeTime";

export function initialsFor(username: string): string {
  return username.slice(0, 2).toUpperCase();
}

export function formatLabel(value: string): string {
  return value.replace(/_/g, " ");
}

export function formatRelativeTime(value: string | null | undefined): string {
  if (!value) return "unknown time";
  const date = parseTimestamp(value);
  if (!date) return value;
  return relativeTimeAgo(date, 14)
    ?? date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

export function statusClass(status: PendingEditStatus): string {
  if (status === "approved") return "approved";
  if (status === "rejected") return "rejected";
  return "pending";
}
