const WORKSPACE_STATUS_DELAY_MS = 750;

/**
 * The delayed "Preparing research workspace…" status: armed when the sandbox
 * starts, shown only if nothing else arrives within the delay.
 */
export class ChatWorkspaceStatus {
  private state: "armed" | "shown" | "cleared" = "cleared";
  private timer: number | null = null;

  /** After the delay, `show` runs unless the status was cleared first; it
   * returns whether it showed the status. */
  arm(show: () => boolean) {
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.state = "armed";
    this.timer = window.setTimeout(() => {
      this.timer = null;
      if (this.state === "armed" && show()) this.state = "shown";
    }, WORKSPACE_STATUS_DELAY_MS);
  }

  /** Cancel the status; returns whether it was showing. */
  clear() {
    const shown = this.state === "shown";
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.state = "cleared";
    this.timer = null;
    return shown;
  }
}
