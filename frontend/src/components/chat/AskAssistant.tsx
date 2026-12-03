import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { DictationButton } from "@/components/chat/DictationButton";
import { ArrowUpIcon } from "@/components/chat/icons";
import { PaperMentionHighlights } from "@/components/chat/PaperMentionHighlights";
import { PaperMentionPicker } from "@/components/chat/PaperMentionPicker";
import { completedScrollHeight, isCompletionKey, useChatCompletion } from "@/components/chat/useChatCompletion";
import { useComposerDictation } from "@/components/chat/useComposerDictation";
import { usePaperMentions } from "@/components/chat/usePaperMentions";
import { chatApi } from "@/lib/api/chat";
import { CANONICAL_CHAT_URL, isChatEnabled, isChatMirror } from "@/lib/apiUrl";
import type { ChatDraft } from "@/lib/chat";
import { queueChatLaunch } from "@/lib/chatLaunch";
import { SUGGESTED_CHAT_PROMPTS } from "@/lib/chatPrompts";
import { createSession, DEFAULT_CHAT_MODEL } from "@/lib/chatSessions";
import "@/components/chat/styles/index.css";

const PLACEHOLDER_TYPE_MS = 45;
const PLACEHOLDER_HOLD_MS = 1_800;
const PLACEHOLDER_ERASE_MS = 25;
const PLACEHOLDER_GAP_MS = 350;

// Returns the animated placeholder and the full prompt it is showing, which Tab
// accepts into the empty chat box.
const useRotatingChatPlaceholder = (active: boolean) => {
  const [placeholder, setPlaceholder] = useState(SUGGESTED_CHAT_PROMPTS[0].slice(0, 1));
  const [promptIndex, setPromptIndex] = useState(0);

  useEffect(() => {
    if (!active) return;

    if (window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) {
      setPlaceholder(SUGGESTED_CHAT_PROMPTS[0]);
      setPromptIndex(0);
      return;
    }

    let promptIndex = 0;
    let characterIndex = 1;
    let erasing = false;
    let timer: number;
    setPlaceholder(SUGGESTED_CHAT_PROMPTS[0].slice(0, characterIndex));
    setPromptIndex(0);

    const tick = () => {
      const prompt = SUGGESTED_CHAT_PROMPTS[promptIndex];

      if (!erasing) {
        characterIndex += 1;
        setPlaceholder(prompt.slice(0, characterIndex));
        if (characterIndex === prompt.length) {
          erasing = true;
          timer = window.setTimeout(tick, PLACEHOLDER_HOLD_MS);
          return;
        }
        timer = window.setTimeout(tick, PLACEHOLDER_TYPE_MS);
        return;
      }

      characterIndex -= 1;
      setPlaceholder(prompt.slice(0, characterIndex));
      if (characterIndex === 0) {
        erasing = false;
        promptIndex = (promptIndex + 1) % SUGGESTED_CHAT_PROMPTS.length;
        setPromptIndex(promptIndex);
        timer = window.setTimeout(tick, PLACEHOLDER_GAP_MS);
        return;
      }
      timer = window.setTimeout(tick, PLACEHOLDER_ERASE_MS);
    };

    timer = window.setTimeout(tick, PLACEHOLDER_TYPE_MS);
    return () => window.clearTimeout(timer);
  }, [active]);

  return { placeholder, prompt: SUGGESTED_CHAT_PROMPTS[promptIndex] };
};

