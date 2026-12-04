import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { Dataset, Task } from "@/lib/api/catalog.types";
import { benchmarkPath, taskPath } from "@/lib/routes";
import { displayTaskName } from "@/lib/transform";

const SUBTASK_BENCH_PREVIEW = 3;

interface TaskSubtaskListProps {
  subtasks: Task[];
  benchmarksById: Map<string, Dataset[]>;
  spaced: boolean;
}

export function TaskSubtaskList({ subtasks, benchmarksById, spaced }: TaskSubtaskListProps) {
  const navigate = useNavigate();
  const [expandedSubtasks, setExpandedSubtasks] = useState<Set<string>>(() => new Set());
const toggleSubtaskExpanded = (subtaskId: string) => {
  setExpandedSubtasks((prev) => {
    const next = new Set(prev);
    if (next.has(subtaskId)) next.delete(subtaskId);
    else next.add(subtaskId);
    return next;
  });
};
  const hasVisibleSubtaskBenchmarks = subtasks.some(
    (s) => (benchmarksById.get(s.id) || []).length > 0,
  );
  return (
    <>
      <div
        className="task-section-head"
        style={spaced ? { marginTop: 36 } : undefined}
      >
        <div className="task-section-eyebrow">
          {hasVisibleSubtaskBenchmarks ? "Benchmarks by capability" : "Task hierarchy"}
        </div>
        <div className="task-section-title">
          Subtasks <span className="meta">[{subtasks.length}]</span>
        </div>
      </div>
      <div className="subtask-grid">
        {subtasks.map((s) => {
          const subDatasets = benchmarksById.get(s.id) || [];
          const isExpanded = expandedSubtasks.has(s.id);
          const visibleDatasets = isExpanded
            ? subDatasets
            : subDatasets.slice(0, SUBTASK_BENCH_PREVIEW);
          const remaining = subDatasets.length - SUBTASK_BENCH_PREVIEW;
          return (
            <div key={s.id} className="subtask-section">
              <div className="subtask-head">
                <Link to={taskPath(s)} className="subtask-head-name">
                  {displayTaskName(s.name, s.slug)}
                </Link>
                <span className="subtask-head-meta">
                  {subDatasets.length > 0
                    ? `[${subDatasets.length} benchmark${subDatasets.length === 1 ? "" : "s"}]`
                    : `[${(s.paper_count ?? 0).toLocaleString()} papers]`}
                </span>
              </div>
              {visibleDatasets.length > 0 ? (
                visibleDatasets.map((d, i) => (
                  <div
                    key={d.id}
                    className="bench-row"
                    onClick={() => navigate(benchmarkPath(d, { task: String(s.slug || s.id) }))}
                  >
                    <div className="bench-row-num">{String(i + 1).padStart(2, "0")}</div>
                    <div className="bench-row-main">
                      <div className="bench-row-name">{d.name}</div>
                      <div className="bench-row-sub">
                        {d.paper_count != null && (
                          <span>
                            <strong>{d.paper_count}</strong> ENTRIES
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="bench-row-arrow">→</div>
                  </div>
                ))
              ) : (
                <Link to={taskPath(s)} className="subtask-summary">
                  <span>{(s.paper_count ?? 0).toLocaleString()} papers</span>
                  {s.description && (
                    <span className="subtask-summary-desc">{s.description}</span>
                  )}
                </Link>
              )}
              {remaining > 0 && (
                <button
                  type="button"
                  className="bench-show-more"
                  onClick={() => toggleSubtaskExpanded(s.id)}
                >
                  {isExpanded
                    ? `− show top ${SUBTASK_BENCH_PREVIEW}`
                    : `+ show ${remaining} more benchmark${remaining === 1 ? "" : "s"}`}
                </button>
              )}
            </div>
          );
        })}
      </div>
    </>
  );
}
