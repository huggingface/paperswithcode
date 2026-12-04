import type React from "react";
import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import type { Task } from "@/lib/api/catalog.types";

const HEALTHCARE_HUB_DESTINATIONS = [
  {
    slug: "healthcare",
    eyebrow: "Clinical systems",
    title: "Clinical AI & Healthcare",
    description: "Agents, clinical workflows, medical calculators, safety, and decision support.",
    href: "#benchmarks",
  },
  {
    slug: "medical-question-answering",
    eyebrow: "Language & reasoning",
    title: "Medical Question Answering",
    description: "Medical exams, biomedical evidence, clinical comprehension, and explanations.",
    href: "/tasks/medical-question-answering",
  },
  {
    slug: "medical-imaging",
    eyebrow: "Vision",
    title: "Medical Imaging",
    description: "Radiology, pathology, ophthalmology, ultrasound, and diagnostic imaging.",
    href: "/tasks/medical-imaging",
  },
  {
    slug: "medical-visual-question-answering",
    eyebrow: "Multimodal",
    title: "Medical Visual Question Answering",
    description: "Questions grounded in radiology, pathology, and other biomedical images.",
    href: "/tasks/medical-visual-question-answering",
  },
] as const;

export const HealthcareMedicalAiHub: React.FC<{
  task: Task;
  relatedTasks: Task[];
}> = ({ task, relatedTasks }) => {
  const tasksBySlug = new Map(
    [task, ...relatedTasks].map((candidate) => [candidate.slug, candidate]),
  );

  return (
    <section className="medical-ai-hub" aria-labelledby="medical-ai-hub-title">
      <div className="medical-ai-hub-heading">
        <span>Medical AI directory</span>
        <h2 id="medical-ai-hub-title">Explore Healthcare &amp; Medical AI</h2>
        <p>Browse the field by clinical application, language, vision, or multimodal reasoning.</p>
      </div>
      <div className="medical-ai-hub-grid">
        {HEALTHCARE_HUB_DESTINATIONS.map((destination) => {
          const destinationTask = tasksBySlug.get(destination.slug);
          const cardContent = (
            <>
              <span className="medical-ai-hub-card-eyebrow">{destination.eyebrow}</span>
              <strong>{destination.title}</strong>
              <span className="medical-ai-hub-card-description">{destination.description}</span>
              <span className="medical-ai-hub-card-meta">
                {destinationTask?.paper_count != null
                  ? `${destinationTask.paper_count.toLocaleString()} papers`
                  : "Explore task"}
                <ArrowRight size={14} aria-hidden="true" />
              </span>
            </>
          );
          return destination.slug === "healthcare" ? (
            <a
              key={destination.slug}
              href={destination.href}
              className="medical-ai-hub-card"
            >
              {cardContent}
            </a>
          ) : (
            <Link
              key={destination.slug}
              to={destination.href}
              className="medical-ai-hub-card"
            >
              {cardContent}
            </Link>
          );
        })}
      </div>
    </section>
  );
};
