import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useCopyToClipboard } from "@/hooks/useCopyToClipboard";

const stubClipboard = (writeText: (text: string) => Promise<void>) =>
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

describe("useCopyToClipboard", () => {
  afterEach(() => vi.useRealTimers());

  it("reports success and resets after the delay", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn().mockResolvedValue(undefined);
    stubClipboard(writeText);
    const { result } = renderHook(() => useCopyToClipboard(1_500));
    await act(async () => expect(await result.current.copy("hello")).toBe(true));
    expect(writeText).toHaveBeenCalledWith("hello");
    expect(result.current.status).toBe("copied");
    act(() => vi.advanceTimersByTime(1_500));
    expect(result.current.status).toBe("idle");
  });

  it("reports a failed write", async () => {
    stubClipboard(() => Promise.reject(new Error("denied")));
    const { result } = renderHook(() => useCopyToClipboard());
    await act(async () => expect(await result.current.copy("hello")).toBe(false));
    expect(result.current.status).toBe("failed");
  });
});
