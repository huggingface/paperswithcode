import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { ArtifactWorkspace } from "@/components/chat/ArtifactWorkspace";
import { PdfCitationContext, type PdfCitationTarget } from "@/components/chat/PdfCitationContext";
import { citationBoxes, type PdfHighlight } from "@/components/pdf/pdfCitations";
import { PdfViewer } from "@/components/pdf/PdfViewer";
import { WebPaperViewer } from "@/components/pdf/WebPaperViewer";
import { chatApi } from "@/lib/api/chat";
import type { ChatPrimaryPaper } from "@/lib/api/chat.types";
import { paperQueries } from "@/lib/api/queries";
import { readerDocument, readerToolbarResources } from "@/lib/paperReader";

const PAPER_PERCENT = 58;

/**
 * A shared reader conversation next to the paper it was about, read-only:
 * no text selection and no reader state is kept for the visitor.
 */
const SharedReaderWorkspace: React.FC<{
  paper: ChatPrimaryPaper;
  initialPage: number;
  fallback: React.ReactNode;
  children: React.ReactNode;
}> = ({ paper: primary, initialPage, fallback, children }) => {
  const query = useQuery(paperQueries.detail(primary.route_id));
  const availabilityQuery = useQuery({
    queryKey: ["chatAvailability"],
    queryFn: () => chatApi.getAvailability(),
    retry: false,
  });
  const paper = query.data;
  const { webPage, originalPdfUrl, pdfUrl, externalSourcePdf } = readerDocument(paper);
  const routeId = paper?.arxiv_id?.replace(/v\d+$/i, "") || primary.route_id;
  const [tab, setTab] = useState<"paper" | "chat">("chat");
  const [highlight, setHighlight] = useState<PdfHighlight>();
  const [width, setWidth] = useState(0);
  const observerRef = useRef<ResizeObserver | null>(null);
  const desktopSplit = width >= 840;

  const citationsEnabled = availabilityQuery.data?.paper_reader_citations_enabled === true && Boolean(pdfUrl);
  const layoutQuery = useQuery({ ...paperQueries.layout(routeId), enabled: citationsEnabled });
  const layout = layoutQuery.data;
  const citationTarget = useMemo<PdfCitationTarget | null>(() => citationsEnabled ? {
    layout,
    open: (anchor) => {
      const boxes = layout ? citationBoxes(layout, anchor) : [];
      if (!boxes.length) return;
      setHighlight((previous) => ({ boxes, nonce: (previous?.nonce ?? 0) + 1 }));
      setTab("paper");
    },
  } : null, [citationsEnabled, layout]);

  // A callback ref measures the workspace whenever it mounts, however late.
  const workspaceRef = useCallback((element: HTMLDivElement | null) => {
    observerRef.current?.disconnect();
    observerRef.current = null;
    if (!element) return;
    setWidth(element.clientWidth);
    observerRef.current = new ResizeObserver(() => setWidth(element.clientWidth));
    observerRef.current.observe(element);
  }, []);
  useEffect(() => () => observerRef.current?.disconnect(), []);

  const readable = paper && (pdfUrl || webPage)
    && availabilityQuery.data?.native_pdf_reader_enabled !== false;
  if (query.isLoading || availabilityQuery.isLoading) return <>{fallback}</>;
  if (!readable) return <ArtifactWorkspace variant="shared">{children}</ArtifactWorkspace>;

  const hidden = (pane: "paper" | "chat") => !desktopSplit && tab !== pane;
  return <>
    {!desktopSplit && <div className="reader-tabs" role="tablist" aria-label="Shared conversation panels">
      <button type="button" role="tab" aria-selected={tab === "paper"} onClick={() => setTab("paper")}>Paper</button>
      <button type="button" role="tab" aria-selected={tab === "chat"} onClick={() => setTab("chat")}>Chat</button>
    </div>}
    <ArtifactWorkspace variant="reader">
      <div
        ref={workspaceRef}
        className={`reader-workspace shared-reader-workspace${desktopSplit ? " is-desktop" : " is-tabs"}`}
        data-testid="shared-reader-workspace"
      >
        <section
          className={`reader-paper-pane${hidden("paper") ? " is-hidden" : ""}`}
          style={desktopSplit ? { width: `${PAPER_PERCENT}%` } : undefined}
          role="tabpanel"
          aria-label="Paper"
          aria-hidden={hidden("paper")}
        >
          {webPage ? <WebPaperViewer
            paperId={paper.id}
            paperKey={routeId}
            paperTitle={paper.title}
            paperHref={`/paper/${routeId}`}
            sourceUrl={webPage}
            resources={readerToolbarResources(paper)}
            paperVersion={paper.version}
          /> : pdfUrl && <PdfViewer
            url={pdfUrl}
            fallbackUrl={externalSourcePdf ?? undefined}
            downloadUrl={externalSourcePdf ?? originalPdfUrl ?? pdfUrl}
            paperKey={routeId}
            paperTitle={paper.title}
            paperHref={`/paper/${routeId}`}
            resources={readerToolbarResources(paper)}
            initialPage={initialPage}
            paperVersion={paper.version}
            highlight={highlight}
            loadErrorMessage={paper.source === "external"
              ? "Paper content is still being prepared. Please try again later."
              : undefined}
          />}
        </section>
        {desktopSplit && <div className="reader-resize-handle shared-reader-divider" aria-hidden="true" />}
        <aside
          className={`reader-assistant-pane${hidden("chat") ? " is-hidden" : ""}`}
          style={desktopSplit ? { width: `${100 - PAPER_PERCENT}%` } : undefined}
          role="tabpanel"
          aria-label="Chat"
          aria-hidden={hidden("chat")}
        >
          <div className="shared-reader-transcript">
            <PdfCitationContext.Provider value={citationTarget}>{children}</PdfCitationContext.Provider>
          </div>
        </aside>
      </div>
    </ArtifactWorkspace>
  </>;
};

export default SharedReaderWorkspace;
