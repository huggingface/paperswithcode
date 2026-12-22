import type { PDFDocumentProxy } from "pdfjs-dist/types/src/display/api";

/** A file name for the paper: its title without characters file systems reject. */
export function pdfFileName(title: string, fallback: string): string {
  const name = title.replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 120).trim();
  return `${name || fallback}.pdf`;
}

/** Whether a `download` link applies; browsers ignore it across origins. */
export function sameOriginHref(href: string): boolean {
  return new URL(href, window.location.href).origin === window.location.origin;
}

// Like pdf.js's own viewer, printing renders every page to an image and prints
// those from this page: browsers' PDF viewers cannot be printed reliably from
// a frame, and mobile browsers do not embed them at all.
const PRINT_SCALE = 150 / 72;
const PRINTING_CLASS = "is-printing-pdf";

let cleanupPrint: (() => void) | undefined;

interface PrintPage {
  url: string;
  width: number;
  height: number;
}

async function renderPrintPage(pdf: PDFDocumentProxy, pageNumber: number): Promise<PrintPage> {
  const page = await pdf.getPage(pageNumber);
  const viewport = page.getViewport({ scale: PRINT_SCALE });
  const canvas = document.createElement("canvas");
  canvas.width = Math.floor(viewport.width);
  canvas.height = Math.floor(viewport.height);
  await page.render({ canvasContext: canvas.getContext("2d")!, viewport, intent: "print" }).promise;
  page.cleanup();
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve));
  if (!blob) throw new Error(`Page ${pageNumber} could not be rendered for printing.`);
  const { width, height } = page.getViewport({ scale: 1 });
  return { url: URL.createObjectURL(blob), width, height };
}

/** Renders the whole paper and opens the print dialog for it alone, unless aborted first. */
export async function printPdf(pdf: PDFDocumentProxy, signal: AbortSignal): Promise<void> {
  cleanupPrint?.();
  const pages: PrintPage[] = [];
  const revokePages = () => pages.forEach(({ url }) => URL.revokeObjectURL(url));
  try {
    for (let pageNumber = 1; pageNumber <= pdf.numPages; pageNumber += 1) {
      pages.push(await renderPrintPage(pdf, pageNumber));
      signal.throwIfAborted();
    }
  } catch (error) {
    revokePages();
    throw error;
  }
  const container = document.createElement("div");
  container.className = "pdf-print-pages";
  container.setAttribute("aria-hidden", "true");
  const images = pages.map(({ url }) => {
    const sheet = document.createElement("div");
    sheet.className = "pdf-print-page";
    const image = document.createElement("img");
    image.alt = "";
    image.src = url;
    sheet.append(image);
    container.append(sheet);
    return image;
  });
  const pageSize = document.createElement("style");
  pageSize.textContent = `@page { size: ${pages[0].width}pt ${pages[0].height}pt; margin: 0; }`;
  // iOS Safari returns from print() before it captures the page, so the pages
  // stay until the dialog closes or the next print replaces them.
  const cleanup = () => {
    window.removeEventListener("afterprint", cleanup);
    document.documentElement.classList.remove(PRINTING_CLASS);
    container.remove();
    pageSize.remove();
    revokePages();
    cleanupPrint = undefined;
  };
  cleanupPrint = cleanup;
  document.head.append(pageSize);
  document.body.append(container);
  await Promise.all(images.map((image) => image.decode())).then(() => signal.throwIfAborted()).catch((error: unknown) => {
    cleanup();
    throw error;
  });
  window.addEventListener("afterprint", cleanup);
  document.documentElement.classList.add(PRINTING_CLASS);
  window.print();
}
