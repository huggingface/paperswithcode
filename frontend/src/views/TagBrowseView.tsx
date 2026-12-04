import { withSearch } from "@/lib/searchParams";
import { taskPath } from "@/lib/routes";
import React, { useEffect, useMemo } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";

import { PaperFeedList, PaperFeedToolbar } from "@/components/PaperFeed";
import { TaskBenchmarkTable } from "@/components/task/TaskBenchmarkTable";
import { TaskBreadcrumb, TaskHero } from "@/components/task/TaskHeader";
import { TaskSidebar } from "@/components/task/TaskSidebar";
import { TaskSubtaskList } from "@/components/task/TaskSubtaskList";
import {
  commonMethodsOf,
  countTaskBenchmarks,
  sortSubtasksForDisplay,
  taskBenchmarkRows,
} from "@/components/task/taskPageData";
import { taskPagePresentation } from "@/components/task/taskPagePresentation";
import type { Dataset } from "@/lib/api/catalog.types";
import { papersApi } from "@/lib/api/papers";
import { usePreferences } from "@/lib/preferences";
import { transformPaperForCard } from "@/lib/transform";
import { usePaperFeedParams } from "@/hooks/usePaperFeedParams";
import { usePaperFeedQuery } from "@/hooks/usePapers";
import { Skeleton } from "@/components/ui/skeleton";
import NotFound from "@/pages/NotFound";
import { loadFailurePage } from "@/components/LoadFailurePage";
import { catalogQueries, paperFeedKeys } from "@/lib/api/queries";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { taskPageTitle } from "@/lib/pageTitles";

const TagBrowseView: React.FC = () => {
  const { taskSlug } = useParams<{ taskSlug: string }>();
  const navigate = useNavigate();
  const feed = usePaperFeedParams();
  const { searchParams } = feed;
  const { preferences } = usePreferences();

  const bestModelIsOpen = preferences.hide_closed_source_evals ? true : undefined;

  // One bundled request for the whole task-page shell: task detail, parent
  // chain, sister tasks, visible children, this task's benchmarks, and a short
  // benchmark preview per child. This replaces the previous fan-out of six+
  // independent task/dataset queries on initial load (see Speed plan §1).
  const pageQ = useQuery(catalogQueries.taskPage(taskSlug, { is_open: bestModelIsOpen }));
  useDocumentTitle(
    pageQ.data &&
      taskPageTitle(pageQ.data.task.name, pageQ.data.benchmarks.some((b) => b.best_model_name)),
  );

  useEffect(() => {
    const canonicalSlug = pageQ.data?.task.slug;
    if (!taskSlug || !canonicalSlug || canonicalSlug === taskSlug) return;

    navigate(withSearch(taskPath(canonicalSlug), searchParams), { replace: true });
  }, [navigate, pageQ.data?.task.slug, searchParams, taskSlug]);

  const benchmarkTrendsQ = useQuery(catalogQueries.taskBenchmarkTrends(taskSlug, {
    limit: 100,
    min_recent_papers: 0,
    is_open: bestModelIsOpen,
  }));

  // Subtasks (child tasks). Classic LM is the historical catch-all, so keep it
  // after the capability-oriented subtasks.
  const visibleSubtasks = useMemo(
    () => sortSubtasksForDisplay(pageQ.data?.children || []),
    [pageQ.data],
  );

  // Map each child task id -> its benchmark preview list, so the per-subtask
  // sections can look up benchmarks by id instead of by array index.
  const subtaskBenchmarksById = useMemo(() => {
    const map = new Map<string, Dataset[]>();
    (pageQ.data?.subtask_benchmarks || []).forEach((entry) => {
      map.set(entry.subtask_id, entry.benchmarks || []);
    });
    return map;
  }, [pageQ.data]);

  // The papers endpoint resolves slugs itself, so start the feed in parallel
  // with the task-page shell instead of waiting for its task id.
  const papersQ = usePaperFeedQuery(
    paperFeedKeys.task(taskSlug, feed.filters),
    // Cards show only the leading repository; highly cited papers can
    // otherwise carry hundreds of community implementations each.
    (page) => papersApi.forTask(taskSlug!, { ...feed.filters, page, page_size: 20, repository_limit: 1 }),
    { enabled: !!taskSlug },
  );

  const cards = useMemo(
    () => papersQ.data?.pages.flatMap((page) => page.results.map(transformPaperForCard)) ?? [],
    [papersQ.data],
  );

  const loadedPapers = useMemo(
    () => papersQ.data?.pages.flatMap((page) => page.results) ?? [],
    [papersQ.data],
  );
  const commonMethods = useMemo(() => commonMethodsOf(loadedPapers), [loadedPapers]);

  if (pageQ.isLoading) {
    return (
      <div className="page">
        <Skeleton className="h-12 w-1/2 mb-4" />
        <Skeleton className="h-6 w-1/3 mb-8" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (!pageQ.data) {
    return loadFailurePage([pageQ.error], "Failed to load this task. Please try again.") ?? <NotFound />;
  }

  const task = pageQ.data.task;
  const parents = pageQ.data.parents || [];
  const sisters = (pageQ.data.sisters || []).filter((s) => s.id !== task.id);
  const presentation = taskPagePresentation(task.slug);
  const Feature = presentation.feature;
  const recommendedFrameworks = pageQ.data.recommended_frameworks || [];
  const datasets = pageQ.data.benchmarks || [];
  const datasetsById = new Map(datasets.map((dataset) => [dataset.id, dataset]));
  const benchmarkRows = taskBenchmarkRows(datasets, benchmarkTrendsQ.data?.results || []);
  const trendWindowDays = benchmarkTrendsQ.data?.recent_days || 90;
  const shouldShowSubtaskList = visibleSubtasks.length > 0;
  const shouldShowBenchmarkList = benchmarkRows.length > 0;

  return (
    <div className="page">
      <TaskBreadcrumb task={task} area={pageQ.data.area} parents={parents} />

      <TaskHero
        task={task}
        presentation={presentation}
        benchmarkCount={countTaskBenchmarks(datasets, subtaskBenchmarksById.values())}
        methodCount={commonMethods.length}
        recommendedFrameworks={recommendedFrameworks}
      />

      {Feature && <Feature task={task} relatedTasks={sisters} />}

      <div className="task-page-grid" style={{ marginTop: 28 }}>
        <div>
          {shouldShowBenchmarkList && (
            <TaskBenchmarkTable
              rows={benchmarkRows}
              parentIdOf={(row) => datasetsById.get(row.id)?.parent_dataset_id}
              taskSlug={taskSlug}
              trendWindowDays={trendWindowDays}
            />
          )}

          {shouldShowSubtaskList && (
            <TaskSubtaskList
              subtasks={visibleSubtasks}
              benchmarksById={subtaskBenchmarksById}
              spaced={shouldShowBenchmarkList}
            />
          )}

          <div className="task-section-head" style={{ marginTop: 36 }}>
            <div className="task-section-eyebrow">Top trending · sort below</div>
            <div className="task-section-title">
              Papers <span className="meta">[{(task.paper_count ?? 0).toLocaleString()}]</span>
            </div>
          </div>

          <PaperFeedToolbar feed={feed} />

          <PaperFeedList query={papersQ} cards={cards} empty={feed.dateRange.startDate || feed.dateRange.endDate ? "No papers in this task in this date range." : "No papers in this task yet."} />
        </div>

        <TaskSidebar
          task={task}
          sisters={sisters}
          showSisters={!presentation.featureListsRelatedTasks}
          commonMethods={commonMethods}
        />
      </div>
    </div>
  );
};

export default TagBrowseView;
