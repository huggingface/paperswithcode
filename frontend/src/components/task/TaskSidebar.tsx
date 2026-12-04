import { Link } from "react-router-dom";
import { MethodChip } from "@/components/Chips";
import TaskReadingPath from "@/components/TaskReadingPath";
import type { Task } from "@/lib/api/catalog.types";
import { taskPath } from "@/lib/routes";
import { displayTaskName } from "@/lib/transform";
import type { commonMethodsOf } from "./taskPageData";

interface TaskSidebarProps {
  task: Task;
  sisters: Task[];
  showSisters: boolean;
  commonMethods: ReturnType<typeof commonMethodsOf>;
}

export function TaskSidebar({ task, sisters, showSisters, commonMethods }: TaskSidebarProps) {
  return (
    <aside className="task-side">
      <TaskReadingPath taskId={task.slug || task.id} label="00/" />

      {sisters.length > 0 && showSisters && (
        <div className="side-block">
          <div className="side-block-num">01/</div>
          <div className="side-block-label">Sister Tasks</div>
          {sisters.slice(0, 8).map((s) => (
            <Link key={s.id} to={taskPath(s)} className="side-link-row">
              <span>{displayTaskName(s.name, s.slug)}</span>
              {s.paper_count != null && <span className="count">{s.paper_count.toLocaleString()}</span>}
            </Link>
          ))}
        </div>
      )}

      {commonMethods.length > 0 && (
        <div className="side-block">
          <div className="side-block-num">02/</div>
          <div className="side-block-label">Common Methods</div>
          {commonMethods.map((m) => (
            <div key={m.id} className="side-method-row">
              <MethodChip method={{ slug: m.slug, name: m.name }} />
              <span className="num">·{m.count}</span>
            </div>
          ))}
        </div>
      )}
    </aside>
  );
}
