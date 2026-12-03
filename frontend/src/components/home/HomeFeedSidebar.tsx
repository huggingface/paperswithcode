import React from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { McpShowcase } from "@/components/McpShowcase";
import { Skeleton } from "@/components/ui/skeleton";
import { catalogQueries } from "@/lib/api/queries";
import { taskPath } from "@/lib/routes";
import { displayTaskName } from "@/lib/transform";

const LinkSkeletons: React.FC = () => (
  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
    {Array.from({ length: 6 }).map((_, i) => (
      <Skeleton key={i} className="h-5 w-full" />
    ))}
  </div>
);

/** The home feed's sidebar: top tasks by paper count, tasks gaining momentum, and the MCP showcase. */
export const HomeFeedSidebar: React.FC = () => {
  const topTasks = useQuery(catalogQueries.topTasks(8));
  // Tasks whose share of recent papers is rising vs their baseline. Independent of Top Domains;
  // overlapping entries appear in both sections so neither list misrepresents its own signal.
  const trendingTasks = useQuery(catalogQueries.trendingTasks({ limit: 8, min_recent_papers: 10 }));

  return (
    <aside className="sidebar feed-sidebar">
      <div className="sidebar-section sidebar-section-top-domains">
        <div className="sidebar-label">Top Domains</div>
        {topTasks.isLoading && <LinkSkeletons />}
        <div className="sidebar-links">
          {topTasks.data?.map((task) => (
            <Link key={task.id} to={taskPath(task)} className="sidebar-link">
              {displayTaskName(task.name, task.slug)}
              {task.paper_count != null && <span className="count">{task.paper_count}</span>}
            </Link>
          ))}
          <Link to="/tasks" className="sidebar-link sidebar-link-more">
            all domains →
          </Link>
        </div>
      </div>

      <div className="sidebar-section sidebar-section-trending-domains">
        <div className="sidebar-label">Trending Domains</div>
        {trendingTasks.isLoading && <LinkSkeletons />}
        {trendingTasks.data?.results?.length === 0 && !trendingTasks.isLoading && (
          <div style={{ fontSize: 12, color: "var(--ink-faint)" }}>
            No domains gaining momentum right now.
          </div>
        )}
        <div className="sidebar-links">
          {trendingTasks.data?.results?.map((task) => (
            <Link key={task.id} to={taskPath(task)} className="sidebar-link">
              {displayTaskName(task.name, task.slug)}
              <span className="count">{task.share_lift.toFixed(1)}x</span>
            </Link>
          ))}
        </div>
      </div>

      <McpShowcase />
    </aside>
  );
};
