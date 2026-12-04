import React from "react";

import { PaperMentionHighlights } from "@/components/chat/PaperMentionHighlights";
import { PaperMentionPicker } from "@/components/chat/PaperMentionPicker";
import { PaperSelectionCard } from "@/components/chat/PaperSelectionCard";
import { usePaperMentions } from "@/components/chat/usePaperMentions";
import { withoutSelection } from "@/lib/chat";
import type { ChatDraft, PaperMentionDraft, PaperSelectionDraft } from "@/lib/chat";

export interface UserEditorProps {
  id?: string;
  text: string;
  paperSelection?: PaperSelectionDraft;
  editNotice?: string;
  onCancel?: () => void;
  onResend?: (text: string) => boolean;
  onResendDraft?: (draft: ChatDraft) => boolean;
}

const useEditorTextarea = (text: string) => {
  const textareaRef = React.useRef<HTMLTextAreaElement>(null);
  const resize = React.useCallback(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = "auto";
    const maximum = Math.max(120, window.innerHeight * 0.4);
    textarea.style.height = `${Math.min(textarea.scrollHeight, maximum)}px`;
    textarea.style.overflowY = textarea.scrollHeight > maximum ? "auto" : "hidden";
  }, []);
  React.useLayoutEffect(() => {
    textareaRef.current?.focus();
    textareaRef.current?.setSelectionRange(text.length, text.length);
    resize();
  }, [resize, text.length]);
  return { textareaRef, resize };
};

/** Escape cancels; Enter sends unless composing or adding a newline. */
const editorKeyDown = (
  event: React.KeyboardEvent<HTMLTextAreaElement>,
  onCancel: (() => void) | undefined,
  resend: () => void,
) => {
  if (event.key === "Escape") { event.preventDefault(); onCancel?.(); }
  else if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); resend(); }
};

const EditorActions: React.FC<{
  editNotice?: string;
  canSend: boolean;
  onCancel?: () => void;
  onSend: () => void;
}> = ({ editNotice, canSend, onCancel, onSend }) => <>
  {editNotice && <div className="chat-inline-editor-notice">{editNotice}</div>}
  <div className="chat-inline-editor-actions">
    <button type="button" onClick={onCancel}>Cancel</button>
    <button type="button" className="chat-inline-editor-send" disabled={!canSend} onClick={onSend}>Send</button>
  </div>
</>;

/** Submits an edited draft once; a refused draft can be sent again. */
const useEditorSubmit = (
  valid: boolean,
  draft: () => ChatDraft,
  { onResend, onResendDraft }: Pick<UserEditorProps, "onResend" | "onResendDraft">,
) => {
  const [submitting, setSubmitting] = React.useState(false);
  const resend = () => {
    if (!valid || submitting) return;
    setSubmitting(true);
    const next = draft();
    const accepted = onResendDraft?.(next) ?? onResend?.(next.text) ?? false;
    if (!accepted) setSubmitting(false);
  };
  return { resend, canSend: valid && !submitting };
};

/** The editor without paper mentions, which needs no search client. */
const PlainUserEditor: React.FC<UserEditorProps> = ({ id, text, paperSelection, editNotice, onCancel, onResend, onResendDraft }) => {
  const [value, setValue] = React.useState(text);
  const [selection, setSelection] = React.useState(paperSelection);
  const { textareaRef, resize } = useEditorTextarea(text);
  React.useLayoutEffect(resize, [resize, value]);
  const { resend, canSend } = useEditorSubmit(
    Boolean(value.trim()) && value.length <= 8_000,
    () => ({ text: value, paperMentions: [], ...(selection ? { paperSelection: selection } : {}) }),
    { onResend, onResendDraft },
  );
  return <div className="chat-msg chat-msg-user chat-msg-user-editing" data-message-id={id}>
    <div className="chat-inline-editor">
      {selection && <PaperSelectionCard selection={selection} editable onRemove={() => setSelection(undefined)} />}
      <textarea ref={textareaRef} className="chat-inline-editor-textarea" aria-label="Edit message" value={value} maxLength={8_000}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => editorKeyDown(event, onCancel, resend)} />
      <EditorActions editNotice={editNotice} canSend={canSend} onCancel={onCancel} onSend={resend} />
    </div>
  </div>;
};

const MentionUserEditor: React.FC<UserEditorProps & { paperMentions: PaperMentionDraft[]; enabled: boolean }> = ({
  id, text, paperMentions, paperSelection, enabled, editNotice, onCancel, onResend, onResendDraft,
}) => {
  const [value, setValue] = React.useState<ChatDraft>({
    text,
    paperMentions,
    ...(paperSelection ? { paperSelection } : {}),
  });
  const [scrollTop, setScrollTop] = React.useState(0);
  const { textareaRef, resize } = useEditorTextarea(text);
  const editor = usePaperMentions({ draft: value, onChange: setValue, enabled, textareaRef });
  React.useLayoutEffect(resize, [resize, value.text]);
  const { resend, canSend } = useEditorSubmit(
    Boolean(value.text.trim()) && value.text.length <= 8_000 && (enabled || value.paperMentions.length === 0),
    () => value,
    { onResend, onResendDraft },
  );
  return <div className="chat-msg chat-msg-user chat-msg-user-editing" data-message-id={id}>
    <div className="chat-inline-editor">
      {value.paperSelection && (
        <PaperSelectionCard
          selection={value.paperSelection}
          editable
          onRemove={() => setValue(withoutSelection(value))}
        />
      )}
      <div className="chat-inline-editor-textarea-wrap">
        <PaperMentionHighlights text={value.text} mentions={value.paperMentions} scrollTop={scrollTop} variant="editor" />
        <textarea ref={textareaRef} className="chat-inline-editor-textarea" aria-label="Edit message" value={value.text} maxLength={8_000}
          role="combobox" aria-autocomplete="list" aria-expanded={editor.open}
          aria-controls={editor.open ? editor.pickerId : undefined}
          aria-activedescendant={editor.open && editor.results.length ? `${editor.optionIdPrefix}-${editor.activeIndex}` : undefined}
          onChange={(event) => editor.updateText(event.target.value, event.target.selectionStart)}
          onSelect={(event) => editor.refresh(event.currentTarget.selectionStart)}
          onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
          onKeyDown={(event) => {
            if (editor.keyDown(event)) return;
            editorKeyDown(event, onCancel, resend);
          }} />
        <PaperMentionPicker open={editor.open} query={editor.query} results={editor.results} activeIndex={editor.activeIndex} loading={editor.loading} error={editor.error} onSelect={editor.select} id={editor.pickerId} optionIdPrefix={editor.optionIdPrefix} />
      </div>
      {!enabled && value.paperMentions.length > 0 && <div className="chat-inline-editor-notice" role="status">Paper mentions are currently disabled. Remove them before sending.</div>}
      <EditorActions editNotice={editNotice} canSend={canSend} onCancel={onCancel} onSend={resend} />
    </div>
  </div>;
};

/** Edits a sent prompt inline; paper mentions need the search client only
 * when they are enabled or the prompt already has some. */
export const UserEditor: React.FC<UserEditorProps & {
  paperMentions: PaperMentionDraft[];
  paperMentionsEnabled: boolean;
}> = ({ paperMentions, paperMentionsEnabled, ...props }) => (
  !paperMentionsEnabled && paperMentions.length === 0
    ? <PlainUserEditor {...props} />
    : <MentionUserEditor {...props} paperMentions={paperMentions} enabled={paperMentionsEnabled} />
);
