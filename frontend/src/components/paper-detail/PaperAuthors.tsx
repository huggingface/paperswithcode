import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { AuthorAvatar } from "@/components/AuthorAvatar";
import type { PaperDetailPresentation } from "@/lib/paperDetailPresentation";

const authorLimit = 12;

interface PaperAuthorsProps {
  authorEntries: PaperDetailPresentation["authorEntries"];
  authorCount: number;
}

export function PaperAuthors({ authorEntries, authorCount }: PaperAuthorsProps) {
  const [showAllAuthors, setShowAllAuthors] = useState(false);
const visibleAuthors = showAllAuthors || authorEntries.length <= authorLimit
  ? authorEntries
  : authorEntries.slice(0, authorLimit);
  return (
    <div className="detail-authors">
      {visibleAuthors.map((a, i) => (
        <Fragment key={i}>
          {a.hf_username && (
            <AuthorAvatar className="detail-author-avatar" url={a.hf_avatar_url} />
          )}
          {a.id ? (
            <Link to={`/authors/${a.id}`}>{a.name}</Link>
          ) : a.hf_username ? (
            <a
              href={`https://huggingface.co/${a.hf_username}`}
              target="_blank"
              rel="noopener noreferrer"
              title={`@${a.hf_username} on Hugging Face`}
            >
              {a.name}
            </a>
          ) : (
            <a>{a.name}</a>
          )}
          {i < visibleAuthors.length - 1 ? ", " : ""}
        </Fragment>
      ))}
      {authorCount > authorLimit && (
        <button
          className="show-more-authors"
          onClick={() => setShowAllAuthors((v) => !v)}
          style={{
            marginLeft: 8,
            background: "none",
            border: "none",
            cursor: "pointer",
            color: "var(--accent-text)",
            fontFamily: "var(--mono)",
            fontSize: 12,
          }}
        >
          {showAllAuthors ? "show fewer" : `+${authorCount - authorLimit} more`}
        </button>
      )}
    </div>
  );
}
