import { Fragment } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { researchQueries } from "@/lib/api/queries";
import { topicPath, topicTitle } from "@/lib/researchTopic";

/** "Featured in" the followed public topics this paper belongs to, so readers can follow them. */
export function PaperTopicsLine({ paperId }: { paperId: string | number }) {
  const { data: topics } = useQuery(researchQueries.paperTopics(paperId));
  if (!topics?.length) return null;
  return (
    <p className="paper-topics-line">
      <span className="paper-topics-label">Featured in</span>
      {topics.map((topic, index) => {
        const title = topicTitle(topic);
        return (
          <Fragment key={topic.id}>
            <Link to={topicPath(topic)} className="paper-topics-link" title={title}>
              {title}
            </Link>
            <span className="paper-topics-followers">
              {topic.followers} {topic.followers === 1 ? "follower" : "followers"}
              {index < topics.length - 1 && ","}
            </span>
          </Fragment>
        );
      })}
    </p>
  );
}
