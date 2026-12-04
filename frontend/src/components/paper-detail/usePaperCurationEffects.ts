import { useEffect, useRef } from "react";
import { useToast } from "@/hooks/use-toast";
import { evaluationsApi } from "@/lib/api/evaluations";
import { papersApi } from "@/lib/api/papers";
import type { AuthUser } from "@/lib/authContext";
import {
  FRESH_AUTH_EDIT_KEY,
  isPaperEditSection,
  type PaperEditSection,
} from "@/lib/paperCuration";

/** Warm the curation state an open direct-edit dialog will submit against. */
export function usePrimeCurationState(
  activeEditor: PaperEditSection | null,
  editSubmitMode: "direct" | "pending",
  paperId: string | undefined,
) {
  useEffect(() => {
    if (editSubmitMode !== "direct" || !paperId) return;
    if (activeEditor && activeEditor !== "evaluations") {
      void papersApi
        .primeCurationState(paperId)
        .catch(() => undefined);
    }
    if (activeEditor === "evaluations") {
      void evaluationsApi
        .primeCurationState(paperId)
        .catch(() => undefined);
    }
  }, [activeEditor, editSubmitMode, paperId]);
}

/**
 * After a fresh sign-in, reopen the editor that asked for it, or offer to
 * apply the destructive edit that was saved before the redirect.
 */
export function useFreshAuthEditRecovery(
  user: AuthUser | null,
  paperLoaded: boolean,
  openEditor: (section: PaperEditSection) => void,
) {
  const { toast } = useToast();
  const freshAuthRecoveryHandled = useRef(false);
  useEffect(() => {
    if (!user || !paperLoaded || freshAuthRecoveryHandled.current) return;
    const section = sessionStorage.getItem(FRESH_AUTH_EDIT_KEY);
    if (!section) return;
    freshAuthRecoveryHandled.current = true;
    const draft = papersApi.freshAuthMutationDraft();
    if (!draft) {
      sessionStorage.removeItem(FRESH_AUTH_EDIT_KEY);
      if (isPaperEditSection(section)) openEditor(section);
      return;
    }
    if (
      !window.confirm(
        "You signed in again. Apply the saved destructive catalog edit now? " +
          "The server will recheck the current catalog version before changing anything.",
      )
    ) {
      toast({
        title: "Edit kept locally",
        description: "Nothing was changed. Reload this paper when you are ready to confirm the saved edit.",
      });
      return;
    }
    void papersApi
      .resumeFreshAuthMutation()
      .then(() => {
        toast({ title: "Edit applied", description: "The restored catalog edit was applied." });
        window.location.reload();
      })
      .catch((error: unknown) => {
        toast({
          variant: "destructive",
          title: "Could not apply the saved edit",
          description: error instanceof Error ? error.message : "Please reload and review the edit again.",
        });
      });
  }, [openEditor, paperLoaded, toast, user]);
}
