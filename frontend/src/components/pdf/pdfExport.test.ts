import { afterEach, describe, expect, it, vi } from "vitest";
import type { PDFDocumentProxy } from "pdfjs-dist/types/src/display/api";

import { pdfFileName, printPdf, sameOriginHref } from "./pdfExport";

function fakePdf(numPages: number): PDFDocumentProxy {
  return {
    numPages,
    getPage: async () => ({
      getViewport: ({ scale }: { scale: number }) => ({ width: 612 * scale, height: 792 * scale }),
      render: () => ({ promise: Promise.resolve() }),
      cleanup: vi.fn(),
    }),
  } as unknown as PDFDocumentProxy;
}

describe("pdfExport", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.dispatchEvent(new Event("afterprint"));
  });

  it("names the file after the paper title", () => {
    expect(pdfFileName("Attention Is All You Need", "1706.03762")).toBe("Attention Is All You Need.pdf");
    expect(pdfFileName("A/B: Testing \"LLMs\"?", "x")).toBe("A B Testing LLMs.pdf");
    expect(pdfFileName("  ", "1706.03762")).toBe("1706.03762.pdf");
    expect(pdfFileName("x".repeat(300), "id")).toHaveLength(124);
  });

  it("knows which links can name the saved file", () => {
    expect(sameOriginHref("/paper-assets/arxiv-pdf/1706.03762")).toBe(true);
    expect(sameOriginHref(`${window.location.origin}/paper-assets/external/7/paper.pdf`)).toBe(true);
    expect(sameOriginHref("https://arxiv.org/pdf/1706.03762")).toBe(false);
  });

  it("prints every rendered page alone, then cleans up", async () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({} as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((callback) => callback(new Blob(["png"])));
    HTMLImageElement.prototype.decode = vi.fn().mockResolvedValue(undefined);
    let page = 0;
    URL.createObjectURL = vi.fn(() => `blob:page-${++page}`);
    URL.revokeObjectURL = vi.fn();
    const print = vi.spyOn(window, "print").mockImplementation(() => {
      expect(document.documentElement).toHaveClass("is-printing-pdf");
      expect(document.querySelectorAll(".pdf-print-page img")).toHaveLength(3);
      expect(document.head.textContent).toContain("@page { size: 612pt 792pt; margin: 0; }");
    });

    await printPdf(fakePdf(3), new AbortController().signal);

    expect(print).toHaveBeenCalledOnce();
    window.dispatchEvent(new Event("afterprint"));
    expect(document.documentElement).not.toHaveClass("is-printing-pdf");
    expect(document.querySelector(".pdf-print-pages")).toBeNull();
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(3);
  });

  it("leaves nothing behind when a page cannot be rendered", async () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({} as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((callback) => callback(null));
    const print = vi.spyOn(window, "print").mockImplementation(() => undefined);

    await expect(printPdf(fakePdf(2), new AbortController().signal)).rejects.toThrow("Page 1 could not be rendered");

    expect(print).not.toHaveBeenCalled();
    expect(document.querySelector(".pdf-print-pages")).toBeNull();
  });

  it("frees rendered pages and never prints once aborted or failed partway", async () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({} as CanvasRenderingContext2D);
    let rendered = 0;
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((callback) => callback(++rendered > 2 ? null : new Blob(["png"])));
    URL.createObjectURL = vi.fn(() => "blob:page");
    URL.revokeObjectURL = vi.fn();
    const print = vi.spyOn(window, "print").mockImplementation(() => undefined);

    await expect(printPdf(fakePdf(4), new AbortController().signal)).rejects.toThrow("Page 3 could not be rendered");
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);

    rendered = 0;
    vi.mocked(URL.revokeObjectURL).mockClear();
    const job = new AbortController();
    const printing = printPdf(fakePdf(2), job.signal);
    job.abort();
    await expect(printing).rejects.toThrow();
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(1);
    expect(print).not.toHaveBeenCalled();
    expect(document.querySelector(".pdf-print-pages")).toBeNull();
  });
});
