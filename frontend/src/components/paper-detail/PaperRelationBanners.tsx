import { useNavigate } from "react-router-dom";
import LatexTitle from "@/components/LatexTitle";
import type { PaperDetailPresentation } from "@/lib/paperDetailPresentation";
import { benchmarkPath, methodPath } from "@/lib/routes";

type IntroducedProps = Pick<
  PaperDetailPresentation,
  "introducedBenchmarks" | "introducedFrameworks" | "introducedMethods" | "introducedSummary"
>;

/** The methods, benchmarks and frameworks this paper is the canonical source for. */
export function PaperIntroducedBanner({
  introducedBenchmarks,
  introducedFrameworks,
  introducedMethods,
  introducedSummary,
}: IntroducedProps) {
  const navigate = useNavigate();
  const items = [
    ...introducedMethods.map((m) => ({ key: `method-${m.id}`, name: m.name, to: methodPath(m) })),
    ...introducedBenchmarks.map((b) => ({ key: `benchmark-${b.id}`, name: b.name, to: benchmarkPath(b) })),
    ...introducedFrameworks.map((framework) => ({
      key: `framework-${framework.slug}`,
      name: framework.name,
      to: `/frameworks#framework-${framework.slug}`,
    })),
  ];
  return (
    <div
      className={`introduced-banner${
        introducedFrameworks.length > 0 ? " introduced-banner--framework" : ""
      }`}
    >
      <span className="introduced-label">Introduced</span>
      <div className="introduced-methods">
        {items.map(({ key, name, to }) => (
          <button
            key={key}
            type="button"
            className="introduced-pill"
            onClick={() => navigate(to)}
          >
            {name}
            <span className="introduced-arrow">→</span>
          </button>
        ))}
      </div>
      <span className="introduced-note">
        This paper is the canonical source for {introducedSummary}.
      </span>
    </div>
  );
}

type LineagePapers = PaperDetailPresentation["successorPapers"];

const LINEAGE = {
  successor: { singular: "Follow-up paper", plural: "Follow-up papers" },
  predecessor: { singular: "Predecessor paper", plural: "Predecessor papers" },
} as const;

function LineageRow({ kind, papers }: { kind: keyof typeof LINEAGE; papers: LineagePapers }) {
  const navigate = useNavigate();
  if (papers.length === 0) return null;
  const { singular, plural } = LINEAGE[kind];
  return (
    <div className="lineage-row">
      <span className="introduced-label lineage-label">
        {papers.length === 1 ? singular : plural}
      </span>
      <div className="introduced-methods">
        {papers.map((p) => (
          <button
            key={`${kind}-${p.id}`}
            type="button"
            className="introduced-pill lineage-pill"
            onClick={() => navigate(`/paper/${p.route_identifier}`)}
          >
            {kind === "predecessor" && (
              <span className="introduced-arrow lineage-arrow-back">←</span>
            )}
            <LatexTitle title={p.title} />
            {kind === "successor" && <span className="introduced-arrow">→</span>}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Follow-up and predecessor papers in the same research line. */
export function PaperLineageBanner({
  predecessorPapers,
  successorPapers,
}: Pick<PaperDetailPresentation, "predecessorPapers" | "successorPapers">) {
  return (
    <div className="introduced-banner lineage-banner">
      <LineageRow kind="successor" papers={successorPapers} />
      <LineageRow kind="predecessor" papers={predecessorPapers} />
    </div>
  );
}
