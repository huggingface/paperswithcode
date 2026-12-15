import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SearchOverlay from "@/components/SearchOverlay";
import { ApiError } from "@/lib/apiTransport";

const searchPapers = vi.fn();
const listTasks = vi.fn();
const listDatasets = vi.fn();
const searchAuthors = vi.fn();
const searchOrganizations = vi.fn();
vi.mock("@/lib/api/papers", () => ({
  papersApi: {
    search: (...args: unknown[]) => searchPapers(...args),
    searchAuthors: (...args: unknown[]) => searchAuthors(...args),
  },
}));
vi.mock("@/lib/api/catalog", () => ({
  catalogApi: {
    listTasks: (...args: unknown[]) => listTasks(...args),
    listMethods: vi.fn(async () => ({ results: [] })),
    listDatasets: (...args: unknown[]) => listDatasets(...args),
    searchOrganizations: (...args: unknown[]) => searchOrganizations(...args),
  },
}));
vi.mock("@/lib/apiUrl", async (importOriginal) => ({ ...await importOriginal<object>(), isChatEnabled: () => true }));
vi.mock("@/hooks/useDebounce", () => ({ useDebounce: (value: string) => value }));

const apiError = (status: number) =>
  new ApiError(new Response(null, { status }), '{"detail":"failed"}');

const Location = () => <div data-testid="location">{useLocation().pathname}{useLocation().search}</div>;

