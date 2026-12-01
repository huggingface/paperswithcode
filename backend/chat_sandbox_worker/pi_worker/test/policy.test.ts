import assert from "node:assert/strict";
import test from "node:test";
import { canonicalJson, MCP_ONLY, PolicyController, REPEATED_FAILURE } from "../src/policy.js";

function policy(): PolicyController {
  return new PolicyController({
    maximumCalls: 3,
    maximumRounds: 2,
    maximumDirectSearches: 1,
    maximumWebSearches: 1,
    maximumResultBytes: 12,
    maximumTurnOutputBytes: 20,
    bashTimeoutSeconds: 5,
  });
}

test("enforces tool, path, search, timeout, and output bounds", () => {
  const value = policy();
  value.reset(true, "prompt");
  const bash: Record<string, unknown> = { command: "pwc search test", timeout: 99 };
  assert.equal(value.authorize("a", "bash", bash), undefined);
  assert.equal(bash.timeout, 5);
  assert.match(value.authorize("b", "bash", { command: "pwc search again" }) ?? "", /answer now/iu);
  value.finish("a", "\u001b[31mabcdefghijklmnop");
  assert.ok(value.outputBytes <= 20);

  const scoped = policy();
  scoped.reset(false);
  assert.match(scoped.authorize("r", "read", { path: "/etc/passwd" }) ?? "", /only access/iu);
  const noWeb = policy();
  noWeb.reset(false);
  assert.match(noWeb.authorize("w", "search_web", { query: "current papers" }) ?? "", /not available/iu);
  const noWrite = policy();
  noWrite.reset(false);
  assert.match(noWrite.authorize("x", "write", {}) ?? "", /not available/iu);
});

test("rejects reads of CLI skills that are already embedded in the system prompt", () => {
  for (const path of [
    "/opt/pwc/PWC_CLI_SKILL.md",
    "/opt/pwc/S2_CLI_SKILL.md",
    "/opt/pwc/HF_CLI_SKILL.md",
  ]) {
    const value = policy();
    value.reset(false, "prompt with embedded CLI skills");
    assert.match(
      value.authorize(`read-${path}`, "read", { path }) ?? "",
      /already included verbatim in your system prompt/iu,
    );
  }
});

test("counts s2 search against the shared catalog search limit", () => {
  const value = policy();
  value.reset(false);
  assert.equal(value.authorize("a", "bash", { command: "s2 search transformers" }), undefined);
  assert.match(
    value.authorize("b", "bash", { command: "pwc search transformers" }) ?? "",
    /answer now/iu,
  );
});

test("rejects invalid create_view JSON without consuming the diagram budget", () => {
  const value = new PolicyController({
    maximumCalls: 4,
    maximumRounds: 4,
    maximumDirectSearches: 1,
    maximumWebSearches: 1,
    maximumResultBytes: 1024,
    maximumTurnOutputBytes: 4096,
    bashTimeoutSeconds: 5,
    excalidrawEnabled: true,
  });
  value.reset(false);
  assert.match(
    value.authorize("bad", "create_view", {
      elements: '[{"type":"arrow","label":{"text":"draft tokens"}}},]',
    }) ?? "",
    /JSON array/u,
  );
  assert.equal(value.createViewCalls, 0);
  assert.equal(
    value.authorize("ok", "create_view", { elements: [{ type: "rectangle", id: "n1" }] }),
    undefined,
  );
  assert.equal(value.createViewCalls, 1);
});

test("requires a visible answer, including after tooling closes", () => {
  const value = policy();
  value.reset(false);
  assert.equal(value.needsFinalAnswer(), true);
  value.observeAnswer();
  assert.equal(value.needsFinalAnswer(), false);

  assert.equal(value.authorize("a", "bash", { command: "pwc search test" }), undefined);
  assert.match(value.authorize("b", "bash", { command: "pwc search again" }) ?? "", /answer now/iu);
  assert.equal(value.needsFinalAnswer(), true);
  value.observeAnswer();
  assert.equal(value.needsFinalAnswer(), false);
});

test("poster mode uses its separate bounded output budget", () => {
  const value = new PolicyController({
    maximumCalls: 3,
    maximumRounds: 2,
    maximumDirectSearches: 1,
    maximumWebSearches: 1,
    maximumResultBytes: 12,
    maximumTurnOutputBytes: 20,
    bashTimeoutSeconds: 5,
    posterlyMaximumResultBytes: 40,
    posterlyMaximumTurnOutputBytes: 64,
  });
  value.reset(false, "prompt", true);

  assert.equal(value.authorize("poster", "read", { path: "/opt/posterly/SKILL.md" }), undefined);
  const result = value.finish("poster", "x".repeat(36));

  assert.equal(result.content[0]?.text.length, 36);
  assert.equal(value.outputBytes, 36);
});

