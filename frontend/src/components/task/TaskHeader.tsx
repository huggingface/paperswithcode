import React from "react";
import { Link } from "react-router-dom";
import ResearchFollowButton from "@/components/ResearchFollowButton";
import MarkdownText from "@/components/MarkdownText";
import type { Area, RecommendedFramework, Task } from "@/lib/api/catalog.types";
import { assetUrl } from "@/lib/apiUrl";
import { formatStarCount } from "@/lib/frameworks";
import { taskPath } from "@/lib/routes";
import { slugify } from "@/lib/slug";
import { displayTaskName } from "@/lib/transform";
import type { TaskPagePresentation } from "./taskPagePresentation";

export const RecommendedFrameworkLinks: React.FC<{
  frameworks: RecommendedFramework[];
}> = ({ frameworks }) => {
  if (frameworks.length === 0) return null;

  return (
    <div className="task-framework-links">
      <span className="task-framework-links-label">Recommended frameworks</span>
      {frameworks.map((framework) => (
        <Link
          key={framework.framework_id}
          to={`/papers?framework=${encodeURIComponent(framework.framework_slug)}`}
          className="task-framework-link"
        >
          <span>{framework.framework_name}</span>
          <span className="task-framework-link-stars">
            ★ {formatStarCount(framework.num_stars)}
          </span>
        </Link>
      ))}
    </div>
  );
};

export const TaskBreadcrumb: React.FC<{
  task: Task;
  area?: Area;
  parents: Task[];
}> = ({ task, area, parents }) => (
  <nav className="breadcrumb" aria-label="Breadcrumb">
    <Link to="/tasks">Tasks</Link>
    {area && (
      <>
        <span className="sep">/</span>
        <Link to={`/tasks#area-${slugify(area.name)}`}>{area.name}</Link>
      </>
    )}
    {[...parents].reverse().map((parent) => (
      <React.Fragment key={parent.id}>
        <span className="sep">/</span>
        <Link to={taskPath(parent)}>
          {displayTaskName(parent.name, parent.slug)}
        </Link>
      </React.Fragment>
    ))}
    <span className="sep">/</span>
    <span style={{ color: "var(--accent-text)" }}>
      {displayTaskName(task.name, task.slug)}
    </span>
  </nav>
);

interface TaskHeroProps {
  task: Task;
  presentation: TaskPagePresentation;
  benchmarkCount: number;
  methodCount: number;
  recommendedFrameworks: RecommendedFramework[];
}

export function TaskHero({
  task,
  presentation,
  benchmarkCount,
  methodCount,
  recommendedFrameworks,
}: TaskHeroProps) {
  const taskName = displayTaskName(task.name, task.slug);
  return (
    <div
      className={
        task.image_url
          ? `task-hero-grid${presentation.wideHero ? " task-hero-grid--wide" : ""}`
          : undefined
      }
    >
      <div>
        <div style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--accent-text)", letterSpacing: "0.1em", marginBottom: 8 }}>
          TASK
        </div>
        <h1 className="domain-mega-title">{taskName}</h1>
        <ResearchFollowButton kind="task" entityId={task.id} showFollowers />
        {task.description && (
          <MarkdownText className="task-explainer" text={task.description} />
        )}
        <div className="task-quickstats">
          <span>
            <span className="num">{(task.paper_count ?? 0).toLocaleString()}</span>PAPERS
          </span>
          <span>
            <span className="num">{benchmarkCount}</span>BENCHMARKS
          </span>
          <span>
            <span className="num">{methodCount}+</span>METHODS USED
          </span>
        </div>
        <RecommendedFrameworkLinks frameworks={recommendedFrameworks} />
      </div>
      {task.image_url && (
        <figure
          className={`task-figure-card${presentation.compactFigure ? " task-figure-card--compact" : ""}`}
        >
          <div className="task-figure-img-wrap">
            <img
              className="task-figure-img"
              src={assetUrl(task.image_url) ?? undefined}
              alt={`${taskName} schematic`}
              onError={(e) => {
                (e.currentTarget.parentElement?.parentElement as HTMLElement | null)?.style.setProperty("display", "none");
              }}
            />
          </div>
          <figcaption>
            Figure · {taskName}
            {task.image_credit && (
              <>
                <br />
                <MarkdownText className="task-image-credit" text={task.image_credit} />
              </>
            )}
          </figcaption>
        </figure>
      )}
    </div>
  );
}
