import React from "react";
import { Check, Copy, FileText, Pencil } from "lucide-react";

import { UserEditor } from "@/components/chat/ChatUserEditor";
import { PaperSelectionCard } from "@/components/chat/PaperSelectionCard";
import { PaperPreviewLink } from "@/components/paper-preview/PaperPreviewLink";
import { useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import { formatFileSize } from "@/lib/chat";
import type { ChatDraft, ChatUploadedFile, PaperMentionDraft, PaperSelectionDraft } from "@/lib/chat";

const selectDoubleClickedWord = (event: React.MouseEvent<HTMLDivElement>) => {
  const element = event.currentTarget;
  const document = element.ownerDocument;
  const point = document.caretPositionFromPoint?.(event.clientX, event.clientY);
  const fallbackRange = point
    ? null
    : document.caretRangeFromPoint?.(event.clientX, event.clientY);
  const node = point?.offsetNode ?? fallbackRange?.startContainer;
  const rawOffset = point?.offset ?? fallbackRange?.startOffset;
  if (!(node instanceof Text) || rawOffset === undefined || !element.contains(node)) return;

  const text = node.data;
  const wordCharacter = /[\p{L}\p{M}\p{N}_'-]/u;
  let start = Math.min(rawOffset, text.length);
  let end = start;
  while (start > 0 && wordCharacter.test(text[start - 1])) start -= 1;
  while (end < text.length && wordCharacter.test(text[end])) end += 1;
  if (start === end) return;

  const selection = document.getSelection();
  if (!selection) return;
  const range = document.createRange();
  range.setStart(node, start);
  range.setEnd(node, end);
  selection.removeAllRanges();
  selection.addRange(range);
};

const URL_PATTERN = /\bhttps?:\/\/[^\s<>"]+/gi;
// Sentence punctuation that usually ends a sentence rather than the URL.
const URL_TRAILING_PUNCTUATION = /[.,;:!?'"\]}>*_]+$/;

const trimUrl = (url: string) => {
  let trimmed = url.replace(URL_TRAILING_PUNCTUATION, "");
  // Keep a closing parenthesis only when the URL itself opened one.
  while (trimmed.endsWith(")") && trimmed.split("(").length < trimmed.split(")").length) {
    trimmed = trimmed.slice(0, -1).replace(URL_TRAILING_PUNCTUATION, "");
  }
  return trimmed;
};

const linkifyText = (text: string, keyPrefix: string): React.ReactNode[] => {
  const pieces: React.ReactNode[] = [];
  let cursor = 0;
  for (const match of text.matchAll(URL_PATTERN)) {
    const url = trimUrl(match[0]);
    if (url.endsWith("://")) continue;
    pieces.push(text.slice(cursor, match.index));
    pieces.push(
      <a className="chat-user-link" href={url} target="_blank" rel="noopener noreferrer" key={`${keyPrefix}-${match.index}`}>
        {url}
      </a>,
    );
    cursor = match.index + url.length;
  }
  pieces.push(text.slice(cursor));
  return pieces;
};

const InlinePaperMentions: React.FC<{
  text: string;
  mentions: PaperMentionDraft[];
}> = ({ text, mentions }) => {
  const pieces: React.ReactNode[] = [];
  let cursor = 0;
  for (const mention of [...mentions].sort((a, b) => a.start - b.start)) {
    const marker = text.slice(mention.start, mention.end);
    if (
      mention.start < cursor
      || mention.end > text.length
      || (marker !== mention.title && marker !== `@${mention.title}`)
    ) continue;
    pieces.push(...linkifyText(text.slice(cursor, mention.start), `text-${cursor}`));
    pieces.push(
      <span className="chat-inline-paper-mention" key={mention.key}>
        <FileText size={13} aria-hidden="true" />
        <PaperPreviewLink routeId={mention.route_id} className="chat-inline-paper-link">
          {marker.startsWith("@") ? marker.slice(1) : marker}
        </PaperPreviewLink>
      </span>,
    );
    cursor = mention.end;
  }
  pieces.push(...linkifyText(text.slice(cursor), `text-${cursor}`));
  return <>{pieces}</>;
};

export const UserMessage: React.FC<{
  id?: string;
  text: string;
  paperMentions?: PaperMentionDraft[];
  paperSelection?: PaperSelectionDraft;
  attachedFiles?: ChatUploadedFile[];
  paperMentionsEnabled?: boolean;
  isInitial?: boolean;
  editingAllowed?: boolean;
  editing?: boolean;
  editNotice?: string;
  onEdit?: () => void;
  onCancel?: () => void;
  onResend?: (text: string) => boolean;
  onResendDraft?: (draft: ChatDraft) => boolean;
}> = ({
  id,
  text,
  paperMentions = [],
  paperSelection,
  attachedFiles = [],
  paperMentionsEnabled = false,
  editingAllowed = false,
  editing = false,
  editNotice,
  onEdit,
  onCancel,
  onResend,
  onResendDraft,
}) => {
  const { copied, copy } = useCopyToClipboard(1_500);

  if (editing) {
    return <UserEditor id={id} text={text} paperMentions={paperMentions} paperSelection={paperSelection} paperMentionsEnabled={paperMentionsEnabled} editNotice={editNotice} onCancel={onCancel} onResend={onResend} onResendDraft={onResendDraft} />;
  }

  return (
    <div className="chat-msg chat-msg-user" data-message-id={id}>
      <div className="chat-user-message-wrap">
        {paperSelection && <PaperSelectionCard selection={paperSelection} />}
        {attachedFiles.length > 0 && (
          <ul className="chat-message-files" aria-label="Attached files">
            {attachedFiles.map((file) => (
              <li key={file.id} className="chat-file-chip">
                <span className="chat-file-chip-name" title={file.filename}>{file.filename}</span>
                <span className="chat-file-chip-size">{formatFileSize(file.size_bytes)}</span>
              </li>
            ))}
          </ul>
        )}
        <div className="chat-bubble" onDoubleClick={selectDoubleClickedWord}>
          <InlinePaperMentions text={text} mentions={paperMentions} />
        </div>
        <div className="chat-user-actions">
          <button
            type="button"
            className="chat-user-action"
            aria-label={copied ? "Message copied" : "Copy message"}
            title={copied ? "Copied" : "Copy"}
            onClick={() => void copy(text)}
          >
            {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
          </button>
          {editingAllowed && (
            <button
              type="button"
              className="chat-user-action"
              aria-label="Edit message"
              title="Edit"
              onClick={onEdit}
            >
              <Pencil aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