// Inline "ask the assistant" box between the feed title and the paper list.
// Submitting hands the question off to the dedicated chat page; on the Space
// mirror that page lives on the canonical site and opens in a new tab.
export const AskAssistant: React.FC = () => {
  const navigate = useNavigate();
  const mirror = isChatMirror();
  const [draft, setDraft] = useState<ChatDraft>({ text: "", paperMentions: [] });
  const question = draft.text;
  const [scrollTop, setScrollTop] = useState(0);
  const [launching, setLaunching] = useState(false);
  // Set when the browser blocks the mirror's new tab, so the question survives
  // as a link the visitor can open themselves.
  const [blockedHandoffUrl, setBlockedHandoffUrl] = useState<string | null>(null);
  const { placeholder, prompt: placeholderPrompt } = useRotatingChatPlaceholder(!question);
  const ref = useRef<HTMLTextAreaElement>(null);
  const availabilityQuery = useQuery({
    queryKey: ["chatAvailability"],
    queryFn: () => chatApi.getAvailability(),
    retry: false,
    enabled: isChatEnabled(),
  });
  const paperMentionsEnabled = isChatEnabled()
    && availabilityQuery.data?.paper_mentions_enabled !== false;
  const mentions = usePaperMentions({
    draft,
    onChange: setDraft,
    enabled: paperMentionsEnabled,
    textareaRef: ref,
  });
  // Enter or Send while dictating finishes the recording, then asks.
  const sendAfterDictation = useRef(false);
  const [sendQueued, setSendQueued] = useState(false);
  const dictation = useComposerDictation({
    draft,
    onChange: setDraft,
    textareaRef: ref,
    onEnd: (cancelled) => {
      if (sendAfterDictation.current && !cancelled) setSendQueued(true);
      sendAfterDictation.current = false;
    },
  });
  const sendAfterRecording = () => {
    sendAfterDictation.current = true;
    dictation.finish();
  };
  const typedCompletion = useChatCompletion(draft, mentions.open);
  // Tab accepts the shown suggestion: the whole prompt in an empty box, or the
  // rest of what the visitor has started typing.
  const completion = question ? typedCompletion.completion : placeholderPrompt;

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;

    const resize = () => {
      el.style.height = "auto";
      if (question) {
        el.style.height = `${Math.min(completedScrollHeight(el), 160)}px`;
        return;
      }

      // Reserve room for the tallest rotating prompt. A one-row textarea is
      // otherwise measured from the first typed character, so wrapped prompt
      // text gets clipped on narrow screens as the animation continues.
      const visiblePlaceholder = el.placeholder;
      const promptHeight = SUGGESTED_CHAT_PROMPTS.reduce((height, prompt) => {
        el.placeholder = prompt;
        return Math.max(height, el.scrollHeight);
      }, 0);
      el.placeholder = visiblePlaceholder;
      el.style.height = `${Math.min(promptHeight, 160)}px`;
    };

    resize();
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, [question, completion]);

  useEffect(() => {
    if (!sendQueued) return;
    setSendQueued(false);
    void submit();
    // submit reads the draft rendered with the final transcript.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sendQueued]);

  const submit = async (nextDraft = draft) => {
    const q = nextDraft.text.trim();
    if (!q || launching) return;
    if (mirror) {
      const params = new URLSearchParams({ q, model: DEFAULT_CHAT_MODEL });
      const url = `${CANONICAL_CHAT_URL}?${params}`;
      const tab = window.open(url, "_blank");
      if (!tab) {
        setBlockedHandoffUrl(url);
        return;
      }
      tab.opener = null;
      setBlockedHandoffUrl(null);
      setDraft({ text: "", paperMentions: [] });
      return;
    }
    setLaunching(true);
    queueChatLaunch(nextDraft, DEFAULT_CHAT_MODEL);
    try {
      const session = await createSession(DEFAULT_CHAT_MODEL);
      navigate(`/chat/${session.id}`);
    } catch {
      // Anonymous users still need the chat route to begin OAuth. Network and
      // quota errors are also rendered there without losing the queued prompt.
      navigate("/chat");
    }
  };

  return (
    <>
      <div className="ask-home">
        <div className="ask-home-row">
          <div className="ask-home-textarea-wrap">
            <PaperMentionHighlights
              text={draft.text}
              mentions={draft.paperMentions}
              scrollTop={scrollTop}
              variant="home"
              completion={question ? completion : ""}
            />
            <textarea
              ref={ref}
              rows={1}
              value={question}
              placeholder={placeholder}
              aria-label="Ask the assistant"
              disabled={launching}
              readOnly={dictation.active}
              onChange={(event) => {
                mentions.updateText(event.target.value, event.target.selectionStart);
                typedCompletion.trackCaret(event.target);
              }}
              onSelect={(event) => {
                mentions.refresh(event.currentTarget.selectionStart);
                typedCompletion.trackCaret(event.currentTarget);
              }}
              onClick={(event) => {
                mentions.refresh(event.currentTarget.selectionStart);
                typedCompletion.trackCaret(event.currentTarget);
              }}
              onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
              onBlur={(event) => {
                if (!event.relatedTarget?.closest?.(".chat-paper-picker")) window.setTimeout(mentions.close, 0);
              }}
              onKeyDown={(event) => {
                if (dictation.active) {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    if (dictation.phase === "recording") sendAfterRecording();
                  }
                  return;
                }
                if (mentions.keyDown(event)) return;
                if (isCompletionKey(event) && completion) {
                  event.preventDefault();
                  const text = question + completion;
                  mentions.updateText(text, text.length);
                  window.requestAnimationFrame(() => ref.current?.setSelectionRange(text.length, text.length));
                  return;
                }
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  void submit();
                }
              }}
              role={paperMentionsEnabled ? "combobox" : undefined}
              aria-expanded={paperMentionsEnabled ? mentions.open : undefined}
              aria-controls={mentions.open ? mentions.pickerId : undefined}
              aria-activedescendant={mentions.open && mentions.results.length
                ? `${mentions.optionIdPrefix}-${mentions.activeIndex}`
                : undefined}
              aria-autocomplete={paperMentionsEnabled ? "list" : undefined}
              aria-describedby={mentions.message ? "ask-home-paper-mention-message" : undefined}
            />
          </div>
          {!mirror && <DictationButton dictation={dictation} disabled={launching} />}
          <button
            type="button"
            className={`chat-send${question.trim() || dictation.phase === "recording" ? " chat-send-on" : ""}`}
            onClick={() => (dictation.active ? sendAfterRecording() : void submit())}
            disabled={launching || (dictation.active ? dictation.phase !== "recording" : !question.trim())}
            aria-label="Ask the assistant"
          >
            <ArrowUpIcon />
          </button>
        </div>
        {blockedHandoffUrl && (
          <div className="chat-paper-mention-message" role="alert">
            <a href={blockedHandoffUrl} target="_blank" rel="noreferrer">
              Open this question on paperswithcode.co
            </a>
          </div>
        )}
        {dictation.error && (
          <div className="chat-paper-mention-message" role="alert">{dictation.error}</div>
        )}
        {mentions.message && (
          <div id="ask-home-paper-mention-message" className="chat-paper-mention-message" role="alert">
            {mentions.message}
          </div>
        )}
        <PaperMentionPicker
          open={mentions.open}
          query={mentions.query}
          results={mentions.results}
          activeIndex={mentions.activeIndex}
          loading={mentions.loading}
          error={mentions.error}
          onSelect={mentions.select}
          id={mentions.pickerId}
          optionIdPrefix={mentions.optionIdPrefix}
        />
      </div>
    </>
  );
};
