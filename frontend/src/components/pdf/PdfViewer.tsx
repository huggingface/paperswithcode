import { useState } from "react";

import type { PaperSelectionDraft } from "@/lib/chat";
import { PdfToolbar } from "./PdfToolbar";
import type { PdfToolbarResources } from "./PdfToolbar";
import type { PdfPaperAuthor } from "./PdfAuthorLink";
import type { PdfHighlight } from "./pdfCitations";
import { stepZoom } from "./pdfZoom";
import { downloadPdf, pdfFileName, printPdf } from "./pdfExport";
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
  const [exporting, setExporting] = useState<"download" | "print">();
  // Before the PDF loads, or if its bytes cannot be read, the original opens in a tab.
  const exportPdf = (kind: "download" | "print", getData: PdfViewerControls["getData"]) => {
    if (!getData) {
      window.open(downloadUrl, "_blank", "noopener,noreferrer");
      return;
    }
    setExporting(kind);
    getData()
      .then((data) => kind === "download" ? downloadPdf(data, pdfFileName(paperTitle, paperKey)) : printPdf(data))
      .catch(() => window.open(downloadUrl, "_blank", "noopener,noreferrer"))
      .finally(() => setExporting(undefined));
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
    exporting={exporting}
    onDownload={() => exportPdf("download", controls.getData)}
    onPrint={controls.getData ? () => exportPdf("print", controls.getData) : undefined}
  />;

  return <PdfDocumentView
    key={`${paperKey}-${retry}-${initialPage}-${usingFallback}`}
    {...rest}
    url={usingFallback && fallbackUrl ? fallbackUrl : url}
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
