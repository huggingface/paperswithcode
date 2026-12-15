import { Link } from "react-router-dom";
import { Icon } from "@/components/Icon";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Paper } from "@/lib/api/papers.types";
import { isCodexEnrichPaperEnabled } from "@/lib/apiUrl";
import { mlInternReproduceUrl } from "@/lib/mlIntern";
import type { PaperEditSection } from "@/lib/paperCuration";
import type { PaperDetailPresentation } from "@/lib/paperDetailPresentation";
import { resetReaderSession } from "@/lib/paperReader";
import { CodexPaperJobDialog } from "./CodexPaperJobDialog";
import { EditableActionButton } from "./EditableActionButton";
import { PaperAgentEdits } from "./PaperAgentEdits";
import { SavePaperButton } from "./SavePaperButton";
import { TweetItButton } from "./TweetItButton";

function formatResourceLinkLabel(url: string, fallback: string): string {
  try {
    const parsed = new URL(url);
    const parts = parsed.pathname.replace(/\/$/, "").split("/").filter(Boolean);
    const slug = parts.at(-1);
    if (slug) return slug.replace(/[-_]+/g, " ");
    return parsed.hostname.replace(/^www\./, "");
  } catch {
    return fallback;
  }
}

interface PaperActionRowProps {
  paper: Paper;
  presentation: PaperDetailPresentation;
  /** The native reader route, or null where the reader is unavailable. */
  readerRoute: string | null;
  isAdmin: boolean;
  isSignedIn: boolean;
  /** Copies the live leaderboard badge Markdown, or null when the paper has no rank. */
  onCopyBadge: (() => void) | null;
  onEdit: (section: PaperEditSection) => void;
  onRefetch: () => void;
}

export function PaperActionRow({
  paper,
  presentation: { projectPages, safeAbstractUrl, safeConferenceUrl, safePdfUrl },
  readerRoute,
  isAdmin,
  isSignedIn,
  onCopyBadge,
  onEdit,
  onRefetch,
}: PaperActionRowProps) {
  return (
    <div className="action-row">
      {readerRoute ? (
        <Link
          className="action-btn"
          to={readerRoute}
          onClick={() => resetReaderSession(readerRoute)}
        >
          <Icon name="pdf" size={12} /> Read paper
          <span className="nav-new-badge" aria-hidden="true">New</span>
        </Link>
      ) : safePdfUrl ? (
        <a className="action-btn" href={safePdfUrl} target="_blank" rel="noopener noreferrer">
          <Icon name="pdf" size={12} /> View PDF
        </a>
      ) : null}
      {safeAbstractUrl && paper.source === "external" && (
        <EditableActionButton
          showEdit
          onEdit={() => onEdit("source_url")}
          editAriaLabel="Edit source URL"
        >
          <a
            className="action-btn-segment action-btn-main"
            href={safeAbstractUrl}
            target="_blank"
            rel="noopener noreferrer"
          >
            <Icon name="external" size={12} /> Source page
          </a>
        </EditableActionButton>
      )}
      {projectPages.length === 1 ? (
        <EditableActionButton
          showEdit
          onEdit={() => onEdit("project_pages")}
          editAriaLabel="Edit project pages"
        >
          <a
            className="action-btn-segment action-btn-main"
            href={projectPages[0].safeHref ?? undefined}
            target="_blank"
            rel="noopener noreferrer"
          >
            <Icon name="globe" size={12} /> Project page
          </a>
        </EditableActionButton>
      ) : null}
      {projectPages.length > 1 ? (
        <EditableActionButton
          showEdit
          onEdit={() => onEdit("project_pages")}
          editAriaLabel="Edit project pages"
        >
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="action-btn-segment action-btn-main"
              >
                <Icon name="globe" size={12} /> Project page
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="project-page-menu">
              {projectPages.map((page, index) => (
                <DropdownMenuItem key={page.url} asChild>
                  {page.safeHref ? (
                    <a href={page.safeHref} target="_blank" rel="noopener noreferrer">
                      {formatResourceLinkLabel(page.url, `Project page ${index + 1}`)}
                    </a>
                  ) : (
                    <span>{formatResourceLinkLabel(page.url, `Project page ${index + 1}`)}</span>
                  )}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </EditableActionButton>
      ) : null}
      {projectPages.length === 0 && isSignedIn ? (
        <button
          type="button"
          className="action-btn"
          onClick={() => onEdit("project_pages")}
          title="Add project page"
        >
          <Icon name="globe" size={12} /> Add project page
        </button>
      ) : null}
      {safeConferenceUrl && (
        <a className="action-btn" href={safeConferenceUrl} target="_blank" rel="noopener noreferrer">
          <Icon name="external" size={12} /> Conference
        </a>
      )}
      {onCopyBadge && (
        <button
          type="button"
          className="action-btn"
          onClick={onCopyBadge}
          title="Copy live leaderboard badges for your repository README"
        >
          <Icon name="copy" size={12} /> Copy README badge
        </button>
      )}
      <a
        className="action-btn"
        href={mlInternReproduceUrl(paper.title, paper.arxiv_id)}
        target="_blank"
        rel="noopener noreferrer"
        title="Ask Hugging Face ML Intern to reproduce this paper"
      >
        <span className="ml-intern-icon"><Icon name="robot" size={12} /></span> Reproduce with ML Intern
      </a>
      <PaperAgentEdits paperId={Number(paper.id)} />
      {isAdmin && isCodexEnrichPaperEnabled() && (
        <CodexPaperJobDialog
          kind="enrich-paper"
          triggerClassName="action-btn"
          paperId={Number(paper.id)}
          paperTitle={paper.title}
          onComplete={onRefetch}
        />
      )}
      <SavePaperButton paperId={paper.id} />
      {isAdmin && <TweetItButton paperId={Number(paper.id)} />}
      {isAdmin && (
        <button
          type="button"
          className="action-btn"
          onClick={() => onEdit("document_type")}
          title="Set the type shown in this paper's search title"
        >
          <Icon name="pencil" size={12} />
          {paper.document_type ?? "Document type"}
        </button>
      )}
    </div>
  );
}