test("MCP research turns deny Bash and Read except approved guides", () => {
  const original = process.env.PWC_CHAT_PWC_MCP_ENABLED;
  process.env.PWC_CHAT_PWC_MCP_ENABLED = "true";
  const options = {
    maximumCalls: 8, maximumRounds: 8, maximumDirectSearches: 2, maximumWebSearches: 1,
    maximumResultBytes: 1024, maximumTurnOutputBytes: 4096, bashTimeoutSeconds: 5, catalogEnabled: true,
  };
  try {
    const value = new PolicyController(options);
    value.reset(false, "prompt");
    assert.equal(value.mcpOnlyResearch(), true);
    assert.equal(value.authorize("a", "bash", { command: "pwc search test" }), MCP_ONLY);
    assert.equal(value.authorize("b", "bash", { command: "s2 search test" }), MCP_ONLY);
    assert.equal(value.authorize("c", "read", { path: "/workspace/notes.md" }), MCP_ONLY);
    assert.equal(value.authorize("d", "read", { path: "/opt/pwc/POSTERLY_PUBLISH.md" }), undefined);
    assert.equal(value.authorize("e", "pwc_get_benchmark", { benchmark: "coco", max_parameters: "4B" }), undefined);
    assert.equal(value.authorize("f", "pwc_list_conferences", { year: 2025 }), undefined);
    assert.equal(value.searches, 0);
    assert.equal(value.calls, 3);

    const poster = new PolicyController(options);
    poster.reset(false, "prompt", true);
    assert.equal(poster.mcpOnlyResearch(), false);
    assert.equal(poster.authorize("p", "bash", { command: "ls /workspace" }), undefined);

    const legacy = new PolicyController({ ...options, catalogEnabled: false });
    legacy.reset(false, "prompt");
    assert.equal(legacy.mcpOnlyResearch(), false);
    assert.equal(legacy.authorize("l", "bash", { command: "pwc search x" }), undefined);
  } finally {
    if (original === undefined) delete process.env.PWC_CHAT_PWC_MCP_ENABLED;
    else process.env.PWC_CHAT_PWC_MCP_ENABLED = original;
  }
});


test("an identical catalog call that already failed is refused for the rest of the turn", () => {
  const original = process.env.PWC_CHAT_PWC_MCP_ENABLED;
  process.env.PWC_CHAT_PWC_MCP_ENABLED = "true";
  try {
    const value = new PolicyController({
      maximumCalls: 8, maximumRounds: 8, maximumDirectSearches: 2, maximumWebSearches: 1,
      maximumResultBytes: 1024, maximumTurnOutputBytes: 4096, bashTimeoutSeconds: 5, catalogEnabled: true,
    });
    value.reset(false, "prompt");
    assert.equal(value.authorize("a", "pwc_get_task", { task: "language-modelling" }), undefined);
    value.finish("a", "PwC MCP tool error: Task not found", true);
    assert.equal(value.authorize("b", "pwc_get_task", { task: "language-modelling" }), REPEATED_FAILURE);
    assert.equal(value.authorize("c", "pwc_get_task", { task: "language-modeling" }), undefined);
    value.finish("c", "ok");
    // Nested arguments participate in the fingerprint at every depth.
    assert.equal(value.authorize("n1", "pwc_get_benchmark", { benchmark: "mmlu", minimum_metrics: { Accuracy: 80 } }), undefined);
    value.finish("n1", "PwC MCP tool error: unknown metric", true);
    assert.equal(value.authorize("n2", "pwc_get_benchmark", { benchmark: "mmlu", minimum_metrics: { BLEU: 80 } }), undefined);
    assert.equal(value.authorize("n3", "pwc_get_benchmark", { minimum_metrics: { Accuracy: 80 }, benchmark: "mmlu" }), REPEATED_FAILURE);
    assert.equal(canonicalJson({ b: [ { z: 1, a: 2 } ], a: undefined }), '{"b":[{"a":2,"z":1}]}');
    assert.equal(value.authorize("d", "pwc_get_task", { task: "language-modeling" }), undefined);
    value.reset(false, "prompt");
    assert.equal(value.authorize("e", "pwc_get_task", { task: "language-modelling" }), undefined);
  } finally {
    if (original === undefined) delete process.env.PWC_CHAT_PWC_MCP_ENABLED;
    else process.env.PWC_CHAT_PWC_MCP_ENABLED = original;
  }
});
