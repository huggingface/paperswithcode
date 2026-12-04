import { act, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ChatMessage } from "@/lib/chat";
import { ChatConversation } from "./ChatConversation";

vi.mock("./ChatUserMessage", () => ({
  UserMessage: ({ id, onResendDraft }: {
    id: string;
    onResendDraft: (draft: { text: string; paperMentions: [] }) => boolean;
  }) => <div data-message-id={id}>
    <button onClick={() => onResendDraft({ text: "Edited question", paperMentions: [] })}>Edit {id}</button>
  </div>,
}));

vi.mock("./ChatMessage", () => ({
  AssistantMessage: ({ onToggleBlock, onRetryCompaction, msg }: {
    onToggleBlock: (id: string, index: number) => void;
    msg: ChatMessage;
    onRetryCompaction?: () => void;
  }) => <div><button onClick={() => onToggleBlock(msg.id, 0)}>Toggle reasoning</button>
    {onRetryCompaction && <button onClick={onRetryCompaction}>Retry</button>}
  </div>,
}));

afterEach(() => vi.restoreAllMocks());

function setup(editAccepted = true, initialBusy = true) {
  let height = 1000;
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(() => height);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(400);
  // JSDOM has no layout; emulate the browser's clamped scroll position.
  const positions = new WeakMap<HTMLElement, number>();
  vi.spyOn(HTMLElement.prototype, "scrollTop", "get")
    .mockImplementation(function (this: HTMLElement) { return positions.get(this) ?? 0; });
  vi.spyOn(HTMLElement.prototype, "scrollTop", "set")
    .mockImplementation(function (this: HTMLElement, value: number) {
      positions.set(this, Math.max(0, Math.min(value, height - this.clientHeight)));
    });
  let messages: ChatMessage[] = [
    { id: "question", role: "user", text: "Question" },
    { id: "answer", role: "assistant", streaming: true },
  ];
  const props = {
    papers: {}, busy: true, paperMentionsEnabled: false, archivePending: null,
    openRouterFallbackEnabled: false, onToggleBlock: vi.fn(),
    onEditAndResend: vi.fn().mockReturnValue(editAccepted), onArchiveOld: vi.fn(), onArchiveOldest: vi.fn(),
  };
  // Message content offsets; viewport-relative tops follow the scroll position.
  // The opening question sits past the end so mount-time pinning acts like following.
  const offsets = new Map<string, number>([["question", 1000]]);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const offset = offsets.get(this.dataset.messageId ?? "");
    const scrollTop = document.querySelector<HTMLElement>(".chat-conversation")?.scrollTop ?? 0;
    const top = offset === undefined ? 0 : offset - scrollTop;
    return { top } as DOMRect;
  });
  const view = render(<ChatConversation {...props} busy={initialBusy} messages={messages} />);
  const scroller = view.container.querySelector<HTMLDivElement>(".chat-conversation")!;
  return {
    ...view, scroller,
    place(id: string, offset: number) {
      offsets.set(id, offset);
    },
    scrollTo(top: number) {
      scroller.scrollTop = top;
      fireEvent.scroll(scroller);
    },
    update(nextMessages = messages, busy = true) {
      height += 200;
      messages = [...nextMessages];
      view.rerender(<ChatConversation {...props} busy={busy} messages={messages} />);
    },
  };
}

