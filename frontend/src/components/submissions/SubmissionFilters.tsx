import {
  EDIT_TYPE_META,
  type PendingEditStatus,
  type PendingEditType,
} from "@/lib/pendingEdits";
import { cn } from "@/lib/utils";

const STATUS_FILTERS: Array<PendingEditStatus | "all"> = ["pending", "approved", "rejected", "all"];
const EDIT_TYPE_FILTERS = ["all", ...Object.keys(EDIT_TYPE_META)] as Array<PendingEditType | "all">;

interface SubmissionFiltersProps {
  status: PendingEditStatus | "all";
  onStatusChange: (status: PendingEditStatus | "all") => void;
  statusCounts: Record<PendingEditStatus | "all", number | undefined>;
  autoOnly: boolean;
  onToggleAutoOnly: () => void;
  editType: PendingEditType | "all";
  onEditTypeChange: (editType: PendingEditType | "all") => void;
}

export function SubmissionFilters({
  status,
  onStatusChange,
  statusCounts,
  autoOnly,
  onToggleAutoOnly,
  editType,
  onEditTypeChange,
}: SubmissionFiltersProps) {
  return (
    <div className="submissions-filter-panel">
      <div className="submission-filter-block">
        <div className="sidebar-label">Status</div>
        <div className="period-switch submissions-status-switch">
          {STATUS_FILTERS.map((item) => (
            <button
              key={item}
              type="button"
              className={cn("period-btn", status === item && "active")}
              onClick={() => onStatusChange(item)}
            >
              {item}
              {statusCounts[item] != null && <span className="submission-count">{statusCounts[item]}</span>}
            </button>
          ))}
          <button
            type="button"
            className={cn("period-btn", autoOnly && "active")}
            onClick={onToggleAutoOnly}
          >
            auto-applied only
          </button>
        </div>
      </div>
      <div className="submission-filter-block">
        <div className="sidebar-label">Edit Type</div>
        <div className="sort-options submissions-type-options">
          {EDIT_TYPE_FILTERS.map((item) => (
            <button
              key={item}
              type="button"
              className={cn("sort-btn", editType === item && "active")}
              onClick={() => onEditTypeChange(item)}
            >
              {item === "all" ? "all" : EDIT_TYPE_META[item].label}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
