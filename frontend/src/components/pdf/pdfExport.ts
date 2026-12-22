// Download and print work from the bytes pdf.js already holds: a cross-origin
// link ignores `download`, and printing the reader page would print its chrome.

// Object URLs stay alive this long so a slow save dialog can still read them.
const REVOKE_AFTER_MS = 60_000;

function pdfBlobUrl(data: Uint8Array): string {
  return URL.createObjectURL(new Blob([data as BlobPart], { type: "application/pdf" }));
}

/** A file name for the paper: its title without characters file systems reject. */
export function pdfFileName(title: string, fallback: string): string {
  const name = title.replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 120).trim();
  return `${name || fallback}.pdf`;
}

export function downloadPdf(data: Uint8Array, fileName: string): void {
  const url = pdfBlobUrl(data);
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), REVOKE_AFTER_MS);
}

// The browser's PDF viewer prints the frame. Closing the print dialog does not
// say when printing finished, so the frame stays until the next print.
let printFrame: HTMLIFrameElement | undefined;

export function printPdf(data: Uint8Array): void {
  if (printFrame) {
    URL.revokeObjectURL(printFrame.src);
    printFrame.remove();
  }
  const url = pdfBlobUrl(data);
  const frame = document.createElement("iframe");
  frame.className = "pdf-print-frame";
  frame.title = "PDF for printing";
  frame.setAttribute("aria-hidden", "true");
  frame.tabIndex = -1;
  frame.addEventListener("load", () => {
    // Browsers whose PDF viewer cannot be scripted from the page (Firefox)
    // open the PDF in a tab, where its own print button is one click away.
    try {
      frame.contentWindow?.focus();
      frame.contentWindow?.print();
    } catch {
      window.open(url, "_blank", "noopener");
    }
  }, { once: true });
  frame.src = url;
  document.body.append(frame);
  printFrame = frame;
}
