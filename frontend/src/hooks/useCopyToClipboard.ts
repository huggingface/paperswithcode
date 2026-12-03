import { useCallback, useEffect, useRef, useState } from "react";

export type CopyStatus = "idle" | "copied" | "failed";

/** Writes text to the clipboard, resolving to whether the write succeeded. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * Copies text to the clipboard and tracks whether the last attempt succeeded,
 * for buttons that show "Copied" feedback. With `resetMs`, a "copied" status
 * returns to "idle" after that delay.
 */
export function useCopyToClipboard(resetMs?: number) {
  const [status, setStatus] = useState<CopyStatus>("idle");
  const resetTimer = useRef<number>();

  useEffect(() => () => window.clearTimeout(resetTimer.current), []);

  const copy = useCallback(async (text: string): Promise<boolean> => {
    window.clearTimeout(resetTimer.current);
    const copied = await copyText(text);
    setStatus(copied ? "copied" : "failed");
    if (copied && resetMs) resetTimer.current = window.setTimeout(() => setStatus("idle"), resetMs);
    return copied;
  }, [resetMs]);

  const reset = useCallback(() => {
    window.clearTimeout(resetTimer.current);
    setStatus("idle");
  }, []);

  return { status, copied: status === "copied", copy, reset };
}
