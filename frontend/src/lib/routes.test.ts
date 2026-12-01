import { describe, expect, it } from "vitest";

import { benchmarkPath, methodPath, taskPath } from "@/lib/routes";

describe("entity routes", () => {
  it("prefers the slug and falls back to the id", () => {
    expect(taskPath({ slug: "image-classification", id: 7 })).toBe("/tasks/image-classification");
    expect(taskPath({ slug: null, id: 7 })).toBe("/tasks/7");
    expect(methodPath("transformer")).toBe("/methods/transformer");
  });

  it("adds task and evaluation context to benchmark links", () => {
    expect(benchmarkPath({ slug: "imagenet", id: 1 })).toBe("/benchmark/imagenet");
    expect(benchmarkPath("imagenet", { task: "image-classification", eval: 42 })).toBe(
      "/benchmark/imagenet?task=image-classification&eval=42",
    );
    expect(benchmarkPath("imagenet", { task: null, eval: "abc" })).toBe("/benchmark/imagenet?eval=abc");
  });
});
