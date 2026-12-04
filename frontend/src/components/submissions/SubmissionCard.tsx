import { CheckCircle2, Loader2, Undo2, XCircle } from "lucide-react";
import PendingEditDiff from "@/components/submissions/PendingEditDiff";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { EDIT_TYPE_META, type PendingPaperEdit } from "@/lib/pendingEdits";
import { cn } from "@/lib/utils";
import { formatLabel, formatRelativeTime, initialsFor, statusClass } from "./submissionFormat";
import { useSubmissionReview } from "./useSubmissionReview";

export function SubmissionCard({ submission }: { submission: PendingPaperEdit }) {
  const paper = submission.paper;
  const paperId = submission.paper_id;
  const isDirectorySuggestion = paperId === null;
  const isAdministrativeSuggestion = EDIT_TYPE_META[submission.edit_type].administrative;
  const directoryLabels = EDIT_TYPE_META[submission.edit_type].directory ?? {
    title: "Taxonomy directory",
    subtitle: "Directory suggestion",
  };
  const routeIdentifier = isDirectorySuggestion ? null : paper?.arxiv_id || String(paperId);
  const paperTitle = isDirectorySuggestion
    ? directoryLabels.title
    : paper?.title || `Paper #${paperId}`;
  const avatarUrl = `https://huggingface.co/${encodeURIComponent(submission.hf_username)}/avatar`;
  const isPending = submission.status === "pending";
  const showSubmitterVisibleReason =
    !!submission.user_review_reason &&
    submission.user_review_reason.trim() !== submission.admin_note?.trim();

  const { approveMutation, rejectMutation, revertMutation, confirmBulkRevert, isReverting } =
    useSubmissionReview(submission, paperTitle);

  const isAutoApplied = submission.reviewed_by_kind === "auto";
  const canRevert = isAutoApplied && !!submission.catalog_event_id;
  const isApproving = approveMutation.isPending;
  const isRejecting = rejectMutation.isPending;
  const isMutating = isApproving || isRejecting;

  return (
    <article id={`submission-${submission.id}`} className="submission-card">
      <header className="submission-card-header">
        <div className="submission-card-top">
          <div>
            {routeIdentifier ? (
              <a
                href={`/paper/${encodeURIComponent(routeIdentifier)}`}
                target="_blank"
                rel="noopener noreferrer"
                className="submission-title"
              >
                {paperTitle}
              </a>
            ) : (
              <div className="submission-title">{paperTitle}</div>
            )}
            <div className="submission-meta">
              <span>#{submission.id}</span>
              <span>
                {isDirectorySuggestion
                  ? directoryLabels.subtitle
                  : `Paper #${submission.paper_id}`}
              </span>
              <span>{formatRelativeTime(submission.created_at)}</span>
            </div>
          </div>
          <div className="submission-badges">
            <span className="submission-pill">{formatLabel(submission.edit_type)}</span>
            {isAutoApplied && <span className="submission-pill">Auto-applied</span>}
            {submission.is_author && (
              <span className="submission-pill author">Linked author</span>
            )}
            <span className={cn("submission-pill status", statusClass(submission.status))}>
              {submission.status}
            </span>
          </div>
        </div>

        <a
          href={`https://huggingface.co/${encodeURIComponent(submission.hf_username)}`}
          target="_blank"
          rel="noopener noreferrer"
          className="submission-user"
        >
          <Avatar className="h-6 w-6">
            <AvatarImage src={avatarUrl} alt={submission.hf_username} />
            <AvatarFallback className="text-[10px]">{initialsFor(submission.hf_username)}</AvatarFallback>
          </Avatar>
          <span>@{submission.hf_username}</span>
        </a>
      </header>

      <div className="submission-diff">
        <PendingEditDiff
          edit={submission}
        />
      </div>

      {submission.conflict_payload && (
        <div className="submission-empty submission-empty-warn">
          Canonical state changed after this submission. Review the conflict before deciding.
          <pre>{JSON.stringify(submission.conflict_payload, null, 2)}</pre>
        </div>
      )}
      <footer className="submission-actions">
        {isPending ? (
          <>
            <div className="submission-action-buttons">
              <button
                type="button"
                onClick={() => rejectMutation.mutate()}
                disabled={isMutating}
                className="submission-action-btn reject"
              >
                {isRejecting ? <Loader2 className="spin" size={14} /> : <XCircle size={14} />}
                Reject
              </button>
              <button
                type="button"
                onClick={() => approveMutation.mutate()}
                disabled={isMutating}
                className="submission-action-btn approve"
              >
                {isApproving ? <Loader2 className="spin" size={14} /> : <CheckCircle2 size={14} />}
                Approve
              </button>
            </div>
          </>
        ) : (
          <div className="submission-reviewed">
            <span>
              Reviewed by <strong>{submission.reviewed_by || "unknown"}</strong>
              {submission.reviewed_at ? ` ${formatRelativeTime(submission.reviewed_at)}` : ""}
            </span>
            {submission.admin_note && (
              <span>
                Admin note: <strong>{submission.admin_note}</strong>
              </span>
            )}
            {showSubmitterVisibleReason && (
              <span>Submitter-visible reason: <strong>{submission.user_review_reason}</strong></span>
            )}
            {canRevert && (
              <div className="submission-action-buttons">
                <button
                  type="button"
                  onClick={() => revertMutation.mutate()}
                  disabled={isReverting}
                  className="submission-action-btn reject"
                >
                  {revertMutation.isPending ? <Loader2 className="spin" size={14} /> : <Undo2 size={14} />}
                  Revert this edit
                </button>
                {submission.hf_subject && (
                  <>
                    <button
                      type="button"
                      onClick={() => confirmBulkRevert(false)}
                      disabled={isReverting}
                      className="submission-action-btn reject"
                    >
                      Revert all by @{submission.hf_username}
                    </button>
                    <button
                      type="button"
                      onClick={() => confirmBulkRevert(true)}
                      disabled={isReverting}
                      className="submission-action-btn reject"
                    >
                      Revert all and suspend
                    </button>
                  </>
                )}
              </div>
            )}
            {submission.applied_payload && (
              <details>
                <summary>
                  {isAdministrativeSuggestion ? "Reviewed payload" : "Applied payload"}
                </summary>
                <pre>{JSON.stringify(submission.applied_payload, null, 2)}</pre>
              </details>
            )}
            {submission.result_entity_type && (
              <span>
                Created/applied: <strong>{submission.result_entity_type} #{submission.result_entity_id}</strong>
              </span>
            )}
          </div>
        )}
      </footer>
    </article>
  );
}
