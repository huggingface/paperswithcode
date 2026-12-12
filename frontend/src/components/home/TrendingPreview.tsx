import { Link, useSearchParams } from "react-router-dom";
import { usePaperFeedQuery } from "@/hooks/usePapers";
import { trendingFeed } from "@/lib/api/trendingFeed";
import { readHomepagePaperDateRange } from "@/lib/paperDateRange";

export function FeedHeader() {
  return (
    <div className="feed-header">
      <div>
        <h1 className="feed-title">Trending <em>Research</em></h1>
        <div className="feed-subtitle">Curated daily from arXiv and Hugging Face</div>
      </div>
    </div>
  );
}

/** Keep the first papers usable while the full feed's route modules load. */
export function TrendingPreview() {
  const [params] = useSearchParams();
  const feed = trendingFeed(readHomepagePaperDateRange(params));
  const query = usePaperFeedQuery(feed.queryKey, pageParam => feed.queryFn({ pageParam }));
  return (
    <div className="page">
      <FeedHeader />
      <div className="layout-with-sidebar">
        <div className="sidebar feed-sidebar" aria-hidden="true" />
        <div className="feed-main">
          {query.isLoading && <div role="status">Loading trending papers…</div>}
          {query.isError && <button onClick={() => void query.refetch()}>Retry loading papers</button>}
          {query.data?.pages[0]?.results.map(({ paper }) => (
            <article key={paper.id} className="paper-body-main">
              <h3 className="paper-title">
                <Link to={`/paper/${paper.arxiv_id || paper.id}`}>{paper.title}</Link>
              </h3>
              <p className="paper-authors">{paper.authors.slice(0, 3).join(", ")}</p>
            </article>
          ))}
        </div>
      </div>
    </div>
  );
}