describe("ChatConversation scrolling", () => {
  it("pins the question of a conversation that opens mid-stream", () => {
    const offsets = new Map([["question", 100]]);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      return { top: offsets.get(this.dataset.messageId ?? "") ?? 0 } as DOMRect;
    });
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(1000);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(400);
    const view = render(<ChatConversation
      messages={[{ id: "question", role: "user", text: "Question" }, { id: "answer", role: "assistant", streaming: true }]}
      papers={{}} busy paperMentionsEnabled={false} archivePending={null} openRouterFallbackEnabled={false}
      onToggleBlock={vi.fn()} onEditAndResend={vi.fn()} onArchiveOld={vi.fn()} onArchiveOldest={vi.fn()}
    />);
    expect(view.container.querySelector<HTMLDivElement>(".chat-conversation")!.scrollTop).toBe(76);
  });
  it("opens an idle conversation at the bottom", () => {
    const chat = setup(true, false);
    chat.place("question", 0);
    expect(chat.scroller.scrollTop).toBe(600);
    chat.update(undefined, false);
    expect(chat.scroller.scrollTop).toBe(800);
  });
  it("opens at the bottom and follows streamed content", () => {
    const chat = setup();
    expect(chat.scroller.scrollTop).toBe(600);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(800);
  });
  it("preserves the reader's position through streaming and completion", () => {
    const chat = setup();
    chat.scrollTo(200);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(200);
    chat.update([{ id: "question", role: "user" }, { id: "answer", role: "assistant", streaming: false }], false);
    expect(chat.scroller.scrollTop).toBe(200);
  });
  it.each([600, 599.5])("hides the button when the reader scrolls to the end at %s", (top) => {
    const chat = setup();
    chat.scrollTo(200);
    expect(chat.queryByRole("button", { name: "Jump to latest" })).not.toBeNull();
    chat.scrollTo(top);
    expect(chat.queryByRole("button", { name: "Jump to latest" })).toBeNull();
    // Reaching the end must not let a delayed scroll event override upward intent.
    chat.update();
    expect(chat.scroller.scrollTop).toBe(top);
    expect(chat.queryByRole("button", { name: "Jump to latest" })).not.toBeNull();
  });
  it("hides the button when a viewport resize reveals the end", () => {
    let onResize = () => {};
    vi.spyOn(window, "ResizeObserver").mockImplementation((callback) => {
      onResize = () => callback([], {} as ResizeObserver);
      return { observe: vi.fn(), unobserve: vi.fn(), disconnect: vi.fn() };
    });
    const chat = setup();
    chat.scrollTo(200);
    expect(chat.queryByRole("button", { name: "Jump to latest" })).not.toBeNull();
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(800);
    act(onResize);
    expect(chat.queryByRole("button", { name: "Jump to latest" })).toBeNull();
  });
  it("resumes following when the reader clicks the latest response button", () => {
    const chat = setup();
    chat.scrollTo(200);
    chat.update();
    chat.scrollTo(780);
    expect(chat.getByRole("button", { name: "Jump to latest" })).toBeTruthy();
    fireEvent.click(chat.getByRole("button", { name: "Jump to latest" }));
    expect(chat.queryByRole("button", { name: "Jump to latest" })).toBeNull();
    expect(document.activeElement).toBe(chat.scroller);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(1000);
  });
  it("preserves even a small upward scroll during streaming", () => {
    const chat = setup();
    chat.scrollTo(595);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(595);
  });
  it("pauses on upward wheel intent before a scroll event arrives", () => {
    const chat = setup();
    fireEvent.wheel(chat.scroller, { deltaY: -1 });
    // A queued programmatic scroll event at the bottom must not resume following.
    fireEvent.scroll(chat.scroller);
    expect(chat.queryByRole("button", { name: "Jump to latest" })).toBeNull();
    chat.update();
    expect(chat.scroller.scrollTop).toBe(600);
  });
  it("pauses on upward touch intent", () => {
    const chat = setup();
    fireEvent.touchStart(chat.scroller, { touches: [{ clientY: 100 }] });
    fireEvent.touchMove(chat.scroller, { touches: [{ clientY: 105 }] });
    chat.update();
    expect(chat.scroller.scrollTop).toBe(600);
  });
  it("pauses on keyboard navigation toward earlier messages", () => {
    const chat = setup();
    fireEvent.keyDown(chat.scroller, { key: "PageUp" });
    chat.update();
    expect(chat.scroller.scrollTop).toBe(600);
  });
  it("pins a newly submitted question near the top while its answer streams", () => {
    const chat = setup();
    chat.scrollTo(200);
    chat.place("next-question", 1000);
    const messages: ChatMessage[] = [
      { id: "question", role: "user" },
      { id: "answer", role: "assistant" },
      { id: "next-question", role: "user", text: "Next question" },
      { id: "next-answer", role: "assistant", streaming: true },
    ];
    // Too little answer yet: the question sits at the end of the conversation.
    chat.update(messages);
    expect(chat.scroller.scrollTop).toBe(800);
    chat.update(messages);
    expect(chat.scroller.scrollTop).toBe(976);
    // Once the question reaches the top, streaming no longer moves the view.
    chat.update(messages);
    expect(chat.scroller.scrollTop).toBe(976);
    expect(chat.getByRole("button", { name: "Jump to latest" })).toBeTruthy();
    fireEvent.click(chat.getByRole("button", { name: "Jump to latest" }));
    chat.update(messages);
    expect(chat.scroller.scrollTop).toBe(1400);
  });
  it.each([
    ["wheel down", (scroller: HTMLElement) => fireEvent.wheel(scroller, { deltaY: 1 })],
    ["touch", (scroller: HTMLElement) => {
      fireEvent.touchStart(scroller, { touches: [{ clientY: 100 }] });
      fireEvent.touchMove(scroller, { touches: [{ clientY: 95 }] });
    }],
    ["PageDown", (scroller: HTMLElement) => fireEvent.keyDown(scroller, { key: "PageDown" })],
  ])("releases a pinned question on %s intent", (_, intent) => {
    const chat = setup();
    chat.update(undefined, false);
    chat.place("question", 30);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(6);
    intent(chat.scroller);
    chat.scrollTo(300);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(300);
  });
  it("keeps a pinned question when a shrinking viewport clamps it to the end", () => {
    const chat = setup();
    chat.update(undefined, false);
    chat.place("question", 1000);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(976);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(500);
    chat.scrollTo(976);
    expect(chat.scroller.scrollTop).toBe(900);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(976);
  });
  it("preserves position when toggling reasoning and on subsequent updates", () => {
    const chat = setup();
    chat.scrollTo(200);
    fireEvent.click(chat.getByText("Toggle reasoning"));
    chat.update();
    expect(chat.scroller.scrollTop).toBe(200);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(200);
  });
  it("anchors an edited follow-up once, then lets the reader scroll freely", () => {
    const chat = setup();
    const messages: ChatMessage[] = [
      { id: "question", role: "user" },
      { id: "follow-up", role: "user" },
    ];
    chat.update(messages, false);
    chat.place("follow-up", 800);
    fireEvent.click(chat.getByText("Edit follow-up"));
    chat.update(messages);
    expect(chat.scroller.scrollTop).toBe(776);
    chat.scrollTo(200);
    chat.update(messages);
    expect(chat.scroller.scrollTop).toBe(200);
  });
  it("preserves position when completion replaces optimistic IDs with canonical IDs", () => {
    const chat = setup();
    chat.scrollTo(200);
    chat.update([
      { id: "saved-question", role: "user", text: "Question", revision: 1 },
      { id: "saved-answer", role: "assistant", streaming: false },
    ]);
    expect(chat.scroller.scrollTop).toBe(200);
    chat.update(undefined, false);
    expect(chat.scroller.scrollTop).toBe(200);
  });
  it("pins an accepted first-question edit even though its ID stays the same", () => {
    const chat = setup();
    chat.update(undefined, false);
    chat.scrollTo(200);
    chat.place("question", 30);
    fireEvent.click(chat.getByText("Edit question"));
    chat.update([
      { id: "question", role: "user", text: "Edited question", revision: 2 },
      { id: "replacement-answer", role: "assistant", streaming: true },
    ]);
    expect(chat.scroller.scrollTop).toBe(6);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(6);
  });
  it("does not resume following when a first-question edit is rejected", () => {
    const chat = setup(false);
    chat.update(undefined, false);
    chat.scrollTo(200);
    fireEvent.click(chat.getByText("Edit question"));
    chat.update(undefined, false);
    expect(chat.scroller.scrollTop).toBe(200);
  });
  it("pins the question when a composer retry starts with the same user count", () => {
    const chat = setup();
    chat.update(undefined, false);
    chat.scrollTo(200);
    chat.place("question", 30);
    chat.update([
      { id: "question", role: "user", text: "Retry question", revision: 2 },
      { id: "retry-answer", role: "assistant", streaming: true },
    ]);
    expect(chat.scroller.scrollTop).toBe(6);
    chat.scrollTo(200);
    chat.update();
    expect(chat.scroller.scrollTop).toBe(200);
  });
});


