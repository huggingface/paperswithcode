import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  countFittingMetricColumns,
  metricColumnCharacters,
  type LeaderboardPresentation,
} from "@/lib/leaderboardPresentation";
import { formatMetricValue } from "@/lib/utils";
import { formatParameterCount } from "@/lib/benchmarkLeaderboard";
import LatexTitle from "@/components/LatexTitle";
import ClosedSourceEvalBadge from "@/components/ClosedSourceEvalBadge";
import ExternalSourceEvalBadge from "@/components/ExternalSourceEvalBadge";

function cssPixels(style: CSSStyleDeclaration, name: string): number {
  return parseFloat(style.getPropertyValue(name)) || 0;
}

// Reads the column widths from the table's CSS variables, which the
// responsive breakpoints in benchmark-detail.css override.
function columnWidths(table: Element, metricCharacters: number[]) {
  const style = getComputedStyle(table);
  const characterWidth = cssPixels(style, "--bm-character-width");
  const cellPadding = cssPixels(style, "--bm-cell-padding");
  return {
    fixed: [
      "--bm-rank-width",
      "--bm-model-base-width",
      "--bm-parameters-width",
      "--bm-paper-width",
      "--bm-year-width",
    ].reduce((total, name) => total + cssPixels(style, name), 0),
    harness: cssPixels(style, "--bm-harness-width"),
    metrics: metricCharacters.map(
      (characters) => characters * characterWidth + 2 * cellPadding,
    ),
  };
}

// Room for a classic page scrollbar, reserved before showing another metric
// column while the page does not scroll yet.
const SCROLLBAR_ALLOWANCE = 20;

function renderBenchmarkPaperTitle(
  paperTitle: string | undefined,
  paperLabel: string | null,
): React.ReactNode {
  if (paperTitle) {
    return <LatexTitle title={paperTitle} />;
  }
  return paperLabel || "—";
}

