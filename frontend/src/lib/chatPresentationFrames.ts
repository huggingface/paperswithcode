import type { ChatTurn } from "./chatTurn";

const pageHidden = () => document.visibilityState === "hidden";

/**
 * Shows a smoothly streamed turn at most once per animation frame. Nothing is
 * shown while the page is hidden; the frame left over is marked dirty and is
 * shown when the page becomes visible again.
 */
export class ChatPresentationFrames {
  dirty = false;
  private frame: { cancel: () => void } | null = null;

  constructor(private readonly turn: ChatTurn) {}

  /** Show the turn's transcript now. */
  commit() {
    this.cancel();
    if (pageHidden() || !this.turn.projecting) return;
    this.dirty = false;
    this.turn.present({ messages: this.turn.messages });
  }

  schedule() {
    if (!this.turn.projecting || pageHidden() || this.frame !== null) return;
    const callback = () => {
      this.frame = null;
      this.commit();
    };
    if (typeof requestAnimationFrame === "function") {
      const frame = requestAnimationFrame(callback);
      this.frame = { cancel: () => cancelAnimationFrame(frame) };
    } else {
      const timer = window.setTimeout(callback, 0);
      this.frame = { cancel: () => window.clearTimeout(timer) };
    }
  }

  cancel() {
    this.frame?.cancel();
    this.frame = null;
  }

  /** Forget the pending frame and anything left to show. */
  discard() {
    this.cancel();
    this.dirty = false;
  }

  onVisible() {
    if (!pageHidden() && this.dirty) this.schedule();
  }
}
