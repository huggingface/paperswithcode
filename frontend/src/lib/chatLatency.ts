import {
  type ChatBrowserLatencyUpdate,
  type ChatMessage,
  reportChatLatency,
} from "./chat";

export type ChatTerminalClassification = NonNullable<
  ChatBrowserLatencyUpdate["terminal_classification"]
>;

type ReportLatency = (
  requestId: string,
  update: ChatBrowserLatencyUpdate,
) => void;

export class ChatLatencyTracker {
  private requestId?: string;
  private firstVisibleAt?: number;
  private streamStartReported = false;
  private firstVisibleReported = false;
  private terminalReported = false;
  private readonly semanticReported = new Set<"reasoning" | "tool" | "answer">();

  constructor(
    private readonly submittedAt: number,
    private readonly report: ReportLatency = reportChatLatency,
  ) {}

  recordStreamStart(requestId: string, now: number): void {
    this.requestId = requestId;
    if (!this.streamStartReported) {
      this.streamStartReported = true;
      this.send({
        submission_to_stream_start_ms: Math.max(0, now - this.submittedAt),
      });
    }
    this.reportFirstVisible();
  }

  recordFirstVisible(now: number): void {
    if (this.firstVisibleAt !== undefined) return;
    this.firstVisibleAt = now;
    this.reportFirstVisible();
  }

  recordSemantic(kind: "reasoning" | "tool" | "answer", now: number): void {
    if (this.semanticReported.has(kind)) return;
    this.semanticReported.add(kind);
    const elapsed = Math.max(0, now - this.submittedAt);
    this.send(kind === "reasoning"
      ? { submission_to_first_reasoning_delta_ms: elapsed }
      : kind === "tool"
        ? { submission_to_first_tool_call_ms: elapsed }
        : { submission_to_first_answer_delta_ms: elapsed });
  }

  recordTerminal(classification: ChatTerminalClassification): void {
    if (this.terminalReported) return;
    this.terminalReported = true;
    this.send({ terminal_classification: classification });
  }

  private reportFirstVisible(): void {
    if (
      !this.requestId
      || this.firstVisibleAt === undefined
      || this.firstVisibleReported
    ) return;
    this.firstVisibleReported = true;
    this.send({
      submission_to_first_visible_delta_ms: Math.max(
        0,
        this.firstVisibleAt - this.submittedAt,
      ),
    });
  }

  private send(update: ChatBrowserLatencyUpdate): void {
    if (this.requestId) this.report(this.requestId, update);
  }
}

/** The latency record of the run that is streaming; other runs are ignored. */
export class ChatRunLatency {
  private current: { controller: AbortController; tracker: ChatLatencyTracker } | null = null;

  begin(controller: AbortController) {
    this.current = { controller, tracker: new ChatLatencyTracker(performance.now()) };
  }

  /** Stop recording, or only if `controller`'s run is the one being recorded. */
  clear(controller?: AbortController) {
    if (!controller || this.current?.controller === controller) this.current = null;
  }

  recordStreamStart(controller: AbortController, requestId: string) {
    this.trackerOf(controller)?.recordStreamStart(requestId, performance.now());
  }

  recordTerminal(controller: AbortController, classification: ChatTerminalClassification) {
    this.trackerOf(controller)?.recordTerminal(classification);
  }

  /** Record what the latest rendered reply shows. */
  recordRendered(messages: ChatMessage[]) {
    const tracker = this.current?.tracker;
    if (!tracker) return;
    const assistant = messages.at(-1);
    if (assistant?.role !== "assistant") return;
    const blocks = assistant.blocks ?? [];
    const visible = blocks.some((block) => (
      block.kind === "tool"
      || (block.kind === "reasoning" && Boolean(block.text.trim()))
      || (block.kind === "answer" && Boolean(block.text.trim()))
    ));
    if (!visible) return;
    const renderedAt = performance.now();
    tracker.recordFirstVisible(renderedAt);
    for (const block of blocks) {
      if (block.kind === "reasoning" && block.text.trim()) {
        tracker.recordSemantic("reasoning", renderedAt);
      } else if (block.kind === "tool") {
        tracker.recordSemantic("tool", renderedAt);
      } else if (block.kind === "answer" && block.text.trim()) {
        tracker.recordSemantic("answer", renderedAt);
      }
    }
  }

  private trackerOf(controller: AbortController) {
    return this.current?.controller === controller ? this.current.tracker : null;
  }
}
