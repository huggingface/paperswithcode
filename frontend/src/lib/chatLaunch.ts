import type { ChatDraft } from "@/lib/chat";
import { emptyChatDraft, parseChatDraft } from "@/lib/paperSelection";

export const CHAT_DRAFT_KEY = "pwc:chat-oauth-draft";
export const CHAT_MODEL_KEY = "pwc:chat-oauth-model";
export const CHAT_AUTO_SEND_KEY = "pwc:chat-oauth-auto-send";
export const CHAT_AUTH_ATTEMPTED_KEY = "pwc:chat-oauth-attempted";

export interface QueuedChatLaunch {
  draft: ChatDraft;
  model: string | null;
}

/** Stored drafts are JSON; drafts stored by older releases may be plain text. */
function parseStoredDraft(stored: string): ChatDraft {
  try {
    return parseChatDraft(JSON.parse(stored), stored) ?? emptyChatDraft(stored);
  } catch { /* Older releases stored mention-free launches as plain text. */ }
  return emptyChatDraft(stored);
}

function setFlag(key: string, on: boolean): void {
  if (on) sessionStorage.setItem(key, "1");
  else sessionStorage.removeItem(key);
}

function storeDraft(draft: ChatDraft, model: string | null): void {
  sessionStorage.setItem(CHAT_DRAFT_KEY, JSON.stringify(draft));
  if (model) sessionStorage.setItem(CHAT_MODEL_KEY, model);
  else sessionStorage.removeItem(CHAT_MODEL_KEY);
}

/** The draft with surrounding whitespace removed and its mentions shifted to match. */
function trimDraft(prompt: string | ChatDraft): ChatDraft {
  const rawText = typeof prompt === "string" ? prompt : prompt.text;
  const leading = rawText.length - rawText.trimStart().length;
  const text = rawText.trim();
  if (typeof prompt === "string") return { text, paperMentions: [] };
  const paperMentions = prompt.paperMentions
    .filter((mention) => mention.start >= leading && mention.end <= leading + text.length)
    .map((mention) => ({ ...mention, start: mention.start - leading, end: mention.end - leading }));
  return { text, paperMentions, ...(prompt.paperSelection ? { paperSelection: prompt.paperSelection } : {}) };
}

/**
 * Preserve a prompt while the chat route lazy-loads or completes OAuth.
 * The chat page clears it only after handing it to the streaming client.
 */
export function queueChatLaunch(
  prompt: string | ChatDraft,
  model?: string,
  options: { autoSend?: boolean } = {},
): void {
  const draft = trimDraft(prompt);
  if (!draft.text) return;
  storeDraft(draft, model ?? null);
  setFlag(CHAT_AUTO_SEND_KEY, options.autoSend !== false);
}

/** The draft kept across a chat launch or authorization, whether or not it auto-sends. */
export function readStoredChatDraft(): { draft: ChatDraft; autoSend: boolean } | null {
  const stored = sessionStorage.getItem(CHAT_DRAFT_KEY);
  if (!stored) return null;
  return {
    draft: parseStoredDraft(stored),
    autoSend: sessionStorage.getItem(CHAT_AUTO_SEND_KEY) === "1",
  };
}

export function readQueuedChatLaunch(): QueuedChatLaunch | null {
  if (typeof window === "undefined") return null;
  const stored = readStoredChatDraft();
  const prompt = stored?.draft.text.trim();
  if (!stored?.autoSend || !prompt) return null;
  return { draft: { ...stored.draft, text: prompt }, model: storedChatModel() };
}

/** Keep the prompt across the Hugging Face authorization redirect, then send it on return. */
export function queueAuthorizedChatSend(draft: ChatDraft, model: string): void {
  storeDraft(draft, model);
  setFlag(CHAT_AUTO_SEND_KEY, true);
  setFlag(CHAT_AUTH_ATTEMPTED_KEY, true);
}

/** Keep the prompt for a manual retry after authorization did not complete. */
export function keepChatDraftForRetry(draft: ChatDraft, model: string): void {
  storeDraft(draft, model);
  setFlag(CHAT_AUTO_SEND_KEY, false);
  setFlag(CHAT_AUTH_ATTEMPTED_KEY, false);
}

export const chatAuthorizationAttempted = (): boolean => (
  sessionStorage.getItem(CHAT_AUTH_ATTEMPTED_KEY) === "1"
);

export const storedChatModel = (): string | null => sessionStorage.getItem(CHAT_MODEL_KEY);

/** The composer now holds the restored prompt; later chat surfaces must not restore it again. */
export const forgetStoredChatDraft = (): void => sessionStorage.removeItem(CHAT_DRAFT_KEY);

/** A send is in flight: a remount must not send the queued prompt again. */
export const stopChatAutoSend = (): void => setFlag(CHAT_AUTO_SEND_KEY, false);

export function clearQueuedChatLaunch(): void {
  for (const key of [CHAT_DRAFT_KEY, CHAT_MODEL_KEY, CHAT_AUTO_SEND_KEY, CHAT_AUTH_ATTEMPTED_KEY]) {
    sessionStorage.removeItem(key);
  }
}
