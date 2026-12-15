import React, { useMemo, useState } from "react";
import "./PaperDetailView.css";
import { Link, useParams } from "react-router-dom";

import { PaperPreview } from "@/components/PaperPreview";
import { SotaBadges } from "@/components/SotaBadges";
import {
  assetUrl,
  isCodexAddEvalsEnabled,
  isCodexEnrichPaperEnabled,
  isNativePdfReaderEnabled,
  isPaperReaderChatEnabled,
  isStagingEnvironment,
} from "@/lib/apiUrl";
import { useAuth } from "@/lib/authContext";
import { usePreferences } from "@/lib/preferences";
import { paperEditSubmitMode } from "@/lib/contributorCapabilities";
import { toSotaRanks } from "@/lib/transform";
import { paperReaderRoute } from "@/lib/paperReader";
import { usePaperDetailPageModel } from "@/hooks/usePaperDetailPageModel";
import { usePaperEditState } from "@/hooks/usePaperEditState";
import { PAPER_EDIT_SECTION_LABELS, type PaperEditSection } from "@/lib/paperCuration";
import { Skeleton } from "@/components/ui/skeleton";

import { PaperActionRow } from "@/components/paper-detail/PaperActionRow";
import { PaperAuthors } from "@/components/paper-detail/PaperAuthors";
import { PaperDetailEditors } from "@/components/paper-detail/PaperDetailEditors";
import { PaperMetaLine } from "@/components/paper-detail/PaperMetaLine";
import { PaperNotIndexed } from "@/components/paper-detail/PaperNotIndexed";
import {
  PaperIntroducedBanner,
  PaperLineageBanner,
} from "@/components/paper-detail/PaperRelationBanners";
import { PaperResultsSection } from "@/components/paper-detail/PaperResultsSection";
import { PaperResourceSidebar } from "@/components/paper-detail/PaperResourceSidebar";
import { PaperMetadataSections } from "@/components/paper-detail/PaperMetadataSections";
import { PaperTitle } from "@/components/paper-detail/PaperTitle";
import { SignInToEditDialog } from "@/components/paper-detail/SignInToEditDialog";
import { PaperCurationHistory } from "@/components/paper-detail/PaperCurationHistory";
import {
  useFreshAuthEditRecovery,
  usePrimeCurationState,
} from "@/components/paper-detail/usePaperCurationEffects";
import { usePaperCopyActions } from "@/components/paper-detail/usePaperCopyActions";

