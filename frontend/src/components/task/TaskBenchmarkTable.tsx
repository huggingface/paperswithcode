import { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Github, Trophy } from "lucide-react";
import BenchmarkTrendSparkline from "@/components/BenchmarkTrendSparkline";
import { groupBenchmarkVariants, variantLabel } from "@/lib/benchmarkVariants";
import { benchmarkPath } from "@/lib/routes";
import type { TaskBenchmarkRow } from "./taskPageData";

const VISIBLE_GROUPS = 5;

interface BenchmarkTrendRowProps {
  listed: TaskBenchmarkRow[];
  selectedId: string | undefined;
  onSelect: (id: string) => void;
  taskSlug: string | undefined;
  trendWindowDays: number;
}

/** One benchmark group: the selected protocol's trend, leader, paper and code. */
function BenchmarkTrendRow({ listed, selectedId, onSelect, taskSlug, trendWindowDays }: BenchmarkTrendRowProps) {
  const root = listed[0];
  const tabLabel = (member: (typeof listed)[number]) =>
    member === root ? "standard" : variantLabel(member.name, root.name);
  const members = [
    root,
    ...listed
      .slice(1)
      .sort((a, b) =>
        tabLabel(a).localeCompare(tabLabel(b), undefined, { sensitivity: "base" }),
      ),
  ];
  const benchmark = members.find((member) => member.id === selectedId) ?? root;
  return (
    <div className="benchmark-trend-row" role="row">
      <div className="benchmark-trend-cell" role="cell">
        <BenchmarkTrendSparkline
          history={benchmark.history}
          benchmarkName={benchmark.name}
        />
        <div className="benchmark-trend-meta">
          <span>
            <strong>{benchmark.recent_paper_count}</strong>{" "}
            {benchmark.recent_paper_count === 1 ? "paper" : "papers"} /{" "}
            {trendWindowDays}d
          </span>
          {benchmark.rate_change == null ? (
            benchmark.recent_paper_count > 0 && (
              <span className="benchmark-trend-change is-new">new</span>
            )
          ) : (
            <span
              className={`benchmark-trend-change ${
                benchmark.rate_change >= 1 ? "is-up" : "is-down"
              }`}
            >
              {benchmark.rate_change >= 1 ? "↑" : "↓"}{" "}
              {benchmark.rate_change.toFixed(1)}×
            </span>
          )}
        </div>
      </div>
      <div className="benchmark-trend-benchmark" role="cell">
        <Link
          className="bench-row-name"
          to={benchmarkPath(benchmark, { task: taskSlug })}
        >
          {benchmark.name}
        </Link>
        {members.length > 1 && (
          <div
            className="bench-row-variants"
            role="group"
            aria-label={`Evaluation protocols for ${root.name}`}
          >
            {members.map((member) => (
              <button
                key={member.id}
                type="button"
                className="bench-row-variant"
                aria-pressed={member.id === benchmark.id}
                title={member.name}
                onClick={() =>
                  onSelect(member.id)
                }
              >
                {tabLabel(member)}
              </button>
            ))}
          </div>
        )}
        <div className="bench-row-sub">
          <span>
            <strong>{benchmark.all_time_paper_count}</strong> reporting papers
          </span>
        </div>
      </div>
      <div className="bench-row-best" role="cell">
        {benchmark.best_model_name ? (
          <>
            <Trophy size={13} className="bench-row-best-icon" />
            <span className="bench-row-best-name">
              {benchmark.best_model_name}
            </span>
          </>
        ) : (
          <span className="bench-row-best-empty">—</span>
        )}
      </div>
      <div className="bench-row-paper" role="cell">
        {benchmark.best_paper_route && benchmark.best_paper_title ? (
          <Link to={`/paper/${encodeURIComponent(benchmark.best_paper_route)}`}>
            {benchmark.best_paper_title}
          </Link>
        ) : (
          <span className="bench-row-best-empty">—</span>
        )}
      </div>
      <div className="bench-row-code" role="cell">
        {benchmark.best_code_url ? (
          <a
            href={benchmark.best_code_url}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`Code for ${benchmark.best_paper_title || benchmark.best_model_name}`}
          >
            <Github size={18} strokeWidth={1.8} aria-hidden="true" />
          </a>
        ) : (
          <span className="bench-row-best-empty">—</span>
        )}
      </div>
      <div className="bench-row-compare" role="cell">
        <Link
          to={benchmarkPath(benchmark, { task: taskSlug })}
          aria-label={`Compare ${benchmark.best_model_name || "the best model"} with all results on ${benchmark.name}`}
        >
          <span>See all</span>
          <ArrowRight size={11} strokeWidth={2} aria-hidden="true" />
        </Link>
      </div>
    </div>
  );
}

interface TaskBenchmarkTableProps {
  rows: TaskBenchmarkRow[];
  parentIdOf: (row: TaskBenchmarkRow) => string | null | undefined;
  taskSlug: string | undefined;
  trendWindowDays: number;
}

export function TaskBenchmarkTable({ rows, parentIdOf, taskSlug, trendWindowDays }: TaskBenchmarkTableProps) {
  const [benchmarksExpanded, setBenchmarksExpanded] = useState(false);
  // Selected protocol tab per benchmark group, keyed by the group's root id.
  const [selectedVariants, setSelectedVariants] = useState<Record<string, string>>({});
  const benchmarkGroups = groupBenchmarkVariants(rows, parentIdOf);
  const visibleBenchmarkGroups = benchmarksExpanded
    ? benchmarkGroups
    : benchmarkGroups.slice(0, VISIBLE_GROUPS);
  const hiddenBenchmarkCount = benchmarkGroups
    .slice(VISIBLE_GROUPS)
    .reduce((count, group) => count + group.members.length, 0);
  return (
    <>
      <div className="task-section-head" id="benchmarks">
        <div className="task-section-eyebrow">
          {trendWindowDays}-day reporting activity · select a benchmark
        </div>
        <div className="task-section-title">
          Benchmarks <span className="meta">[{rows.length}]</span>
        </div>
      </div>
      <div className="benchmark-trend-table" role="table" aria-label="Trending benchmarks">
        <div className="benchmark-trend-head" role="row">
          <span role="columnheader">Trend</span>
          <span role="columnheader">Benchmark</span>
          <span role="columnheader">Best model</span>
          <span role="columnheader">Paper title</span>
          <span role="columnheader">Code</span>
          <span role="columnheader">Compare</span>
        </div>
        {visibleBenchmarkGroups.map(({ key, members }) => (
          <BenchmarkTrendRow
            key={key}
            listed={members}
            selectedId={selectedVariants[key]}
            onSelect={(id) => setSelectedVariants((prev) => ({ ...prev, [key]: id }))}
            taskSlug={taskSlug}
            trendWindowDays={trendWindowDays}
          />
        ))}
        </div>
      {benchmarkGroups.length > VISIBLE_GROUPS && (
        <button
          type="button"
          className="bench-show-more"
          onClick={() => setBenchmarksExpanded((v) => !v)}
        >
          {benchmarksExpanded
            ? "− show top 5"
            : `+ show ${hiddenBenchmarkCount} more benchmarks`}
        </button>
      )}
    </>
  );
}