it("continues only the latest persisted turn without rewinding research", () => {
  const onEditAndResend = vi.fn(() => true);
  const onRetryFromProgress = vi.fn(() => true);
  const props = {
    papers: {}, busy: false, paperMentionsEnabled: false, archivePending: null,
    openRouterFallbackEnabled: false, onToggleBlock: vi.fn(), onEditAndResend, onRetryFromProgress,
    onArchiveOld: vi.fn(), onArchiveOldest: vi.fn(),
  };
  const user: ChatMessage = { id: "q", role: "user", text: "Keep the citations", paperMentions: [] };
  const assistant: ChatMessage = { id: "a", role: "assistant", errorCode: "context_too_large" };
  const view = render(<ChatConversation {...props} messages={[user, assistant]} />);
  expect(view.queryByText("Retry")).toBeNull();
  view.rerender(<ChatConversation {...props} messages={[{ ...user, revision: 1 }, assistant]} />);
  fireEvent.click(view.getByText("Retry"));
  expect(onRetryFromProgress).toHaveBeenCalledOnce();
  expect(onEditAndResend).not.toHaveBeenCalled();
  view.rerender(<ChatConversation {...props} busy messages={[{ ...user, revision: 1 }, assistant]} />);
  expect(view.queryByText("Retry")).toBeNull();
});

it("announces finished answers once, not while they stream", () => {
  const chat = setup(true, false);
  const status = chat.getByRole("status");
  expect(status.textContent).toBe("");
  const question: ChatMessage = { id: "question", role: "user", text: "Question" };
  chat.update([question, { id: "answer", role: "assistant", streaming: true }], true);
  expect(status.textContent).toBe("");
  chat.update([question, { id: "answer", role: "assistant" }], false);
  expect(status.textContent).toBe("Answer complete.");
  chat.update([question, { id: "next", role: "assistant", error: "boom" }], true);
  expect(status.textContent).toBe("");
  chat.update([question, { id: "next", role: "assistant", error: "boom" }], false);
  expect(status.textContent).toBe("The answer failed.");
});
