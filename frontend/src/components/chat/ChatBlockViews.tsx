import React from "react";

import { ChatMarkdown, PaperCitation } from "@/components/chat/ChatMarkdown";
import { CheckIcon, Chevron, SearchIcon, Spinner } from "@/components/chat/icons";
import { authorsLine, excerpt, venueLine } from "@/components/chat/paperDisplay";
import type { AnswerBlock, ChatCitation, ChatPaperHit, ReasoningBlock, ToolBlock } from "@/lib/chat";

const Caret: React.FC = () => <span className="chat-caret" />;

/** "Thought for 12 seconds" when this tab timed the reasoning; history has no timing. */
const reasoningDoneLabel = ({ startedAt, endedAt }: ReasoningBlock): string => {
  if (startedAt === undefined || endedAt === undefined) return "Thought for a few seconds";
  const seconds = Math.max(1, Math.round((endedAt - startedAt) / 1_000));
  if (seconds < 60) return `Thought for ${seconds} second${seconds === 1 ? "" : "s"}`;
  const remainder = seconds % 60;
  return `Thought for ${Math.floor(seconds / 60)}m${remainder ? ` ${remainder}s` : ""}`;
};

export const ReasoningBlockView: React.FC<{
  block: ReasoningBlock;
  papers: Record<string, ChatPaperHit>;
  citations: Record<string, ChatCitation>;
  webCitations: Record<string, ChatCitation>;
  onToggle: () => void;
}> = ({ block, papers, citations, webCitations, onToggle }) => {
  if (block.active) {
    return (
      <div className="chat-reason-live">
        <div className="chat-reason-live-head">
          <Spinner /> <span>Thinking…</span>
        </div>
        {block.text.trim() && (
          <div className="chat-reason-live-body chat-answer chat-reason-markdown">
            <ChatMarkdown
              text={block.text}
              streaming
              papers={papers}
              citations={citations}
              webCitations={webCitations}
            />
            <Caret />
          </div>
        )}
      </div>
    );
  }
  // The provider often reasons without a summary; show only how long it took.
  if (!block.text.trim()) {
    return (
      <div className="chat-reason-done">
        <div
          className="chat-reason-done-head chat-reason-done-head-static"
          title="The model returned no reasoning summary for this step."
        >
          <CheckIcon />
          <span>{reasoningDoneLabel(block)}</span>
        </div>
      </div>
    );
  }
  return (
    <div className="chat-reason-done">
      <button
        type="button"
        className="chat-reason-done-head"
        onClick={onToggle}
        aria-expanded={block.open}
      >
        <CheckIcon />
        <span>{reasoningDoneLabel(block)}</span>
        <Chevron open={block.open} />
      </button>
      {block.open && (
        <div className="chat-reason-done-body chat-answer chat-reason-markdown">
          <ChatMarkdown
            text={block.text}
            papers={papers}
            citations={citations}
            webCitations={webCitations}
          />
        </div>
      )}
    </div>
  );
};

export const ToolBlockView: React.FC<{
  block: ToolBlock;
  papers: Record<string, ChatPaperHit>;
  onToggle: () => void;
}> = ({ block, papers, onToggle }) => {
  const running = block.status === "running";
  const streamingArguments = running && block.argumentState === "streaming";
  const generic = block.schema_version === 2 || Boolean(block.content);
  const failed = block.status === "error" || block.status === "denied";
  const query = typeof block.args.query === "string" ? block.args.query : "";
  const command = typeof block.args.command === "string"
    ? block.args.command
    : typeof block.args.file_path === "string"
      ? block.args.file_path
      : query;
  const argumentSummary = block.name.startsWith("pwc_")
    ? Object.entries(block.args)
      .filter(([, value]) => value !== null && value !== undefined && value !== "")
      .map(([key, value]) => `${key}=${typeof value === "string" ? value : JSON.stringify(value)}`)
      .join(" · ")
    : generic ? command : `("${query}")`;
  const output = block.content?.map((item) => item.text).join("") ?? "";
  const statusText = streamingArguments
    ? "streaming arguments…"
    : running
      ? "running…"
    : generic
      ? `${block.status} · ${block.took_ms ?? 0} ms`
      : `${block.hits} results · ${block.took_ms} ms`;
  return (
    <div className={`chat-tool${running ? " chat-tool-running" : ""}${failed ? " chat-tool-failed" : ""}`}>
      <button
        type="button"
        className="chat-tool-head"
        onClick={onToggle}
        aria-expanded={block.open}
      >
        <span className="chat-tool-head-left">
          {running ? <Spinner /> : <SearchIcon />}
          <code className="chat-tool-name">{block.name}</code>
          <span className="chat-tool-query" title={argumentSummary}>{argumentSummary}</span>
        </span>
        <span className="chat-tool-head-right">
          <span className="chat-tool-status">{statusText}</span>
          <Chevron open={block.open} />
        </span>
      </button>
      {block.open && (
        <div className="chat-tool-body">
          <div className="chat-tool-args">
            <span className="chat-tool-label">
              arguments{block.arguments_redacted ? " · redacted" : ""}
            </span>
            <pre>{block.argumentState === "streaming" && !block.arguments_redacted
              ? (block.argumentText || JSON.stringify(block.args, null, 2))
              : JSON.stringify(block.args, null, 2)}</pre>
          </div>
          {!running && generic ? (
            <>
              <div className="chat-tool-output-head">
                <span className="chat-tool-label">result</span>
                <button
                  type="button"
                  className="chat-tool-copy"
                  onClick={() => void navigator.clipboard.writeText(output)}
                >
                  Copy
                </button>
              </div>
              <pre className="chat-tool-output"><code>{output}</code></pre>
              {block.metadata?.output_truncated && (
                <div className="chat-tool-truncated">Output was truncated.</div>
              )}
            </>
          ) : !running ? (
            <>
              <div className="chat-tool-label chat-tool-results-label">
                returned {block.results?.length ?? 0} papers
              </div>
              <ol className="chat-tool-results">
                {block.results?.map((r) => (
                  <li key={r.route_id} className="chat-hit">
                    <div className="chat-hit-top">
                      <PaperCitation
                        routeId={r.route_id}
                        paper={papers[r.route_id]}
                        className="chat-hit-title"
                      >
                        {r.title}
                      </PaperCitation>
                    </div>
                    <div className="chat-hit-meta">
                      {[authorsLine(r.metadata), venueLine(r.metadata)]
                        .filter(Boolean)
                        .join(" · ")}
                    </div>
                    <div className="chat-hit-snippet">
                      {excerpt(r)}
                      {r.content_truncated && <span className="chat-hit-truncated"> (truncated)</span>}
                    </div>
                  </li>
                ))}
              </ol>
            </>
          ) : null}
        </div>
      )}
    </div>
  );
};

export const AnswerBlockView: React.FC<{
  block: AnswerBlock;
  papers: Record<string, ChatPaperHit>;
  citations: Record<string, ChatCitation>;
  webCitations: Record<string, ChatCitation>;
  streaming: boolean;
}> = ({ block, papers, citations, webCitations, streaming }) => (
  <div className="chat-answer">
    <ChatMarkdown text={block.text} streaming={streaming} papers={papers} citations={citations} webCitations={webCitations} />
    {streaming && Boolean(block.text.trim()) && <Caret />}
  </div>
);
