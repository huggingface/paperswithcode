import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { formatCronDate } from "@/lib/cronStatus";
import { parseTimestamp, relativeTimeAgo } from "@/lib/relativeTime";

const NOW = new Date("2026-12-01T12:00:00Z");
const ago = (ms: number) => new Date(NOW.getTime() - ms);

describe("relativeTimeAgo", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
  });
  afterEach(() => vi.useRealTimers());

  it("labels recent timestamps and gives up past the window", () => {
    expect(relativeTimeAgo(ago(30_000), 7)).toBe("just now");
    expect(relativeTimeAgo(ago(30_000), 7, "Just now")).toBe("Just now");
    expect(relativeTimeAgo(ago(5 * 60_000), 7)).toBe("5m ago");
    expect(relativeTimeAgo(ago(3 * 3_600_000), 7)).toBe("3h ago");
    expect(relativeTimeAgo(ago(6 * 86_400_000), 7)).toBe("6d ago");
    expect(relativeTimeAgo(ago(7 * 86_400_000), 7)).toBeNull();
  });

  it("keeps the CRON dashboard's labels", () => {
    expect(formatCronDate(null)).toBe("Never");
    expect(formatCronDate("not a date")).toBe("not a date");
    expect(formatCronDate(ago(10_000).toISOString())).toBe("Just now");
    expect(formatCronDate(ago(2 * 86_400_000).toISOString())).toBe("2d ago");
  });

  it("rejects invalid timestamps", () => {
    expect(parseTimestamp("nope")).toBeNull();
    expect(parseTimestamp(NOW.toISOString())?.getTime()).toBe(NOW.getTime());
  });
});
