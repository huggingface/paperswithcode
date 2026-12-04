import React from "react";
import "./SubmissionsDashboard.css";
import { Inbox, Loader2, RefreshCw } from "lucide-react";

import { SubmissionCard } from "@/components/submissions/SubmissionCard";
import { SubmissionFilters } from "@/components/submissions/SubmissionFilters";
import { useSubmissionsList } from "@/components/submissions/useSubmissionsList";
import { getApiErrorMessage } from "@/lib/apiTransport";
import type { PendingEditStatus, PendingEditType } from "@/lib/pendingEdits";
import { cn } from "@/lib/utils";

export default function SubmissionsDashboard() {
  const [status, setStatus] = React.useState<PendingEditStatus | "all">("pending");
  const [editType, setEditType] = React.useState<PendingEditType | "all">("all");
  const [autoOnly, setAutoOnly] = React.useState(false);
  const { countsQuery, listQuery, submissions, statusCounts, totalCount } =
    useSubmissionsList(status, editType, autoOnly);

  return (
    <div className="page submissions-page">
      <div className="feed-header">
        <div>
          <h1 className="feed-title">
            Pending <em>Edits</em>
          </h1>
          <div className="feed-subtitle">
            Review submitted changes to paper metadata and benchmark results
          </div>
        </div>
        <button
          type="button"
          className="feedback-link"
          onClick={() => {
            countsQuery.refetch();
            listQuery.refetch();
          }}
          disabled={listQuery.isFetching || countsQuery.isFetching}
        >
          <RefreshCw className={cn((listQuery.isFetching || countsQuery.isFetching) && "spin")} size={14} />
          Refresh
        </button>
      </div>

      <SubmissionFilters
        status={status}
        onStatusChange={setStatus}
        statusCounts={statusCounts}
        autoOnly={autoOnly}
        onToggleAutoOnly={() => {
          setAutoOnly((value) => !value);
          if (!autoOnly) setStatus("approved");
        }}
        editType={editType}
        onEditTypeChange={setEditType}
      />

      <div>
        <div className="sort-bar submissions-sort-bar">
          <div>
            <div className="sort-options">
              <span className="results-count">
                {listQuery.isFetching ? "refreshing" : `${totalCount} submissions`}
              </span>
            </div>
          </div>
        </div>
        {listQuery.isLoading ? (
          <div className="submission-loading">
            <Loader2 className="spin" size={18} />
            <span>Loading submissions...</span>
          </div>
        ) : listQuery.isError ? (
          <div className="submission-empty submission-empty-warn" role="alert">
            <Inbox size={28} />
            <h2>Could not display submissions.</h2>
            <p>{getApiErrorMessage(listQuery.error, "The submissions response was invalid.")}</p>
          </div>
        ) : submissions.length === 0 ? (
          <div className="submission-empty">
            <Inbox size={28} />
            <h2>No pending submissions.</h2>
            <p>
              The SQL and curl fallback is still documented in{" "}
              <a
                href="https://github.com/huggingface/paperswithcode/blob/main/docs/operations.md"
                target="_blank"
                rel="noopener noreferrer"
              >
                operations.md
              </a>
              .
            </p>
          </div>
        ) : (
          <div className="submission-list">
            {submissions.map((submission) => (
              <SubmissionCard key={submission.id} submission={submission} />
            ))}
          </div>
        )}

        {submissions.length > 0 && (
          <div className="submission-pagination">
            <p>
              Showing {submissions.length} of {totalCount} submissions
            </p>
            {listQuery.hasNextPage && (
              <button
                type="button"
                className="feedback-link"
                onClick={() => listQuery.fetchNextPage()}
                disabled={listQuery.isFetching}
              >
                {listQuery.isFetchingNextPage && <Loader2 className="spin" size={14} />}
                Load more
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