const PaperDetailView: React.FC = () => {
  const { arxivId: rawArxivId } = useParams<{ arxivId: string }>();
  const { user } = useAuth();
  // Admins can save edits directly. Linked authors and everyone else go
  // through the pending-edit queue for admin review.
  const isAdmin = user?.is_admin ?? false;
  const { setHideClosedSourceEvals } = usePreferences();
  const isSignedIn = !!user;
  const editSubmitMode = paperEditSubmitMode(user);

  const {
    arxivId,
    evaluations,
    evaluationsByTask,
    evaluationsLoading,
    paper,
    paperError: error,
    paperLoading: isLoading,
    presentation,
    refetchEvaluations,
    refetchPaper: refetch,
    relatedQuery: relatedQ,
    versions,
    visibleEvaluations,
  } = usePaperDetailPageModel(rawArxivId, editSubmitMode);

  const { activeEditor, openEditor, setEditorOpen } = usePaperEditState();
  usePrimeCurationState(activeEditor, editSubmitMode, paper?.id);

  const [signInSection, setSignInSection] = useState<PaperEditSection | null>(null);
  useFreshAuthEditRecovery(user, Boolean(paper), openEditor);

  // Resolve whether the signed-in HF username matches one of the paper's
  // linked authors. Used to surface "you're an author" copy in the pending
  // edit notice; the backend re-checks this at submission time and records
  // `is_author = true` for future auto-approval rules.
  const isLinkedAuthor = useMemo(() => {
    if (!user || !paper?.author_links) return false;
    const me = user.username.toLowerCase();
    return paper.author_links.some(
      (a) =>
        Boolean(a.hf_username) && a.hf_username!.toLowerCase() === me,
    );
  }, [user, paper?.author_links]);

  const openEdit = (section: PaperEditSection): void => {
    if (!isSignedIn) {
      setSignInSection(section);
      return;
    }
    openEditor(section);
  };

  const {
    badgePaperId,
    badgeRanks,
    citationCopied,
    handleCopyCitation,
    handleCopyLeaderboardBadge,
  } = usePaperCopyActions(paper, presentation);

  // ── render ───────────────────────────────────────────────────────────────
  if (isLoading) {
    return (
      <div className="page">
        <Skeleton className="h-12 w-3/4 mb-4" />
        <Skeleton className="h-6 w-1/3 mb-8" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (error || !paper) {
    return <PaperNotIndexed arxivId={arxivId} isAdmin={isAdmin} onIndexed={() => refetch()} />;
  }

  if (!presentation) return null;
  const {
    allHfArtifactUrls,
    authorEntries,
    citationDisplay,
    hasIntroducedItems,
    hasLineageItems,
    hfArtifactViewer,
    numPages,
    paperSourceLabel,
    safeAbstractUrl,
  } = presentation;
  const candidateReaderRoute = paperReaderRoute(paper, arxivId);
  const readerRoute = candidateReaderRoute && isNativePdfReaderEnabled()
    && (!isStagingEnvironment() || isAdmin)
    ? candidateReaderRoute
    : null;
  const readerChatRoute = isPaperReaderChatEnabled() ? readerRoute : null;
  return (
    <div className="page">
      <div className="breadcrumb">
        <Link to="/">Trending</Link>
        <span className="sep">/</span>
        {paper.arxiv_id && safeAbstractUrl ? (
          <a
            className="breadcrumb-external"
            href={safeAbstractUrl}
            target="_blank"
            rel="noopener noreferrer"
            title="Open on arXiv"
          >
            {paperSourceLabel}
            <span aria-hidden="true">↗</span>
          </a>
        ) : (
          <span>{paperSourceLabel}</span>
        )}
      </div>

      <div className="detail-grid">
        <div>
          <div className="detail-hero">
            <div className="detail-hero-main">
              <PaperTitle
                title={paper.title}
                organizations={paper.organizations || []}
                onEditOrganizations={() => openEdit("organizations")}
              />
              <PaperMetaLine paper={paper} numPages={numPages} versions={versions} />
              <PaperAuthors authorEntries={authorEntries} authorCount={paper.authors.length} />
              <PaperActionRow
                paper={paper}
                presentation={presentation}
                readerRoute={readerRoute}
                isAdmin={isAdmin}
                isSignedIn={isSignedIn}
                onCopyBadge={badgeRanks.length > 0 ? handleCopyLeaderboardBadge : null}
                onEdit={openEdit}
                onRefetch={() => void refetch()}
              />

              {paper.leaderboard_ranks && paper.leaderboard_ranks.length > 0 && (
                <SotaBadges
                  wrap
                  paperHref={`/paper/${paper.arxiv_id || paper.id}`}
                  ranks={toSotaRanks(paper.leaderboard_ranks)}
                />
              )}
            </div>

            <div className="detail-hero-thumb detail-thumb-wrap">
              <PaperPreview
                paperId={paper.arxiv_id || paper.id}
                title={paper.title}
                thumbnailUrl={assetUrl(paper.thumbnail_url)}
                priority
              />
            </div>
          </div>

          {hasIntroducedItems && <PaperIntroducedBanner {...presentation} />}

          {hasLineageItems && <PaperLineageBanner {...presentation} />}

          <PaperMetadataSections
            canEdit
            onEditMethods={() => openEdit("methods")}
            onEditTasks={() => openEdit("tasks")}
            paper={paper}
            readerChatRoute={readerChatRoute}
          />
          <PaperResultsSection
            badgePaperId={badgePaperId}
            badgeRanks={badgeRanks}
            canEdit
            evaluationsByTask={evaluationsByTask}
            evaluationsLoading={evaluationsLoading}
            hiddenClosedSourceCount={(evaluations?.length ?? 0) - (visibleEvaluations?.length ?? 0)}
            isAdmin={isAdmin}
            onCopyBadge={handleCopyLeaderboardBadge}
            onEdit={() => openEdit("evaluations")}
            onRefresh={() => void refetchEvaluations()}
            onShowClosedSourceEvals={() => setHideClosedSourceEvals(false)}
            paper={paper}
            visibleEvaluationCount={visibleEvaluations?.length ?? 0}
          />
          {isAdmin && (isCodexEnrichPaperEnabled() || isCodexAddEvalsEnabled()) && (
            <PaperCurationHistory paperId={Number(paper.id)} />
          )}

        </div>

        <PaperResourceSidebar
          allHfArtifactUrls={allHfArtifactUrls}
          citationCopied={citationCopied}
          citationDisplay={citationDisplay}
          hfArtifactViewer={hfArtifactViewer}
          onCopyCitation={handleCopyCitation}
          onEditHfArtifacts={() => openEdit("hf_artifacts")}
          onEditRepositories={() => openEdit("repositories")}
          onEditXThreads={() => openEdit("x_threads")}
          paper={paper}
          relatedIsLoading={relatedQ.isLoading}
          relatedPapers={relatedQ.data}
          user={user}
        />
      </div>

      <PaperDetailEditors
        activeEditor={activeEditor}
        arxivId={arxivId}
        editSubmitMode={editSubmitMode}
        evaluations={evaluations ?? []}
        isAdmin={isAdmin}
        isLinkedAuthor={isLinkedAuthor}
        onOpenChange={setEditorOpen}
        paper={paper}
      />
      <SignInToEditDialog
        open={signInSection !== null}
        onOpenChange={(open) => {
          if (!open) setSignInSection(null);
        }}
        sectionLabel={
          signInSection ? PAPER_EDIT_SECTION_LABELS[signInSection] : "this paper"
        }
        returnTo={typeof window !== "undefined" ? window.location.pathname : "/"}
      />
    </div>
  );
};

export default PaperDetailView;
