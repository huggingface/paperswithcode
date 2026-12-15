import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import type { Evaluation } from "@/lib/api/evaluations.types";
import type { Paper } from "@/lib/api/papers.types";
import type { CopyableLeaderboardRank } from "@/lib/leaderboardBadges";

import { type EvaluationTaskGroup, PaperResultsSection } from "./PaperResultsSection";

const openGroup: EvaluationTaskGroup = {
  taskId: "1",
  taskName: "Question Answering",
  rows: [{ id: "7", task_id: "1", model_name: "Open model", is_open: true } as Evaluation],
};

function renderSection({
  hiddenClosedSourceCount,
  evaluationsByTask = [],
  onShowClosedSourceEvals = () => undefined,
  canEdit = false,
  onEdit = () => undefined,
  badgeRanks = [],
  onCopyBadge = () => undefined,
}: {
  hiddenClosedSourceCount: number;
  evaluationsByTask?: EvaluationTaskGroup[];
  onShowClosedSourceEvals?: () => void;
  canEdit?: boolean;
  onEdit?: () => void;
  badgeRanks?: CopyableLeaderboardRank[];
  onCopyBadge?: () => void;
}) {
  render(
    <MemoryRouter>
      <PaperResultsSection
        badgePaperId="2601.21998"
        badgeRanks={badgeRanks}
        canEdit={canEdit}
        evaluationsByTask={evaluationsByTask}
        evaluationsLoading={false}
        hiddenClosedSourceCount={hiddenClosedSourceCount}
        isAdmin={false}
        onCopyBadge={onCopyBadge}
        onEdit={onEdit}
        onRefresh={() => undefined}
        onShowClosedSourceEvals={onShowClosedSourceEvals}
        paper={{ id: "131941", title: "Closed model report" } as Paper}
        visibleEvaluationCount={evaluationsByTask.length}
      />
    </MemoryRouter>,
  );
}

describe("PaperResultsSection", () => {
  it("previews each live README badge and copies their Markdown", async () => {
    const onCopyBadge = vi.fn();
    renderSection({
      hiddenClosedSourceCount: 0,
      onCopyBadge,
      badgeRanks: [
        {
          evaluation_id: "7",
          dataset_name: "Benchmark A",
          dataset_slug: "benchmark-a",
          best_rank: 1,
          best_metric: "Accuracy",
          task_slug: "task",
        },
      ],
    });

    expect(screen.getByText("Show these ranks in your README")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Papers with Code: SOTA on Benchmark A" }))
      .toHaveAttribute("src", "/api/v1/papers/2601.21998/leaderboard-badge.svg?eval=7&live=1");
    await userEvent.click(screen.getByRole("button", { name: "Copy Markdown" }));
    expect(onCopyBadge).toHaveBeenCalledOnce();
  });

  it("hides the README badge callout when the paper has no leaderboard rank", () => {
    renderSection({ hiddenClosedSourceCount: 0 });

    expect(screen.queryByText("Show these ranks in your README")).not.toBeInTheDocument();
  });

  it("explains hidden closed-source evals with a show button and a settings link", async () => {
    const onShow = vi.fn();
    renderSection({ hiddenClosedSourceCount: 15, onShowClosedSourceEvals: onShow });

    expect(screen.getByText(
      "No evals shown for this paper: all 15 results are from closed-source models.",
    )).toBeInTheDocument();
    expect(screen.queryByText("No benchmark results recorded yet.")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Change in Settings →" }))
      .toHaveAttribute("href", "/settings#closed-source-evals");

    await userEvent.click(screen.getByRole("button", { name: "Show closed-source results" }));
    expect(onShow).toHaveBeenCalledOnce();
  });

  it("notes partially hidden results above the visible ones", () => {
    renderSection({ hiddenClosedSourceCount: 1, evaluationsByTask: [openGroup] });

    expect(screen.getByText("1 closed-source result hidden.")).toBeInTheDocument();
    expect(screen.getByText("Open model")).toBeInTheDocument();
  });

  it("keeps the empty message when the paper has no evals", () => {
    renderSection({ hiddenClosedSourceCount: 0 });

    expect(screen.getByText("No benchmark results recorded yet.")).toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("offers a visible add-results button to editors", async () => {
    const onEdit = vi.fn();
    renderSection({ hiddenClosedSourceCount: 0, evaluationsByTask: [openGroup], canEdit: true, onEdit });

    await userEvent.click(screen.getByRole("button", { name: "Add results" }));
    expect(onEdit).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "edit results" })).toBeInTheDocument();
  });

  it("hides the add-results button when editing is unavailable", () => {
    renderSection({ hiddenClosedSourceCount: 0, evaluationsByTask: [openGroup] });

    expect(screen.queryByRole("button", { name: "Add results" })).not.toBeInTheDocument();
  });
});
