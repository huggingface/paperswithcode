import {
  Braces,
  Database,
  FileText,
  ListTree,
  Trophy,
  type LucideProps,
} from "lucide-react";
import type { ComponentType } from "react";

export const GUIDE_LINKS = [
  { id: "getting-started", label: "Getting started" },
  { id: "overview", label: "Catalog overview" },
  { id: "limits", label: "Traffic limits" },
  { id: "caching", label: "Caching & smaller responses" },
  { id: "search", label: "Search" },
  { id: "pagination", label: "Pagination & identifiers" },
  { id: "benchmarks", label: "Reading leaderboards" },
  { id: "errors", label: "Errors" },
  { id: "changelog", label: "Changelog" },
];

const RESOURCES: Record<
  string,
  { label: string; blurb: string; icon: ComponentType<LucideProps> }
> = {
  papers: {
    label: "Papers",
    blurb: "Search, recent and trending papers, with code and project links.",
    icon: FileText,
  },
  tasks: {
    label: "Tasks",
    blurb: "The research task taxonomy, from image classification to agents.",
    icon: ListTree,
  },
  datasets: {
    label: "Datasets",
    blurb: "Benchmarks and the task and metric pairs that form leaderboards.",
    icon: Database,
  },
  evaluations: {
    label: "Evaluations",
    blurb: "Reported scores tying a paper to a dataset, task, and metric.",
    icon: Trophy,
  },
};

export function resource(tag: string) {
  return (
    RESOURCES[tag] ?? {
      label: tag.charAt(0).toUpperCase() + tag.slice(1),
      blurb: "",
      icon: Braces,
    }
  );
}