export default function BenchmarkTable({
  datasetName,
  model,
  showHarness,
  setMetric,
  highlightRowRef,
  onFittingMetricCountChange,
}: {
  datasetName: string;
  model: LeaderboardPresentation;
  showHarness: boolean;
  setMetric: (metric: string) => void;
  highlightRowRef: React.RefObject<HTMLTableRowElement>;
  onFittingMetricCountChange: React.Dispatch<React.SetStateAction<number>>;
}) {
  const { rows, orderedMetrics, visibleMetrics, activeMetric, arrow } = model;
  const evaluations = rows.map((row) => row.evaluation);
  const visibleCharacters = visibleMetrics.map((m) =>
    metricColumnCharacters(m, evaluations),
  );
  // Joined so the layout effect reruns only when a width changes.
  const orderedCharacters = orderedMetrics
    .map((m) => metricColumnCharacters(m, evaluations))
    .join();
  const [tableScrollElement, setTableScrollElement] =
    useState<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!tableScrollElement) return;
    const updateOverflow = () => {
      tableScrollElement.classList.toggle(
        "has-horizontal-overflow",
        tableScrollElement.scrollWidth > tableScrollElement.clientWidth,
      );
      const table = tableScrollElement.firstElementChild;
      if (!table) return;
      const availableWidth = tableScrollElement.clientWidth;
      const widths = columnWidths(
        table,
        orderedCharacters ? orderedCharacters.split(",").map(Number) : [],
      );
      // Pinned columns on both sides would cover the harness and metric
      // columns between them, so let the trailing paper and year columns scroll instead.
      tableScrollElement.classList.toggle(
        "unpins-trailing-columns",
        availableWidth <
          widths.fixed +
            (showHarness ? widths.harness : 0) +
            (widths.metrics[0] ?? 0),
      );
      const page = document.documentElement;
      const growSlack =
        page.scrollHeight > page.clientHeight ? 0 : SCROLLBAR_ALLOWANCE;
      onFittingMetricCountChange((current) =>
        countFittingMetricColumns(
          availableWidth,
          widths,
          showHarness,
          current,
          growSlack,
        ),
      );
    };
    const observer = new ResizeObserver(updateOverflow);
    observer.observe(tableScrollElement);
    // Metric expansion changes the table width without resizing its wrapper.
    if (tableScrollElement.firstElementChild)
      observer.observe(tableScrollElement.firstElementChild);
    updateOverflow();
    return () => observer.disconnect();
  }, [tableScrollElement, showHarness, orderedCharacters, onFittingMetricCountChange]);
  return (
    <div
      ref={setTableScrollElement}
      className="bm-table-scroll"
      role="region"
      aria-label={`${datasetName} leaderboard`}
      tabIndex={0}
    >
      <table
        id="benchmark-leaderboard"
        className="bm-table"
        style={
          {
            "--bm-metric-count": visibleMetrics.length,
            "--bm-metric-characters": visibleCharacters.reduce(
              (total, characters) => total + characters,
              0,
            ),
            "--bm-harness-count": showHarness ? 1 : 0,
          } as React.CSSProperties
        }
      >
        <caption className="sr-only">{datasetName} leaderboard</caption>
        <colgroup>
          <col className="bm-width-rank" />
          <col className="bm-width-model" />
          <col className="bm-width-parameters" />
          {showHarness && <col className="bm-width-harness" />}
          {visibleMetrics.map((m, index) => (
            <col
              key={m}
              className="bm-width-metric"
              style={
                {
                  "--bm-column-characters": visibleCharacters[index],
                } as React.CSSProperties
              }
            />
          ))}
          <col />
          <col className="bm-width-year" />
        </colgroup>
        <thead>
          <tr>
            <th className="col-rank" aria-label="Rank">
              <span className="bm-label-full">Rank</span>
              <span className="bm-label-short">#</span>
            </th>
            <th className="col-model">Model</th>
            <th className="col-parameters" aria-label="Parameters">
              <span className="bm-label-full">Parameters</span>
              <span className="bm-label-short">Params</span>
            </th>
            {showHarness && <th className="col-harness">Harness</th>}
            {visibleMetrics.map((m) => {
              const isActive = m === activeMetric;
              return (
                <th
                  key={m}
                  className={`col-value ${isActive ? "is-active" : ""}`}
                  aria-sort={
                    isActive
                      ? arrow === "↓"
                        ? "ascending"
                        : "descending"
                      : "none"
                  }
                >
                  <button
                    type="button"
                    className="bm-metric-header"
                    onClick={() => setMetric(m)}
                    aria-pressed={isActive}
                    title={`Sort by ${m}`}
                  >
                    {m}
                    {isActive ? `\u00a0${arrow}` : ""}
                  </button>
                </th>
              );
            })}
            <th className="col-paper">Paper</th>
            <th className="col-year">Year</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ evaluation: e, rank, isHighlighted }) => {
            const paperRouteId = e.paper_arxiv_id || e.paper_id;
            const paperLabel =
              e.paper_title ||
              (e.paper_arxiv_id ? `arXiv:${e.paper_arxiv_id}` : null);
            return (
              <tr
                key={e.id}
                ref={isHighlighted ? highlightRowRef : undefined}
                className={isHighlighted ? "is-highlighted" : undefined}
              >
                <td className="col-rank">{rank ?? "—"}</td>
                <td className="col-model">
                  {isHighlighted && (
                    <span className="bm-row-marker" aria-hidden="true" />
                  )}
                  {e.hf_model_url ? (
                    <a
                      href={e.hf_model_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="bm-model-link"
                      title={`Open ${e.model_name || "model"} on Hugging Face`}
                    >
                      {e.model_name || "—"}
                    </a>
                  ) : (
                    e.model_name || "—"
                  )}
                  {e.is_open === false && <ClosedSourceEvalBadge />}
                  {(e.external ?? e.is_external) && (
                    <ExternalSourceEvalBadge
                      sourceUrl={
                        e.source_url || e.external_source_url || e.result_url
                      }
                    />
                  )}
                </td>
                <td
                  className="col-parameters"
                  title={
                    e.parameterCount === null
                      ? undefined
                      : e.parameterCount.toLocaleString("en-US")
                  }
                  aria-label={
                    e.parameterCount === null
                      ? "Parameters unknown"
                      : `${e.parameterCount.toLocaleString("en-US")} parameters`
                  }
                >
                  {e.parameterCount === null
                    ? "—"
                    : formatParameterCount(e.parameterCount)}
                </td>
                {showHarness && (
                  <td className="col-harness">{e.harness || "—"}</td>
                )}
                {visibleMetrics.map((m) => {
                  const isActive = m === activeMetric;
                  const raw = e.metrics?.[m];
                  return (
                    <td
                      key={m}
                      className={`col-value${isActive ? " is-active" : ""}${isActive && rank === 1 ? " is-best" : ""}`}
                    >
                      {raw !== undefined && raw !== null && raw !== ""
                        ? formatMetricValue(raw)
                        : "—"}
                    </td>
                  );
                })}
                <td className="col-paper">
                  {paperRouteId ? (
                    <Link
                      to={`/paper/${paperRouteId}`}
                      title={e.paper_title || paperLabel || undefined}
                    >
                      {renderBenchmarkPaperTitle(e.paper_title, paperLabel)}
                    </Link>
                  ) : (
                    renderBenchmarkPaperTitle(e.paper_title, paperLabel)
                  )}
                </td>
                <td className="col-year">
                  {(e.evaluated_on || e.paper_published_date)?.slice(0, 4) ||
                    "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
