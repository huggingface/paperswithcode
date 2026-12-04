import type React from "react";
import { Link } from "react-router-dom";
import LatexTitle from "@/components/LatexTitle";
import type { Dataset } from "@/lib/api/catalog.types";
import { safeExternalHref } from "@/lib/safeExternalHref";

function extractSourcePaperRouteId(paperUrl?: string | null): string | null {
  if (!paperUrl) return null;

  const url = paperUrl.trim();
  const arxivMatch = url.match(/^https?:\/\/(?:www\.)?arxiv\.org\/(?:abs|pdf)\/([^/?#]+)/i);
  if (arxivMatch?.[1]) {
    return arxivMatch[1].replace(/\.pdf$/i, "");
  }

  const localMatch = url.match(/^(?:https?:\/\/(?:www\.)?paperswithcode\.co)?\/paper\/([^/?#]+)/i);
  return localMatch?.[1] ?? null;
}

/** The paper that introduced the benchmark, linked in-catalog when possible. */
export function BenchmarkSource({ dataset }: { dataset: Dataset }) {
  const introducingPaper = dataset.introducing_paper ?? undefined;
  const sourcePaperRouteId =
    introducingPaper?.arxiv_id ||
    introducingPaper?.id ||
    extractSourcePaperRouteId(dataset.paper_url);
  const sourcePaperTitle =
    introducingPaper?.title || dataset.introducing_paper_title || null;
  const sourcePaperYear = introducingPaper?.published?.slice(0, 4) || dataset.introduced_year || null;
  const hasSource = !!sourcePaperRouteId || !!dataset.paper_url || !!sourcePaperTitle;
  const sourcePaperFallbackLabel =
    introducingPaper?.arxiv_id || dataset.paper_url?.match(/^https?:\/\/(?:www\.)?arxiv\.org\//i)
      ? `arXiv:${sourcePaperRouteId}`
      : `Paper ${sourcePaperRouteId}`;
  if (!hasSource) return null;
  const title = (fallback: React.ReactNode) => (
    <span className="method-source-title">
      {sourcePaperTitle ? <LatexTitle title={sourcePaperTitle} /> : fallback}
    </span>
  );
  const year = sourcePaperYear && (
    <span className="method-source-meta">{sourcePaperYear}</span>
  );
  return (
    <div className="method-source" style={{ marginTop: 0, marginBottom: 18 }}>
      <span className="method-source-label">Source</span>
      {sourcePaperRouteId ? (
        <Link
          to={`/paper/${sourcePaperRouteId}`}
          target="_blank"
          rel="noopener noreferrer"
          className="method-source-link"
        >
          {title(sourcePaperFallbackLabel)}
          {year}
        </Link>
      ) : dataset.paper_url ? (
        <a
          href={safeExternalHref(dataset.paper_url) ?? undefined}
          target="_blank"
          rel="noopener noreferrer"
          className="method-source-link"
        >
          {title(dataset.paper_url)}
          {year}
        </a>
      ) : (
        <div className="method-source-link is-static">
          {title(null)}
          {year}
        </div>
      )}
    </div>
  );
}
