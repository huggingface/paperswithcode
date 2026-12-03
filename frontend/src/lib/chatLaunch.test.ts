import { beforeEach, describe, expect, it } from "vitest";
import {
  CHAT_DRAFT_KEY,
  CHAT_MODEL_KEY,
  CHAT_AUTO_SEND_KEY,
  chatAuthorizationAttempted,
  clearQueuedChatLaunch,
  keepChatDraftForRetry,
  queueAuthorizedChatSend,
  queueChatLaunch,
  readQueuedChatLaunch,
  readStoredChatDraft,
} from "./chatLaunch";

describe("chat launch stash", () => {
  beforeEach(() => sessionStorage.clear());

  it("trims the prompt and shifts its mentions", () => {
    queueChatLaunch({ text: "  ask @paper ", paperMentions: [{ key: "m1", route_id: "2401.00001", title: "Paper", source: "arxiv" as const, start: 6, end: 12 }] }, "model-a");
    expect(readQueuedChatLaunch()).toEqual({
      draft: { text: "ask @paper", paperMentions: [{ key: "m1", route_id: "2401.00001", title: "Paper", source: "arxiv" as const, start: 4, end: 10 }] },
      model: "model-a",
    });
  });

  it("ignores blank prompts and keeps a draft without auto-send", () => {
    queueChatLaunch("   ");
    expect(sessionStorage.getItem(CHAT_DRAFT_KEY)).toBeNull();
    queueChatLaunch("later", undefined, { autoSend: false });
    expect(readQueuedChatLaunch()).toBeNull();
    expect(readStoredChatDraft()).toEqual({ draft: { text: "later", paperMentions: [] }, autoSend: false });
    expect(sessionStorage.getItem(CHAT_MODEL_KEY)).toBeNull();
  });

  it("still reads plain-text drafts stored by older releases", () => {
    sessionStorage.setItem(CHAT_DRAFT_KEY, " old prompt ");
    sessionStorage.setItem(CHAT_AUTO_SEND_KEY, "1");
    expect(readQueuedChatLaunch()?.draft.text).toBe("old prompt");
  });

  it("tracks an authorization attempt until retry or clear", () => {
    const draft = { text: "q", paperMentions: [] };
    queueAuthorizedChatSend(draft, "model-a");
    expect(chatAuthorizationAttempted()).toBe(true);
    expect(readQueuedChatLaunch()?.model).toBe("model-a");
    keepChatDraftForRetry(draft, "model-a");
    expect(chatAuthorizationAttempted()).toBe(false);
    expect(readStoredChatDraft()?.autoSend).toBe(false);
    clearQueuedChatLaunch();
    expect(readStoredChatDraft()).toBeNull();
    expect(sessionStorage.length).toBe(0);
  });
});