function renderOverlay(onClose = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/"]}>
        <SearchOverlay open onClose={onClose} />
        <Routes>
          <Route path="*" element={<Location />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("SearchOverlay paper handoff", () => {
  beforeEach(() => {
    searchPapers.mockReset();
    searchPapers.mockResolvedValue({ results: [], next_page: 2, previous_page: null });
    searchAuthors.mockReset();
    searchAuthors.mockResolvedValue({ results: [] });
    searchOrganizations.mockReset();
    searchOrganizations.mockResolvedValue({ results: [] });
    listTasks.mockReset();
    listTasks.mockResolvedValue({ results: [] });
    listDatasets.mockReset();
    listDatasets.mockResolvedValue({ results: [] });
  });

  it("consumes Escape before an earlier page shortcut and removes its handler on unmount", () => {
    const closePage = vi.fn();
    const pageKeydown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) closePage();
    };
    window.addEventListener("keydown", pageKeydown);
    try {
      const closeOverlay = vi.fn();
      const view = renderOverlay(closeOverlay);
      fireEvent.keyDown(screen.getByPlaceholderText(/Search papers/), { key: "Escape" });
      expect(closeOverlay).toHaveBeenCalledOnce();
      expect(closePage).not.toHaveBeenCalled();

      view.unmount();
      fireEvent.keyDown(window, { key: "Escape" });
      expect(closeOverlay).toHaveBeenCalledOnce();
      expect(closePage).toHaveBeenCalledOnce();
    } finally {
      window.removeEventListener("keydown", pageKeydown);
    }
  });

  it("is a named modal dialog with a labelled search input", () => {
    renderOverlay();
    const dialog = screen.getByRole("dialog", { name: "Search" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    const input = screen.getByRole("textbox", { name: /Search papers, tasks, methods/ });
    expect(dialog).toContainElement(input);
    expect(input).toHaveFocus();
  });

  it("keeps Enter assigned to the assistant", async () => {
    renderOverlay();
    const input = screen.getByPlaceholderText(/Search papers/);
    fireEvent.change(input, { target: { value: "vision & language" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByTestId("location")).toHaveTextContent("/chat?q=vision%20%26%20language");
  });

  it("shows an accessible encoded view-all action with zero previews and no pagination", async () => {
    const user = userEvent.setup();
    renderOverlay();
    await user.type(screen.getByPlaceholderText(/Search papers/), "  vision & language  ");
    const viewAll = await screen.findByRole("button", {
      name: "View all paper results for “vision & language”",
    });
    expect(screen.queryByRole("button", { name: "Previous" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Next" })).toBeNull();
    await user.click(viewAll);
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(
      "/papers?search=vision%20%26%20language",
    ));
  });

  it("lists matching authors and organizations and links to their pages", async () => {
    searchAuthors.mockResolvedValue({
      results: [{ id: "420", full_name: "Noam Shazeer", hf_username: null, paper_count: 27 }],
    });
    searchOrganizations.mockResolvedValue({
      results: [{ id: "7", name: "Google", slug: "google", logo_url: null, paper_count: 426 }],
    });
    const user = userEvent.setup();
    renderOverlay();
    await user.type(screen.getByPlaceholderText(/Search papers/), "noam");

    expect(await screen.findByText("Authors · 1")).toBeInTheDocument();
    expect(screen.getByText("Organizations · 1")).toBeInTheDocument();
    expect(searchAuthors).toHaveBeenLastCalledWith("noam", 6);
    expect(searchOrganizations).toHaveBeenLastCalledWith("noam", 6);
    expect(screen.getByText("27 papers")).toBeInTheDocument();

    await user.click(screen.getByText("Noam Shazeer"));
    expect(screen.getByTestId("location")).toHaveTextContent("/authors/420");
  });

  it("lets keyboard users tab to a result and open it with Enter", async () => {
    searchPapers.mockResolvedValue({
      results: [{ id: 1, arxiv_id: "1706.03762", title: "Attention Is All You Need", authors: [] }],
      next_page: null,
      previous_page: null,
    });
    const onClose = vi.fn();
    const user = userEvent.setup();
    renderOverlay(onClose);
    await user.type(screen.getByPlaceholderText(/Search papers/), "attention");
    const result = await screen.findByRole("link", { name: /Attention Is All You Need/ });

    await user.tab(); // Ask row
    await user.tab();
    expect(result).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(onClose).toHaveBeenCalledOnce();
    expect(screen.getByTestId("location")).toHaveTextContent("/paper/1706.03762");
  });
});

describe("SearchOverlay under the search rate limit", () => {
  beforeEach(() => {
    searchPapers.mockReset();
    searchAuthors.mockReset();
    searchAuthors.mockResolvedValue({ results: [] });
    searchOrganizations.mockReset();
    searchOrganizations.mockResolvedValue({ results: [] });
    listTasks.mockReset();
    listTasks.mockResolvedValue({ results: [] });
    listDatasets.mockReset();
    listDatasets.mockResolvedValue({ results: [] });
  });

  const paper = { id: 1, arxiv_id: "2401.03407", title: "BiRefNet", authors: [] };

  it("starts task and benchmark searches only after the paper search settles", async () => {
    let resolvePapers: (value: unknown) => void = () => {};
    searchPapers.mockReturnValue(new Promise((resolve) => { resolvePapers = resolve; }));
    renderOverlay();
    fireEvent.change(screen.getByPlaceholderText(/Search papers/), { target: { value: "birefnet" } });

    await waitFor(() => expect(searchPapers).toHaveBeenCalledOnce());
    expect(listTasks).not.toHaveBeenCalled();
    expect(listDatasets).not.toHaveBeenCalled();

    resolvePapers({ results: [paper], next_page: null, previous_page: null });
    expect(await screen.findByText("Papers · 1")).toBeInTheDocument();
    await waitFor(() => expect(listTasks).toHaveBeenCalledOnce());
    expect(listDatasets).toHaveBeenCalledOnce();
  });

  it("holds task and benchmark searches while a paper retry is paused offline", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let resolveRetry: (value: unknown) => void = () => {};
      searchPapers
        .mockRejectedValueOnce(apiError(429))
        .mockReturnValueOnce(new Promise((resolve) => { resolveRetry = resolve; }));
      renderOverlay();
      fireEvent.change(screen.getByPlaceholderText(/Search papers/), { target: { value: "birefnet" } });

      await waitFor(() => expect(searchPapers).toHaveBeenCalledOnce());
      onlineManager.setOnline(false);
      await vi.advanceTimersByTimeAsync(2500);
      expect(searchPapers).toHaveBeenCalledOnce();
      expect(listTasks).not.toHaveBeenCalled();
      expect(listDatasets).not.toHaveBeenCalled();

      onlineManager.setOnline(true);
      await waitFor(() => expect(searchPapers).toHaveBeenCalledTimes(2));
      await vi.advanceTimersByTimeAsync(100);
      expect(listTasks).not.toHaveBeenCalled();
      expect(listDatasets).not.toHaveBeenCalled();

      resolveRetry({ results: [paper], next_page: null, previous_page: null });
      expect(await screen.findByText("Papers · 1")).toBeInTheDocument();
      await waitFor(() => expect(listTasks).toHaveBeenCalledOnce());
      expect(listDatasets).toHaveBeenCalledOnce();
    } finally {
      onlineManager.setOnline(true);
      vi.useRealTimers();
    }
  });

  it("retries a rate-limited paper search after Retry-After", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      searchPapers
        .mockRejectedValueOnce(apiError(429))
        .mockResolvedValueOnce({ results: [paper], next_page: null, previous_page: null });
      renderOverlay();
      fireEvent.change(screen.getByPlaceholderText(/Search papers/), { target: { value: "birefnet" } });

      await waitFor(() => expect(searchPapers).toHaveBeenCalledOnce());
      await vi.advanceTimersByTimeAsync(2000);
      expect(await screen.findByText("Papers · 1")).toBeInTheDocument();
      expect(searchPapers).toHaveBeenCalledTimes(2);
      expect(screen.queryByRole("alert")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("reports a failed paper search instead of an empty result, and retries on request", async () => {
    searchPapers
      .mockRejectedValueOnce(apiError(500))
      .mockResolvedValueOnce({ results: [paper], next_page: null, previous_page: null });
    const user = userEvent.setup();
    renderOverlay();
    fireEvent.change(screen.getByPlaceholderText(/Search papers/), { target: { value: "birefnet" } });

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Paper results could not load.");
    expect(screen.queryByText(/No matches/)).toBeNull();

    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Papers · 1")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
