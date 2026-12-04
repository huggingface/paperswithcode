import type React from "react";
import { AstraRoboticsFeature } from "@/components/AstraRoboticsFeature";
import type { Task } from "@/lib/api/catalog.types";
import { HealthcareMedicalAiHub } from "./HealthcareMedicalAiHub";

/** Hand-tuned presentation for individual task pages; every other task uses the defaults. */
export interface TaskPagePresentation {
  wideHero?: boolean;
  compactFigure?: boolean;
  /** A feature section between the hero and the benchmarks. */
  feature?: React.FC<{ task: Task; relatedTasks: Task[] }>;
  /** The feature already links the related tasks, so the sidebar does not repeat them. */
  featureListsRelatedTasks?: boolean;
}

const TASK_PAGES: Record<string, TaskPagePresentation> = {
  "auto-research": { wideHero: true },
  "omni-models": { compactFigure: true },
  healthcare: { feature: HealthcareMedicalAiHub, featureListsRelatedTasks: true },
  robotics: { feature: AstraRoboticsFeature },
};

export function taskPagePresentation(slug: string | undefined): TaskPagePresentation {
  return (slug && TASK_PAGES[slug]) || {};
}
