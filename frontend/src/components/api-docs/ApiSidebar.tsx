import { groupByTag, type PublicSpec } from "@/lib/api/publicDocs";
import { Method } from "./ApiCode";
import { GUIDE_LINKS, resource } from "./apiDocsNavigation";

export function ApiSidebar({ spec }: { spec?: PublicSpec }) {
  const groups = spec ? groupByTag(spec.paths) : [];
  return (
    <nav className="api-sidebar" aria-label="API documentation">
      <strong>API documentation</strong>
      <div className="api-sidebar-group">
        <span>Guides</span>
        {GUIDE_LINKS.map(({ id, label }) => (
          <a key={id} href={`#${id}`}>
            {label}
          </a>
        ))}
      </div>
      {groups.map(([tag, entries]) => (
        <div key={tag} className="api-sidebar-group">
          <span>{resource(tag).label}</span>
          {entries.map(({ path, operation }) => (
            <a key={path} href={`#${operation.operationId}`}>
              <Method />
              {operation.summary}
            </a>
          ))}
        </div>
      ))}
      <div className="api-sidebar-group">
        <span>Reference</span>
        <a href="#response-models">Response models</a>
      </div>
    </nav>
  );
}
