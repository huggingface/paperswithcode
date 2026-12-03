import { describe, expect, it } from "vitest";

import { withSearch, withSearchParams } from "@/lib/searchParams";

describe("withSearchParams", () => {
  it("sets non-empty values, removes the rest and keeps other keys", () => {
    const current = new URLSearchParams("a=1&b=2&c=3");
    const next = withSearchParams(current, { a: "x", b: null, c: "", d: "4" });
    expect(next.toString()).toBe("a=x&d=4");
    expect(current.toString()).toBe("a=1&b=2&c=3");
  });

  it("omits the question mark when there is no query", () => {
    expect(withSearch("/following", new URLSearchParams())).toBe("/following");
    expect(withSearch("/following", new URLSearchParams("topic=1"))).toBe("/following?topic=1");
  });
});
