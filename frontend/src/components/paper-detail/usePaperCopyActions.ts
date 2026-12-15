import { copyText, useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import { useToast } from "@/hooks/use-toast";
import type { Paper } from "@/lib/api/papers.types";
import { leaderboardBadgeMarkdown } from "@/lib/leaderboardBadges";
import type { PaperDetailPresentation } from "@/lib/paperDetailPresentation";

/** Copy the BibTeX citation or the leaderboard badge Markdown, with toasts. */
export function usePaperCopyActions(
  paper: Paper | undefined,
  presentation: PaperDetailPresentation | null,
) {
  const { toast } = useToast();
  const citationCopy = presentation?.citationCopy ?? "";
  const copyableRanks = presentation?.copyableRanks ?? [];
  const badgePaperId = paper ? paper.arxiv_id || paper.id : "";

  const { copied: citationCopied, copy: copyCitation } = useCopyToClipboard(1500);

  const handleCopyCitation = async () => {
    if (!citationCopy) return;
    if (await copyCitation(citationCopy)) {
      toast({ title: "Citation copied", description: "BibTeX entry copied to clipboard." });
    } else {
      toast({
        title: "Copy failed",
        description: "Could not access the clipboard. Please copy manually.",
        variant: "destructive",
      });
    }
  };

  const handleCopyLeaderboardBadge = async () => {
    if (!badgePaperId) return;
    const markdown = leaderboardBadgeMarkdown(badgePaperId, copyableRanks);
    if (!markdown) return;
    if (await copyText(markdown)) {
      toast({
        title: "PwC badges copied",
        description: "Each badge follows its current leaderboard result.",
      });
    } else {
      toast({
        title: "Copy failed",
        description: "Could not access the clipboard. Please try again.",
        variant: "destructive",
      });
    }
  };

  return {
    badgePaperId,
    badgeRanks: copyableRanks,
    citationCopied,
    handleCopyCitation,
    handleCopyLeaderboardBadge,
  };
}
