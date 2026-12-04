import { useMutation } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { Icon } from "@/components/Icon";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { useToast } from "@/hooks/use-toast";
import { papersApi } from "@/lib/api/papers";
import { ApiError, getApiErrorMessage } from "@/lib/apiTransport";

interface PaperNotIndexedProps {
  arxivId: string;
  isAdmin: boolean;
  onIndexed: () => void;
}

export function PaperNotIndexed({ arxivId, isAdmin, onIndexed }: PaperNotIndexedProps) {
  const navigate = useNavigate();
  const { toast } = useToast();
  const indexPaper = useMutation({
    mutationFn: () => papersApi.indexFromArxiv(arxivId),
    onSuccess: () => {
      toast({ title: "Indexed", description: "Paper added to database." });
      setTimeout(onIndexed, 1200);
    },
  });
  const indexError = indexPaper.error
    ? getApiErrorMessage(indexPaper.error, "Failed to index paper")
    : null;
  const indexErrorHint =
    indexPaper.error instanceof ApiError && [429, 503].includes(indexPaper.error.status)
      ? "Try again later after arXiv has lifted the temporary limit."
      : null;
  return (
    <div className="page">
      <div className="breadcrumb">
        <Link to="/papers">Papers</Link>
        <span className="sep">/</span>
        <span style={{ color: "var(--ink)" }}>arXiv:{arxivId}</span>
      </div>
      <h1 className="detail-title">Paper not indexed yet</h1>
      <p style={{ fontFamily: "var(--serif)", color: "var(--ink-soft)", marginTop: 16, maxWidth: 640 }}>
        We don't have <span style={{ fontFamily: "var(--mono)" }}>arXiv:{arxivId}</span> in the database.
        You can index it from arXiv right now.
      </p>
      {indexError && (
        <Alert variant="destructive" className="mt-4 max-w-xl">
          <AlertDescription>
            <div>{indexError}</div>
            {indexErrorHint && <div className="mt-2">{indexErrorHint}</div>}
          </AlertDescription>
        </Alert>
      )}
      <div className="action-row">
        {isAdmin && (
          <button className="action-btn" onClick={() => arxivId && indexPaper.mutate()} disabled={indexPaper.isPending}>
            <Icon name="sparkle" size={12} />
            {indexPaper.isPending ? "Indexing…" : "Index from arXiv"}
          </button>
        )}
        <Button variant="outline" onClick={() => navigate("/papers")}>
          Browse Papers
        </Button>
      </div>
    </div>
  );
}
