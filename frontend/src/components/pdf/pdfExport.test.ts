import { afterEach, describe, expect, it, vi } from "vitest";

import { downloadPdf, pdfFileName, printPdf } from "./pdfExport";

describe("pdfExport", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.querySelectorAll(".pdf-print-frame").forEach((frame) => frame.remove());
  });

  it("names the file after the paper title", () => {
    expect(pdfFileName("Attention Is All You Need", "1706.03762")).toBe("Attention Is All You Need.pdf");
    expect(pdfFileName("A/B: Testing \"LLMs\"?", "x")).toBe("A B Testing LLMs.pdf");
    expect(pdfFileName("  ", "1706.03762")).toBe("1706.03762.pdf");
    expect(pdfFileName("x".repeat(300), "id")).toHaveLength(124);
  });

  it("downloads the bytes under the file name", () => {
    URL.createObjectURL = vi.fn(() => "blob:pdf");
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      expect(this.href).toBe("blob:pdf");
      expect(this.download).toBe("Paper.pdf");
    });
    downloadPdf(new Uint8Array([37, 80, 68, 70]), "Paper.pdf");
    expect(click).toHaveBeenCalledOnce();
  });

  it("prints from one frame at a time", () => {
    URL.createObjectURL = vi.fn(() => "blob:pdf");
    URL.revokeObjectURL = vi.fn();
    printPdf(new Uint8Array([1]));
    const first = document.querySelector<HTMLIFrameElement>(".pdf-print-frame")!;
    const print = vi.fn();
    Object.defineProperty(first, "contentWindow", { value: { focus: vi.fn(), print } });
    first.dispatchEvent(new Event("load"));
    expect(print).toHaveBeenCalledOnce();
    printPdf(new Uint8Array([2]));
    expect(document.querySelectorAll(".pdf-print-frame")).toHaveLength(1);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:pdf");
  });

  it("opens the PDF in a tab when its frame cannot print", () => {
    URL.createObjectURL = vi.fn(() => "blob:pdf");
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    printPdf(new Uint8Array([1]));
    const frame = document.querySelector<HTMLIFrameElement>(".pdf-print-frame")!;
    Object.defineProperty(frame, "contentWindow", { value: { focus: vi.fn(), print: () => { throw new DOMException("blocked", "SecurityError"); } } });
    frame.dispatchEvent(new Event("load"));
    expect(open).toHaveBeenCalledWith("blob:pdf", "_blank", "noopener");
  });
});
