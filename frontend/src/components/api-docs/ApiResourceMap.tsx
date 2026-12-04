import { groupByTag, shortPath, type PublicSpec } from "@/lib/api/publicDocs";
import { Method } from "./ApiCode";
import { resource } from "./apiDocsNavigation";

export function ResourceMap({ spec }: { spec: PublicSpec }) {
  return (
    <div className="api-resources">
      {groupByTag(spec.paths).map(([tag, entries]) => {
        const { label, blurb, icon: Icon } = resource(tag);
        return (
          <article key={tag} className="api-resource">
            <header>
              <span className="api-resource-icon" aria-hidden="true">
                <Icon size={18} />
              </span>
              <h3>{label}</h3>
            </header>
            {blurb && <p>{blurb}</p>}
            <ul>
              {entries.map(({ path, operation }) => (
                <li key={path}>
                  <a href={`#${operation.operationId}`} title={operation.summary}>
                    <Method />
                    <code>{shortPath(path)}</code>
                  </a>
                </li>
              ))}
            </ul>
          </article>
        );
      })}
    </div>
  );
}
