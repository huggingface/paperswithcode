import { useEffect, useMemo } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useToast } from "@/hooks/use-toast";
import { submissionKeys } from "@/lib/api/queries";
import { submissionsApi } from "@/lib/api/submissions";
import { getApiErrorMessage } from "@/lib/apiTransport";
import type { PendingEditStatus, PendingEditType } from "@/lib/pendingEdits";

const PAGE_SIZE = 25;

/** The filtered submission pages plus per-status counts for the tabs. */
export function useSubmissionsList(
  status: PendingEditStatus | "all",
  editType: PendingEditType | "all",
  autoOnly: boolean,
) {
  const { toast } = useToast();
const filters = {
  edit_type: editType === "all" ? undefined : editType,
  reviewed_by_kind: autoOnly ? ("auto" as const) : undefined,
};
// Counts ignore the status tab, so switching tabs reuses them.
const countsQuery = useQuery({
  queryKey: submissionKeys.counts(editType, autoOnly),
  queryFn: async () => (await submissionsApi.list({ ...filters, status: "all", limit: 1 })).status_counts,
  staleTime: 30 * 1000,
});

const listQuery = useInfiniteQuery({
  queryKey: submissionKeys.list({ status, editType, autoOnly }),
  queryFn: ({ pageParam }) => submissionsApi.list({ ...filters, status, limit: PAGE_SIZE, offset: pageParam }),
  initialPageParam: 0,
  getNextPageParam: (page, pages) => {
    const loaded = pages.reduce((sum, { results }) => sum + results.length, 0);
    return page.results.length > 0 && loaded < page.count ? loaded : undefined;
  },
  retry: false,
});
const submissions = useMemo(
  () => listQuery.data?.pages.flatMap((page) => page.results) ?? [],
  [listQuery.data],
);

useEffect(() => {
  if (!listQuery.error) return;
  toast({
    title: "Could not load submissions",
    description: getApiErrorMessage(listQuery.error, "Failed to load pending paper edits."),
    variant: "destructive",
  });
}, [listQuery.error, toast]);

const counts = countsQuery.data;
const allCount = counts ? counts.pending + counts.approved + counts.rejected : undefined;
const statusCounts: Record<PendingEditStatus | "all", number | undefined> = {
  pending: counts?.pending,
  approved: counts?.approved,
  rejected: counts?.rejected,
  all: allCount,
};
const totalCount = listQuery.data?.pages[0]?.count ?? 0;

  return { countsQuery, listQuery, submissions, statusCounts, totalCount };
}
