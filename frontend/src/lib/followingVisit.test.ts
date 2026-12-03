import { beforeEach, describe, expect, it } from "vitest";
import { readFollowingNewSince, recordFollowingVisit } from "./followingVisit";

const HOUR = 60 * 60 * 1000;
const start = Date.parse("2026-12-01T10:00:00Z");

describe("following visits", () => {
  beforeEach(() => localStorage.clear());

  it("has no new-since mark before the first visit", () => {
    expect(readFollowingNewSince(start)).toBeNull();
  });

  it("keeps the previous visit's start as the mark through the current visit", () => {
    recordFollowingVisit(true, start);
    expect(readFollowingNewSince(start + HOUR / 2)).toBeNull();
    expect(readFollowingNewSince(start + 2 * HOUR)).toBe(new Date(start).toISOString());

    recordFollowingVisit(true, start + 2 * HOUR);
    expect(readFollowingNewSince(start + 2 * HOUR + HOUR / 2)).toBe(new Date(start).toISOString());
  });

  it("does not start a new visit from the trending tab", () => {
    recordFollowingVisit(true, start);
    recordFollowingVisit(false, start + 2 * HOUR);
    expect(readFollowingNewSince(start + 2 * HOUR)).toBe(new Date(start).toISOString());
    expect(readFollowingNewSince(start + 2 * HOUR + 1)).toBe(new Date(start).toISOString());
  });
});
