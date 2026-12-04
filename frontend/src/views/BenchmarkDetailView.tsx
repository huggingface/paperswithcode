import { useSearchParamState } from "@/hooks/useSearchParamState";
import ResearchFollowButton from "@/components/ResearchFollowButton";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";

import { catalogQueries, evaluationQueries } from "@/lib/api/queries";
import { usePreferences } from "@/lib/preferences";
import { deriveLeaderboardPresentation, resolveLeaderboardTask } from "@/lib/leaderboardPresentation";
import BenchmarkProgression from "@/components/benchmark/BenchmarkProgression";
import {
  BenchmarkBreadcrumb,
  BenchmarkSubtitle,
  BenchmarkTitle,
  HiddenClosedNotice,
} from "@/components/benchmark/BenchmarkHeader";
import { BenchmarkLeaderboardCard } from "@/components/benchmark/BenchmarkLeaderboardCard";
import { BenchmarkSource } from "@/components/benchmark/BenchmarkSource";
import { HighlightedEvalBanner } from "@/components/benchmark/HighlightedEvalBanner";
import { Skeleton } from "@/components/ui/skeleton";
import { parseParameterFilter } from "@/lib/benchmarkLeaderboard";
import "@/styles/benchmark-detail.css";
import NotFound from "@/pages/NotFound";
import { loadFailurePage } from "@/components/LoadFailurePage";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { benchmarkPageTitle } from "@/lib/pageTitles";

const OPEN_SOURCE_FILTER_PARAM = "filter";
const OPEN_SOURCE_FILTER_VALUE = "open-source";

