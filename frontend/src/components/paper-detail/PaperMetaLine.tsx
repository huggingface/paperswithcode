import { useNavigate } from "react-router-dom";
import { PaperTrendingPill } from "@/components/PaperTrendingPill";
import type { Paper } from "@/lib/api/papers.types";
import { stripArxivVersion } from "@/lib/utils";

function formatLongDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
  } catch {
    return "—";
  }
}

interface PaperMetaLineProps {
  paper: Paper;
  numPages: number | null;
  versions: Paper[];
}

export function PaperMetaLine({ paper, numPages, versions }: PaperMetaLineProps) {
  const navigate = useNavigate();
  return (
    <div className="detail-meta">
      {paper.trending_rank != null && (
        <>
          <PaperTrendingPill rank={paper.trending_rank} />
          <span>·</span>
        </>
      )}
      <span>Submitted {formatLongDate(paper.published)}</span>
      {numPages && (
        <>
          <span>·</span>
          <span>{numPages} pages</span>
        </>
      )}
      {paper.citation_count != null && (
        <>
          <span>·</span>
          <span>{paper.citation_count.toLocaleString()} citations</span>
        </>
      )}
      {(paper.proceeding || paper.conference_slug) && (
        <>
          <span>·</span>
          {paper.conference_slug ? (
            <a
              href={`/conferences/${paper.conference_slug}`}
              target="_blank"
              rel="noopener noreferrer"
              style={{ color: "var(--accent-text)" }}
            >
              {(paper.proceeding || paper.conference_name || "").replace(/\s+\d{1,2}$/, "")}
            </a>
          ) : (
            <span>{paper.proceeding!.replace(/\s+\d{1,2}$/, "")}</span>
          )}
        </>
      )}
      {versions.length > 1 && (
        <>
          <span>·</span>
          <select
            className="version-select"
            value={paper.version}
            onChange={(e) => {
              const v = e.target.value;
              if (!paper.arxiv_id) return;
              navigate(`/paper/${stripArxivVersion(paper.arxiv_id)}${v ? `?version=${v}` : ""}`);
            }}
          >
            {versions.map((v) => (
              <option key={v.version} value={v.version}>
                {v.version} — {formatLongDate(v.published)}
              </option>
            ))}
          </select>
        </>
      )}
    </div>
  );
}
