import { Link } from "react-router-dom";
import BenchmarkTrendSparkline from "@/components/BenchmarkTrendSparkline";
import { Skeleton } from "@/components/ui/skeleton";
import type { Area, Dataset, Task, TrendingBenchmark } from "@/lib/api/catalog.types";
import type { LeaderboardPresentation } from "@/lib/leaderboardPresentation";
import { taskPath } from "@/lib/routes";
import { slugify } from "@/lib/slug";
import { formatMetricValue } from "@/lib/utils";

interface BenchmarkBreadcrumbProps {
  area: Area | undefined;
  primaryTask: Task | null | undefined;
  datasetName: string;
}

export function BenchmarkBreadcrumb({ area, primaryTask, datasetName }: BenchmarkBreadcrumbProps) {
  return (
    <div className="breadcrumb">
      <Link to="/tasks">Tasks</Link>
      {area && (
        <>
          <span className="sep">/</span>
          <Link to={`/tasks#area-${slugify(area.name)}`}>
            {area.name}
          </Link>
        </>
      )}
      {primaryTask && (
        <>
          <span className="sep">/</span>
          <Link to={taskPath(primaryTask)}>
            {primaryTask.name}
          </Link>
        </>
      )}
      <span className="sep">/</span>
      <span style={{ color: "var(--accent-text)" }}>{datasetName}</span>
    </div>
  );
}

export function BenchmarkTitle({ name, trend }: { name: string; trend: TrendingBenchmark | null }) {
  return (
    <div className="bm-title-row">
      <h1 className="bm-title">{name}</h1>
      {trend && (
        <div className="bm-title-trend" aria-label={`${name} reporting trend`}>
          <BenchmarkTrendSparkline
            history={trend.history}
            benchmarkName={trend.name}
          />
          <span className="bm-title-trend-summary">
            <strong>{trend.recent_paper_count}</strong>{" "}
            {trend.recent_paper_count === 1 ? "paper" : "papers"}
            {trend.rate_change == null ? (
              trend.recent_paper_count > 0 && (
                <span className="benchmark-trend-change is-new">new</span>
              )
            ) : (
              <span
                className={`benchmark-trend-change ${
                  trend.rate_change >= 1 ? "is-up" : "is-down"
                }`}
              >
                {trend.rate_change >= 1 ? "↑" : "↓"}{" "}
                {trend.rate_change.toFixed(1)}×
              </span>
            )}
          </span>
        </div>
      )}
    </div>
  );
}

interface BenchmarkSubtitleProps {
  model: LeaderboardPresentation;
  hfUrl: Dataset["hf_url"];
}

/** The displayed metric and its best result, or the evaluation count. */
export function BenchmarkSubtitle({ model, hfUrl }: BenchmarkSubtitleProps) {
  const { isSummaryLoading, displayedMetric, displayedSota, displayedSotaModel } = model;
  return (
    <div className="bm-subtitle">
      {isSummaryLoading ? (
        <Skeleton
          className="h-5 w-64 bm-summary-skeleton"
          aria-label="Loading benchmark summary"
        />
      ) : (
        <span>
          {displayedMetric && (
            <>
              <span className="metric-tag">{displayedMetric}</span>
              <span style={{ color: "var(--hairline-strong)", margin: "0 8px" }}>·</span>
            </>
          )}
          {displayedSotaModel ? (
            <span>
              Best: <span className="best-name">{formatMetricValue(displayedSota)}</span> by <span className="best-name" style={{ fontStyle: "normal" }}>{displayedSotaModel}</span>
            </span>
          ) : (
            <span>{model.rows.length} evaluations</span>
          )}
        </span>
      )}
      {hfUrl && (
        <a
          className="bm-action-btn"
          href={hfUrl}
          target="_blank"
          rel="noopener noreferrer"
        >
          <span aria-hidden="true">🤗</span> View on Hugging Face
        </a>
      )}
    </div>
  );
}

interface HiddenClosedNoticeProps {
  model: LeaderboardPresentation;
  onShowClosed: () => void;
}

export function HiddenClosedNotice({ model: { hiddenClosedEvals, hiddenClosedTopEval }, onShowClosed }: HiddenClosedNoticeProps) {
  if (hiddenClosedEvals.length === 0) return null;
  return (
    <div className="bm-hidden-closed-notice">
      <span>
        {hiddenClosedEvals.length} closed-source {hiddenClosedEvals.length === 1 ? "row is" : "rows are"} hidden
        {hiddenClosedTopEval?.model_name ? (
          <>
            , including <strong>{hiddenClosedTopEval.model_name}</strong>
          </>
        ) : null}
        .
      </span>
      <button
        type="button"
        className="bm-hidden-closed-action"
        onClick={onShowClosed}
      >
        Show closed-source
      </button>
    </div>
  );
}
