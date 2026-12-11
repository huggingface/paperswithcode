/**
 * The assistant's reply: its ordered stream blocks (live or collapsed
 * reasoning, tool calls, MCP apps, poster artifacts, and the cited answer),
 * followed by its status, error, and feedback controls.
 */

import React from "react";

import { AssistantError, type HfBillingGuidance } from "@/components/chat/AssistantError";
import {
  AnswerBlockView,
  CodemodeBlockView,
  type NestedToolBlock,
  ReasoningBlockView,
  ToolBlockView,
} from "@/components/chat/ChatBlockViews";
import { CompactionStatus } from "@/components/chat/CompactionStatus";
import { FeedbackControls } from "@/components/chat/FeedbackControls";
import { McpAppFrame } from "@/components/chat/McpAppFrame";
import { PosterArtifact } from "@/components/chat/PosterArtifact";
import { CHAT_PROGRESS_LABELS } from "@/lib/chat";
import type { ChatBlock, ChatCitation, ChatMessage as ChatMessageType, ChatPaperHit } from "@/lib/chat";

const CODEMODE_TOOL = "codemode";

/** Group the calls each codemode script made under that script's block. */
function nestedToolCalls(blocks: ChatBlock[] | undefined): Map<string, NestedToolBlock[]> {
  const parents = new Set(
    (blocks ?? []).flatMap((block) => block.kind === "tool" && block.name === CODEMODE_TOOL ? [block.id] : []),
  );
  const nested = new Map<string, NestedToolBlock[]>();
  blocks?.forEach((block, index) => {
    if (block.kind !== "tool" || !block.parent_id || !parents.has(block.parent_id)) return;
    nested.set(block.parent_id, [...(nested.get(block.parent_id) ?? []), { block, index }]);
  });
  return nested;
}

const isWaitingForAssistant = (msg: ChatMessageType): boolean => {
  if (!msg.streaming) return false;
  const last = msg.blocks?.at(-1);
  if (!last) return true;
  if (last.kind === "reasoning") return !last.active;
  if (last.kind === "tool") return last.status !== "running";
  return false;
};

const citationMaps = (snapshot: ChatCitation[]) => ({
  citations: Object.fromEntries(
    snapshot
      .filter((citation) => (
        citation.kind === "catalog_paper"
        || citation.kind === "paper"
        || (!citation.kind && citation.route_id)
      ) && citation.route_id)
      .map((citation) => [citation.route_id as string, citation]),
  ),
  webCitations: Object.fromEntries(
    snapshot
      .filter((citation) => (
        citation.kind === "external_source"
        || citation.kind === "web"
      ) && citation.url)
      .map((citation) => [citation.url as string, citation]),
  ),
});

export const AssistantMessage: React.FC<{
  msg: ChatMessageType;
  papers: Record<string, ChatPaperHit>;
  onToggleBlock: (messageId: string, blockIndex: number) => void;
  onRetryCompaction?: () => void;
  onRetryWithLuna?: () => void;
  onArchiveOldChats?: () => void;
  onArchiveOldestChats?: () => void;
  archivePending?: "old" | "oldest" | null;
  hfBilling?: HfBillingGuidance | null;
  openRouterFallbackEnabled?: boolean;
  feedbackEnabled?: boolean;
}> = ({ msg, papers, onToggleBlock, onRetryCompaction, onRetryWithLuna, onArchiveOldChats, onArchiveOldestChats, archivePending = null, hfBilling = null, openRouterFallbackEnabled = false, feedbackEnabled = false }) => {
  const canRate = feedbackEnabled
    && !msg.streaming
    && !msg.error
    && Boolean(msg.blocks?.some((block) => block.kind === "answer" && block.text.trim()));

  const nestedCalls = nestedToolCalls(msg.blocks);
  const nestedIds = new Set([...nestedCalls.values()].flat().map(({ block }) => block.id));

  return (
  <div className="chat-msg chat-msg-assistant">
    <div className="chat-msg-blocks">
      {msg.blocks?.map((b, i) => {
        const key = `${msg.id}-${i}`;
        const { citations, webCitations } = citationMaps(
          "citations" in b && b.citations !== undefined
            ? b.citations
            : msg.citations ?? [],
        );
        if (b.kind === "reasoning") {
          return (
            <ReasoningBlockView
              key={key}
              block={b}
              papers={papers}
              citations={citations}
              webCitations={webCitations}
              onToggle={() => onToggleBlock(msg.id, i)}
            />
          );
        }
        if (b.kind === "tool" && nestedIds.has(b.id)) return null;
        if (b.kind === "tool" && b.name === CODEMODE_TOOL) {
          return (
            <CodemodeBlockView
              key={key}
              block={b}
              calls={nestedCalls.get(b.id) ?? []}
              papers={papers}
              onToggle={() => onToggleBlock(msg.id, i)}
              onToggleCall={(index) => onToggleBlock(msg.id, index)}
            />
          );
        }
        if (b.kind === "tool") {
          return (
            <ToolBlockView key={key} block={b} papers={papers} onToggle={() => onToggleBlock(msg.id, i)} />
          );
        }
        if (b.kind === "app") return <McpAppFrame key={b.instance_id || key} block={b} />;
        if (b.kind === "artifact") return <PosterArtifact key={b.publication_id || b.version_id || key} block={b} />;
        return (
          <AnswerBlockView
            key={key}
            block={b}
            papers={papers}
            citations={citations}
            webCitations={webCitations}
            streaming={Boolean(msg.streaming && i === (msg.blocks?.length ?? 0) - 1)}
          />
        );
      })}
      {msg.streaming && msg.compacting && <CompactionStatus />}
      {!msg.compacting && isWaitingForAssistant(msg) && (
        <div className="chat-waiting" role="status" aria-live="polite">
          <span className="chat-thinking">
            {(msg.blocks?.length ?? 0) === 0 ? (msg.progress ? CHAT_PROGRESS_LABELS[msg.progress] : "Thinking…") : "Thinking…"}
          </span>
        </div>
      )}
      {msg.error && <AssistantError
        msg={{ ...msg, error: msg.error }}
        onRetryCompaction={onRetryCompaction}
        onRetryWithLuna={onRetryWithLuna}
        onArchiveOldChats={onArchiveOldChats}
        onArchiveOldestChats={onArchiveOldestChats}
        archivePending={archivePending}
        hfBilling={hfBilling}
        openRouterFallbackEnabled={openRouterFallbackEnabled}
      />}
      {!msg.streaming && msg.finishReason && !["success", "scope_blocked"].includes(msg.finishReason) && (
        <div className="chat-finish-note">
          {["tool_limit", "max_turns"].includes(msg.finishReason)
            ? "The assistant stopped at the execution limit."
            : `The assistant stopped early (${msg.finishReason.replace(/_/g, " ")}).`}
        </div>
      )}
      {canRate && <FeedbackControls messageId={msg.id} />}
    </div>
  </div>
  );
};
