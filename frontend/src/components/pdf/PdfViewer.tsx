import { useEffect, useRef, useState } from "react";

import type { PaperSelectionDraft } from "@/lib/chat";
import { PdfToolbar } from "./PdfToolbar";
import type { PdfToolbarResources } from "./PdfToolbar";
import type { PdfPaperAuthor } from "./PdfAuthorLink";
import type { PdfHighlight } from "./pdfCitations";
import { stepZoom } from "./pdfZoom";
import { pdfFileName, printPdf, sameOriginHref } from "./pdfExport";
import { PdfDocumentView, type PdfViewerControls } from "./PdfDocumentView";

interface PdfViewerProps {
  url: string;
  /** Loaded when `url` fails, e.g. an external paper's original PDF before our copy exists. */
  fallbackUrl?: string;
  downloadUrl?: string;
  paperKey: string;
  paperTitle: string;
  paperHref: string;
  resources?: PdfToolbarResources;
  initialPage?: number;
  resizeActive?: boolean;
  selectionEnabled?: boolean;
  paperVersion?: string;
  onPaperSelection?: (selection: PaperSelectionDraft) => void;
  onPaperSelectionError?: (message: string) => void;
  onPageChange?: (page: number) => void;
  onClose?: () => void;
  loadErrorMessage?: string;
  /** Passage a chat citation points at: scrolled into view and briefly highlighted. */
  highlight?: PdfHighlight;
  /** The paper's authors; their names on the first page open author cards. */
  authors?: PdfPaperAuthor[];
}

// Public reader PDFs keep their normal cross-origin fetch behavior, and fetch
// only the byte ranges that visible pages, search, and citations need when the
// server allows it.
const READER_DOCUMENT_OPTIONS = { disableStream: true, disableAutoFetch: true };

/** The paper reader's PDF surface. */
export function PdfViewer({
  url,
  fallbackUrl,
  downloadUrl = url,
  paperKey,
  paperTitle,
  paperHref,
  resources,
  initialPage = 1,
  resizeActive = false,
  selectionEnabled = false,
  paperVersion = "",
  authors,
  ...rest
}: PdfViewerProps) {
  const [retry, setRetry] = useState(0);
  const [usingFallback, setUsingFallback] = useState(false);
  const [printing, setPrinting] = useState(false);
  const [printFailed, setPrintFailed] = useState(false);
  const loadedUrl = usingFallback && fallbackUrl ? fallbackUrl : url;
  // A same-origin copy downloads in place, under its server-given name or else
  // the paper's title; browsers open a cross-origin original instead.
  const download = sameOriginHref(loadedUrl)
    ? { href: loadedUrl, fileName: pdfFileName(paperTitle, paperKey) }
    : { href: downloadUrl };
  const printJob = useRef<AbortController>();
  // Each PDF load is its own PdfDocumentView, including a version swapped in place.
  const documentKey = `${paperKey}-${retry}-${initialPage}-${usingFallback}-${loadedUrl}`;
  // A print still rendering belongs to the document it started from.
  useEffect(() => () => {
    printJob.current?.abort();
    setPrinting(false);
    setPrintFailed(false);
  }, [documentKey]);
  const print = (getDocument: NonNullable<PdfViewerControls["getDocument"]>) => {
    printJob.current?.abort();
    const job = new AbortController();
    printJob.current = job;
    setPrinting(true);
    setPrintFailed(false);
    printPdf(getDocument(), job.signal)
      .catch(() => !job.signal.aborted && setPrintFailed(true))
      .finally(() => !job.signal.aborted && setPrinting(false));
  };
  const toolbar = (controls: PdfViewerControls) => <PdfToolbar
    paperTitle={paperTitle}
    paperHref={paperHref}
    resources={resources}
    page={controls.page}
    pages={controls.pages}
    zoomPercent={Math.round(controls.zoom * 100)}
    searchOpen={controls.search.open}
    searchQuery={controls.search.query}
    searchMatch={controls.search.activeMatch}
    searchCount={controls.search.matches.length}
    searching={controls.search.searching}
    onPage={controls.onPage}
    onZoom={(value) => controls.onZoom(() => value)}
    onZoomIn={() => controls.onZoom((value) => stepZoom(value, 1))}
    onZoomOut={() => controls.onZoom((value) => stepZoom(value, -1))}
    onToggleSearch={() => controls.search.open ? controls.search.close() : controls.search.setOpen(true)}
    onCloseSearch={controls.search.close}
    onSearchQuery={controls.search.setQuery}
    onSearch={controls.search.navigate}
    download={download}
    printing={printing}
    printFailedHref={printFailed ? downloadUrl : undefined}
    onPrint={controls.getDocument ? () => print(controls.getDocument!) : undefined}
    onDismissPrintError={() => setPrintFailed(false)}
  />;

  return <PdfDocumentView
    key={documentKey}
    {...rest}
    url={loadedUrl}
    downloadUrl={downloadUrl}
    paperKey={paperKey}
    initialPage={initialPage}
    resizeActive={resizeActive}
    selectionEnabled={selectionEnabled}
    paperVersion={paperVersion}
    documentOptions={READER_DOCUMENT_OPTIONS}
    label="Paper PDF"
    loadingLabel="Loading paper…"
    toolbar={toolbar}
    onLoadError={fallbackUrl && !usingFallback ? () => setUsingFallback(true) : undefined}
    onRetry={() => {
      setUsingFallback(false);
      setRetry((value) => value + 1);
    }}
    citationLinks
    sectionHash
    authors={authors}
  />;
}
