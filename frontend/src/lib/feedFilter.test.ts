import { describe, expect, it } from "vitest";
import { feedFilterHref, isFiltering, NO_FEED_FILTER, readFeedFilter } from "./feedFilter";

describe("readFeedFilter", () => {
  it("reads unique topic ids and well-formed follow keys", () => {
    const params = new URLSearchParams("topic=3&topic=3&topic=x&follow=task:7&follow=bogus:1&follow=task:7");
    expect(readFeedFilter(params)).toEqual({ topicIds: [3], follows: ["task:7"] });
  });

  it("is empty without bubbles", () => {
    expect(isFiltering(readFeedFilter(new URLSearchParams("start_date=2026-01-01")))).toBe(false);
  });
});

describe("feedFilterHref", () => {
  it("replaces the selection and drops only=topic, keeping other parameters", () => {
    const params = new URLSearchParams("only=topic&topic=1&start_date=2026-01-01");
    expect(feedFilterHref(params, { topicIds: [2], follows: ["method:5"] }))
      .toBe("/following?start_date=2026-01-01&topic=2&follow=method%3A5");
    expect(feedFilterHref(params, NO_FEED_FILTER)).toBe("/following?start_date=2026-01-01");
  });
});
