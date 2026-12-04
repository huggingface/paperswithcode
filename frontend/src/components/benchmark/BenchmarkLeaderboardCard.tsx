import { useRef, type Dispatch, type MutableRefObject, type SetStateAction } from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import type { LeaderboardPresentation } from "@/lib/leaderboardPresentation";
import BenchmarkTable from "./BenchmarkTable";
import CopyScreenshotButton from "./CopyScreenshotButton";

interface BenchmarkLeaderboardCardProps {
  datasetName: string;
  showHarness: boolean;
  model: LeaderboardPresentation;
  hideClosed: boolean;
  parameterBound: number | undefined;
  evaluationsLoading: boolean;
  evaluationsLoaded: boolean;
  showMoreMetrics: boolean;
  fittingMetricCount: number;
  highlightRowRef: MutableRefObject<HTMLTableRowElement | null>;
  setMetric: (metric: string) => void;
  setOpenSourceOnly: (openSourceOnly: boolean) => void;
  setParameterFilter: (bound: number | undefined) => void;
  onToggleMoreMetrics: () => void;
  onFittingMetricCountChange: Dispatch<SetStateAction<number>>;
}

/** The screenshot-ready leaderboard: view and filter controls plus the table. */
export function BenchmarkLeaderboardCard({
  datasetName,
  showHarness,
  model,
  hideClosed,
  parameterBound,
  evaluationsLoading,
  evaluationsLoaded,
  showMoreMetrics,
  fittingMetricCount,
  highlightRowRef,
  setMetric,
  setOpenSourceOnly,
  setParameterFilter,
  onToggleMoreMetrics,
  onFittingMetricCountChange,
}: BenchmarkLeaderboardCardProps) {
  const leaderboardCardRef = useRef<HTMLDivElement | null>(null);
  const { isInitialFilteredViewLoading, hasParameterMetadata, parameterCoverage, orderedMetrics } = model;
  return (
    <div className="bm-card" ref={leaderboardCardRef}>
      <div className="bm-card-screenshot-header" aria-hidden="true">
        <div className="bm-card-screenshot-title">
          <span className="bm-card-screenshot-eyebrow">Benchmark</span>
          <span className="bm-card-screenshot-name">{datasetName}</span>
        </div>
        <div className="bm-card-screenshot-brand">
          <span className="brand">
            <span className="brand-mark"></span>
            <span className="brand-name">Papers <em>With Code</em></span>
          </span>
          <span className="bm-card-screenshot-url">paperswithcode.co</span>
        </div>
      </div>
      <div className="bm-card-head">
        <h2 className="bm-card-title">Leaderboard</h2>
        <div className="bm-card-actions">
          {model.allowedMetrics.length > 1 && (
            <label className="bm-view-select">
              <span className="bm-view-select-label">View</span>
              <select
                value={model.activeMetric}
                onChange={(e) => setMetric(e.target.value)}
              >
                {orderedMetrics.map((m) => (
                  <option key={m} value={m}>{m}</option>
                ))}
              </select>
            </label>
          )}
          <label className="bm-closed-toggle" title="Show or hide evaluations of closed-source models">
            <Switch
              className="bm-closed-toggle-switch"
              checked={!hideClosed}
              onCheckedChange={(checked) => setOpenSourceOnly(!checked)}
              aria-label="Show closed-source models"
            />
            <span className="bm-closed-toggle-label">Closed-source</span>
          </label>
          {!isInitialFilteredViewLoading && !hasParameterMetadata && evaluationsLoaded ? (
            <span className="bm-parameter-unavailable">Parameter metadata unavailable</span>
          ) : null}
          <CopyScreenshotButton targetRef={leaderboardCardRef} label="leaderboard" />
        </div>
      </div>
      {!isInitialFilteredViewLoading && hasParameterMetadata && (
        <div className="bm-parameter-filter-bar">
          <span className="bm-parameter-filter-label">Parameters Size</span>
          <div className="bm-parameter-filter-options" role="group" aria-label="Filter leaderboard by parameter size">
            {model.parameterFilters.map((filter) => {
              const { selected, disabled } = filter;
              return (
                <button
                  key={filter.label}
                  type="button"
                  className={`bm-parameter-filter-option${selected ? " is-active" : ""}`}
                  aria-pressed={selected}
                  disabled={disabled}
                  onClick={() => setParameterFilter(filter.maxParametersExclusive)}
                >
                  {filter.label}
                </button>
              );
            })}
          </div>
          <span className="bm-parameter-coverage">
            Parameters known for {parameterCoverage.parameter_coverage_known} of {parameterCoverage.parameter_coverage_total} entries
          </span>
        </div>
      )}
      {evaluationsLoading || isInitialFilteredViewLoading ? (
        <div style={{ padding: 16 }}>
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-10 w-full mb-2" />
          ))}
        </div>
      ) : model.rows.length === 0 ? (
        parameterBound ? (
          <div className="no-results">
            No known parameter counts match this filter. {" "}
            <button type="button" className="bm-empty-filter-action" onClick={() => setParameterFilter(undefined)}>Show all</button>
          </div>
        ) : <div className="no-results">No evaluations submitted yet.</div>
      ) : (
        <>
        {orderedMetrics.length > fittingMetricCount && (
          <div className="bm-metric-columns-control">
            <button
              type="button"
              className="bm-metric-columns-toggle"
              aria-expanded={showMoreMetrics}
              aria-controls="benchmark-leaderboard"
              onClick={onToggleMoreMetrics}
            >
              {showMoreMetrics ? "Show fewer metrics" : `Show more metrics (${orderedMetrics.length - fittingMetricCount})`}
            </button>
            {showMoreMetrics && <span>Scroll metrics horizontally; model and paper details stay visible.</span>}
          </div>
        )}
        <BenchmarkTable datasetName={datasetName} model={model} showHarness={showHarness} setMetric={setMetric} highlightRowRef={highlightRowRef} onFittingMetricCountChange={onFittingMetricCountChange} />
        </>
      )}
    </div>
  );
}