const BenchmarkDetailView: React.FC = () => {
  const { datasetSlug } = useParams<{ datasetSlug: string }>();
  const { searchParams, updateSearchParams } = useSearchParamState();
  // The "See all" button on PaperDetailView's evaluation card links here
  // with `?task=<slug>` so we can keep that task as the breadcrumb context
  // for benchmarks linked to multiple tasks (e.g. COCO val2017).
  const taskSlugFromQuery = searchParams.get("task") || undefined;
  // PaperDetailView's "Compare →" link in the per-paper results table appends
  // `?eval=<evaluationId>` so the leaderboard can spotlight the originating
  // row. The id is stable and unambiguous (model+harness display strings can
  // collide), so we deep-link by it and silently fall back to the normal
  // benchmark page when the id is missing or no longer present.
  const highlightEvalId = searchParams.get("eval") || undefined;
  const parameterBound = parseParameterFilter(searchParams.get("max_parameters_exclusive"));
  const { preferences, setHideClosedSourceEvals } = usePreferences();
  // `?filter=open-source` makes an open-source-only leaderboard shareable:
  // the link hides closed-source rows for every visitor, regardless of their
  // saved preference. Without it, the account preference decides.
  const hideClosed =
    searchParams.get(OPEN_SOURCE_FILTER_PARAM) === OPEN_SOURCE_FILTER_VALUE ||
    preferences.hide_closed_source_evals;
  const highlightRowRef = useRef<HTMLTableRowElement | null>(null);
  const didScrollToHighlight = useRef(false);
  const [expandedMetricScope, setExpandedMetricScope] = useState<string | null>(null);
  const metricScope = `${datasetSlug}:${taskSlugFromQuery || ""}`;
  const showMoreMetrics = expandedMetricScope === metricScope;
  const [fittingMetricCount, setFittingMetricCount] = useState(1);

  // Fetching the dataset with `include_paper=true` collapses the previous
  // dataset → paper waterfall into a single round trip.
  const datasetQ = useQuery(catalogQueries.datasetPage(datasetSlug, {
    include_paper: true,
    task: taskSlugFromQuery,
    is_open: hideClosed ? true : undefined,
  }));
  useDocumentTitle(datasetQ.data && benchmarkPageTitle(datasetQ.data.name));

  // Fetch every evaluation on this dataset once. Metric switching is purely
  // a UI concern (column choice, sort key, SOTA computation), so we must not
  // pass the selected metric as an API filter — the backend filters on the row's
  // `best_metric` column, which would drop rows whose primary metric is
  // different from the tab the user clicked (e.g. an F1-primary row that
  // also carries Recall/Precision values).
  const evalsQ = useQuery(evaluationQueries.byDataset(datasetQ.data?.id));
  const datasetTasksQ = useQuery(catalogQueries.datasetTasks(datasetQ.data?.id));
  const directionsQ = useQuery(catalogQueries.metricDirections());

  const currentTaskId = resolveLeaderboardTask(
    datasetTasksQ.data || [],
    evalsQ.data || [],
    taskSlugFromQuery,
    highlightEvalId,
  );

  const benchmarkTrendsQ = useQuery({
    ...catalogQueries.taskBenchmarkTrends(currentTaskId ?? undefined, {
      limit: 100,
      min_recent_papers: 0,
      is_open: hideClosed ? true : undefined,
    }),
    enabled: !!datasetQ.data?.id,
  });

  const benchmarkTrend = useMemo(
    () =>
      (benchmarkTrendsQ.data?.results || []).find(
        (benchmark) => benchmark.id === datasetQ.data?.id,
      ) || null,
    [benchmarkTrendsQ.data, datasetQ.data?.id],
  );

  // Configured metrics for the current leaderboard — the canonical column
  // set rendered in the table. Missing for legacy/unconfigured (task,
  // dataset) pairs, in which case we fall back to a data-union below.
  const leaderboardMetricsQ = useQuery(catalogQueries.leaderboardMetrics(datasetQ.data?.id, currentTaskId ?? undefined));

  const model = deriveLeaderboardPresentation({
    evaluations: evalsQ.data || [],
    tasks: datasetTasksQ.data || [],
    configuredMetrics: leaderboardMetricsQ.data || [],
    directions: directionsQ.data,
    initialSummary: datasetQ.data?.leaderboard_summary,

    taskSlug: taskSlugFromQuery,
    highlightEvalId,
    metric: searchParams.get("metric") || undefined,
    hideClosed,
    parameterBound,
    showMoreMetrics,
    fittingMetricCount,
    ready: {
      evaluations: evalsQ.isSuccess,
      tasks: datasetTasksQ.isSuccess,
      directions: directionsQ.isSuccess,
      metrics: leaderboardMetricsQ.isSuccess,
    },
  });
  const { primaryTask, highlightedEval } = model;

  // Bring the highlighted leaderboard row into view once the evaluations
  // query resolves. Guarded by a ref so subsequent metric switches don't
  // hijack the user's scroll position.
  useEffect(() => {
    if (didScrollToHighlight.current) return;
    if (!highlightEvalId) return;
    if (!evalsQ.data || evalsQ.data.length === 0) return;
    const node = highlightRowRef.current;
    if (!node) return;
    didScrollToHighlight.current = true;
    node.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [highlightEvalId, evalsQ.data]);

  const areaQ = useQuery(catalogQueries.area(primaryTask?.area_id));

  if (datasetQ.isLoading) {
    return (
      <div className="page">
        <Skeleton className="h-12 w-1/2 mb-6" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (!datasetQ.data) {
    return loadFailurePage([datasetQ.error], "Failed to load this benchmark. Please try again.") ?? <NotFound />;
  }

  const dataset = datasetQ.data;
  const showHarness = Boolean(dataset.supports_harness);
  const setParameterFilter = (bound: number | undefined) => {
    updateSearchParams({ max_parameters_exclusive: bound === undefined ? null : String(bound) });
  };
  const setOpenSourceOnly = (openSourceOnly: boolean) => {
    updateSearchParams({ [OPEN_SOURCE_FILTER_PARAM]: openSourceOnly ? OPEN_SOURCE_FILTER_VALUE : null });
    setHideClosedSourceEvals(openSourceOnly);
  };
  const setMetric = (metric: string) => {
    updateSearchParams({ metric });
  };

  return (
    <div className="page">
      <div className="bm-page">
        <BenchmarkBreadcrumb area={areaQ.data} primaryTask={primaryTask} datasetName={dataset.name} />

        <BenchmarkTitle name={dataset.name} trend={benchmarkTrend} />

        <ResearchFollowButton kind="benchmark" entityId={dataset.id} showFollowers />

        <BenchmarkSubtitle model={model} hfUrl={dataset.hf_url} />

        {dataset.description && (
          <p className="bm-description">{dataset.description}</p>
        )}

        {hideClosed && (
          <HiddenClosedNotice model={model} onShowClosed={() => setOpenSourceOnly(false)} />
        )}

        <BenchmarkSource dataset={dataset} />

        <BenchmarkProgression model={model} datasetName={dataset.name} hideClosed={hideClosed}
          setHideClosed={setOpenSourceOnly} setMetric={setMetric} />

        {highlightedEval && (
          <HighlightedEvalBanner highlightedEval={highlightedEval} activeMetric={model.activeMetric} />
        )}

        <BenchmarkLeaderboardCard
          datasetName={dataset.name}
          showHarness={showHarness}
          model={model}
          hideClosed={hideClosed}
          parameterBound={parameterBound}
          evaluationsLoading={evalsQ.isLoading}
          evaluationsLoaded={evalsQ.isSuccess}
          showMoreMetrics={showMoreMetrics}
          fittingMetricCount={fittingMetricCount}
          highlightRowRef={highlightRowRef}
          setMetric={setMetric}
          setOpenSourceOnly={setOpenSourceOnly}
          setParameterFilter={setParameterFilter}
          onToggleMoreMetrics={() => setExpandedMetricScope(showMoreMetrics ? null : metricScope)}
          onFittingMetricCountChange={setFittingMetricCount}
        />
      </div>
    </div>
  );
};

export default BenchmarkDetailView;
