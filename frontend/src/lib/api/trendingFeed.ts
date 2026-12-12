import { papersApi } from "@/lib/api/papers";
import { FIVE_MINUTES, paperFeedKeys } from "@/lib/api/queries";
import type { PaperDateRangeValue } from "@/lib/paperDateRange";

export function trendingFeed(range: PaperDateRangeValue) {
  const filters = { start_date: range.startDate, end_date: range.endDate };
  return {
    queryKey: paperFeedKeys.trending(filters),
    initialPageParam: 1,
    staleTime: FIVE_MINUTES,
    queryFn: async ({ pageParam }: { pageParam: number }) => {
      const page = await papersApi.list({
        ...filters, page: pageParam, page_size: 30, include_resources: true,
        order_by: "trending", order_dir: "desc", latest_only: true,
      });
      return { results: page.results.map(paper => ({ paper })), next_page: page.next_page };
    },
  };
}
