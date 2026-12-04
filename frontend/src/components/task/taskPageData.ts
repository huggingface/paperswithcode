import type { Dataset, Task, TrendingBenchmark } from "@/lib/api/catalog.types";
import type { Paper } from "@/lib/api/papers.types";

/** Subtasks kept after the others, such as the pre-LLM language-modeling lineage. */
const SUBTASKS_LISTED_LAST: ReadonlySet<string | undefined> = new Set(["classic-language-modeling"]);

export const sortSubtasksForDisplay = (subtasks: Task[]) =>
  [...subtasks].sort(
    (a, b) => Number(SUBTASKS_LISTED_LAST.has(a.slug)) - Number(SUBTASKS_LISTED_LAST.has(b.slug)),
  );

export type TaskBenchmarkRow = TrendingBenchmark & Pick<
  Dataset,
  "best_paper_route" | "best_paper_title" | "best_code_url"
>;

/**
 * The task's benchmark rows: trend rows for its listed benchmarks with the
 * leaderboard leader from the task page, or plain rows when no trends exist.
 */
export function taskBenchmarkRows(
  datasets: Dataset[],
  trends: TrendingBenchmark[],
): TaskBenchmarkRow[] {
  const datasetsById = new Map(datasets.map((dataset) => [dataset.id, dataset]));
  const visibleTrendRows = trends
    .filter((benchmark) => datasetsById.has(benchmark.id))
    .map((benchmark) => {
      const dataset = datasetsById.get(benchmark.id);
      return {
        ...benchmark,
        best_model_name: dataset?.best_model_name ?? benchmark.best_model_name,
        best_paper_route: dataset?.best_paper_route,
        best_paper_title: dataset?.best_paper_title,
        best_code_url: dataset?.best_code_url,
      };
    });
  return visibleTrendRows.length
    ? visibleTrendRows
    : datasets.map((dataset) => ({
        id: dataset.id,
        name: dataset.name,
        slug: dataset.slug,
        full_name: dataset.full_name,
        recent_paper_count: 0,
        baseline_paper_count: 0,
        all_time_paper_count: dataset.paper_count || 0,
        trend_score: 0,
        support_weighted_score: 0,
        rate_change: null,
        latest_reported_on: null,
        best_model_name: dataset.best_model_name,
        best_paper_route: dataset.best_paper_route,
        best_paper_title: dataset.best_paper_title,
        best_code_url: dataset.best_code_url,
        history: [],
      }));
}

/**
 * Unique benchmarks across the task and its visible subtasks, so a benchmark
 * linked to both the parent and a subtask only counts once.
 */
export function countTaskBenchmarks(datasets: Dataset[], subtaskBenchmarks: Iterable<Dataset[]>) {
  const ids = new Set<string>();
  datasets.forEach((d) => ids.add(d.id));
  for (const list of subtaskBenchmarks) list.forEach((d) => ids.add(d.id));
  return ids.size;
}

/** The methods used most often by the loaded papers. */
export function commonMethodsOf(papers: Paper[]) {
  const counts: Record<string, { id: string; name: string; slug: string; count: number }> = {};
  papers.forEach((paper) =>
    (paper.methods || []).forEach((m) => {
      const key = m.slug || m.id;
      if (!counts[key]) counts[key] = { id: m.id, name: m.name, slug: m.slug || "", count: 0 };
      counts[key].count++;
    }),
  );
  return Object.values(counts).sort((a, b) => b.count - a.count).slice(0, 8);
}
