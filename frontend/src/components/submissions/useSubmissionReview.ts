import { useCallback } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useToast } from "@/hooks/use-toast";
import { catalogApi } from "@/lib/api/catalog";
import {
  evaluationChange,
  invalidatePaperDetails,
  invalidatePaperFeeds,
  refreshEvaluationQueries,
} from "@/lib/api/cacheSync";
import { submissionKeys } from "@/lib/api/queries";
import { submissionsApi } from "@/lib/api/submissions";
import { getApiErrorMessage } from "@/lib/apiTransport";
import { EDIT_TYPE_META, type PendingPaperEdit } from "@/lib/pendingEdits";
import { formatLabel } from "./submissionFormat";

/**
 * Approve, reject, or revert one submission, refreshing the caches the
 * review touches and toasting the outcome.
 */
export function useSubmissionReview(submission: PendingPaperEdit, paperTitle: string) {
  const paper = submission.paper;
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const isAdministrativeSuggestion = EDIT_TYPE_META[submission.edit_type].administrative;

  const invalidateAfterReview = useCallback(
    (reviewed: PendingPaperEdit) => {
      queryClient.invalidateQueries({ queryKey: submissionKeys.pendingEdits });
      if (reviewed.paper_id != null && reviewed.edit_type !== "evaluations") {
        invalidatePaperDetails(queryClient, [String(reviewed.paper_id), paper?.arxiv_id]);
      }
    },
    [paper?.arxiv_id, queryClient],
  );

  const approveMutation = useMutation<PendingPaperEdit, unknown, void>({
    mutationFn: () => submissionsApi.approve(submission.id),
    onSuccess: (reviewed) => {
      invalidateAfterReview(reviewed);
      if (reviewed.edit_type === "evaluations" && reviewed.paper_id != null) {
        refreshEvaluationQueries(queryClient, evaluationChange(
          String(reviewed.paper_id),
          reviewed.current_payload?.evaluations ?? [],
          reviewed.proposed_payload.operations,
          paper?.arxiv_id ?? undefined,
        ));
      } else if (reviewed.paper_id != null && !isAdministrativeSuggestion) {
        invalidatePaperFeeds(queryClient);
      }
      toast({
        title: "Submission approved",
        description: isAdministrativeSuggestion
          ? `Marked ${formatLabel(submission.edit_type)} suggestion as approved. No catalog changes were applied.`
          : `Applied ${formatLabel(submission.edit_type)} changes for ${paperTitle}.`,
      });
    },
    onError: (error) => {
      toast({
        title: "Could not approve submission",
        description: getApiErrorMessage(error, "Approval failed. Please try again."),
        variant: "destructive",
      });
    },
  });

  const rejectMutation = useMutation<PendingPaperEdit, unknown, void>({
    mutationFn: () => submissionsApi.reject(submission.id),
    onSuccess: (reviewed) => {
      invalidateAfterReview(reviewed);
      toast({
        title: "Submission rejected",
        description: `Rejected ${formatLabel(submission.edit_type)} changes for ${paperTitle}.`,
      });
    },
    onError: (error) => {
      toast({
        title: "Could not reject submission",
        description: getApiErrorMessage(error, "Rejection failed. Please try again."),
        variant: "destructive",
      });
    },
  });

  const revertMutation = useMutation<unknown, unknown, void>({
    mutationFn: () => catalogApi.rollbackEvent(submission.catalog_event_id as string),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: submissionKeys.pendingEdits });
      if (submission.paper_id != null) {
        invalidatePaperDetails(queryClient, [String(submission.paper_id), paper?.arxiv_id]);
        invalidatePaperFeeds(queryClient);
      }
      toast({ title: "Edit reverted", description: `Restored ${paperTitle} to its previous state.` });
    },
    onError: (error) => {
      toast({
        title: "Could not revert edit",
        description: getApiErrorMessage(error, "The paper changed after this edit, or it was already reverted."),
        variant: "destructive",
      });
    },
  });

  const bulkRevertMutation = useMutation<
    { reverted: number; skipped: unknown[] },
    unknown,
    boolean
  >({
    mutationFn: (suspend) =>
      submissionsApi.revertAutoApproved(submission.hf_subject as string, { suspend }),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: submissionKeys.pendingEdits });
      invalidatePaperFeeds(queryClient);
      toast({
        title: `Reverted ${result.reverted} edits by @${submission.hf_username}`,
        description: result.skipped.length
          ? `${result.skipped.length} were skipped because the paper changed since.`
          : undefined,
      });
    },
    onError: (error) => {
      toast({
        title: "Could not revert edits",
        description: getApiErrorMessage(error, "Bulk revert failed. Please try again."),
        variant: "destructive",
      });
    },
  });

  const confirmBulkRevert = (suspend: boolean) => {
    const message = `Revert every edit @${submission.hf_username} had auto-applied in the last 7 days${suspend ? " and suspend the account" : ""}?`;
    if (window.confirm(message)) bulkRevertMutation.mutate(suspend);
  };

  return {
    approveMutation,
    rejectMutation,
    revertMutation,
    confirmBulkRevert,
    isReverting: revertMutation.isPending || bulkRevertMutation.isPending,
  };
}
