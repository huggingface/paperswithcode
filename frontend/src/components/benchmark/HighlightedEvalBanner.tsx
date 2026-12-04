import type React from "react";
import { Link } from "react-router-dom";
import LatexTitle from "@/components/LatexTitle";
import type { Evaluation } from "@/lib/api/evaluations.types";
import { formatMetricValue } from "@/lib/utils";

function renderBenchmarkPaperTitle(
  paperTitle: string | undefined,
  paperLabel: string | null,
): React.ReactNode {
  if (paperTitle) {
    return <LatexTitle title={paperTitle} />;
  }
  return paperLabel || "—";
}

interface HighlightedEvalBannerProps {
  highlightedEval: Evaluation;
  activeMetric: string;
}

/** The leaderboard row a "Compare →" deep link points at. */
export function HighlightedEvalBanner({ highlightedEval, activeMetric }: HighlightedEvalBannerProps) {
  const paperRouteId = highlightedEval.paper_arxiv_id || highlightedEval.paper_id;
  const paperLabel =
    highlightedEval.paper_title ||
    (highlightedEval.paper_arxiv_id
      ? `arXiv:${highlightedEval.paper_arxiv_id}`
      : null);
  const metricForRow =
    highlightedEval.best_metric && highlightedEval.metrics?.[highlightedEval.best_metric] !== undefined
      ? highlightedEval.best_metric
      : activeMetric;
  const metricValue = highlightedEval.metrics?.[metricForRow];
  return (
    <div className="bm-highlight-banner" role="status">
      <span className="bm-highlight-dot" aria-hidden="true" />
      <div className="bm-highlight-text">
        <span className="bm-highlight-label">Comparing result</span>
        <span className="bm-highlight-paper">
          {highlightedEval.model_name || paperLabel || "—"}
          {highlightedEval.harness ? ` · ${highlightedEval.harness}` : ""}
        </span>
        <span className="bm-highlight-meta">
          {metricValue !== undefined && metricForRow ? (
            <>
              {metricForRow}: {formatMetricValue(metricValue)}
              {paperLabel ? " · " : ""}
            </>
          ) : null}
          {paperRouteId ? (
            <Link to={`/paper/${paperRouteId}`}>
              {renderBenchmarkPaperTitle(highlightedEval.paper_title, paperLabel)}
            </Link>
          ) : (
            renderBenchmarkPaperTitle(highlightedEval.paper_title, paperLabel)
          )}
        </span>
      </div>
    </div>
  );
}
