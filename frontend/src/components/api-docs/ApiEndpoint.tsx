import { useState } from "react";
import ReactMarkdown from "react-markdown";
import {
  codeExample,
  exampleUrl,
  returnsText,
  type Operation,
} from "@/lib/api/publicDocs";
import { Code, Method } from "./ApiCode";
import { Constraints, SchemaDetails } from "./ApiSchema";
import { resource } from "./apiDocsNavigation";

const LANGUAGES = ["curl", "Python", "JavaScript"];

export function Endpoint({ path, operation }: { path: string; operation: Operation }) {
  const [language, setLanguage] = useState("curl");
  const tag = operation.tags?.[0];
  return (
    <section id={operation.operationId} className="api-endpoint">
      {tag && <span className="api-eyebrow">{resource(tag).label}</span>}
      <h2>{operation.summary}</h2>
      <p className="api-path">
        <Method /> <code>{path}</code>
      </p>
      <div className="api-description">
        <ReactMarkdown>{operation.description}</ReactMarkdown>
      </div>
      {!!operation.parameters?.length && (
        <>
          <h3>Parameters</h3>
          <div className="api-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Parameter</th>
                  <th>Type</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
                {operation.parameters.map((parameter) => (
                  <tr key={`${parameter.in}-${parameter.name}`}>
                    <td>
                      <code>{parameter.name}</code>
                      <small>
                        {parameter.in} ·{" "}
                        {parameter.required ? "required" : "optional"}
                      </small>
                    </td>
                    <td>
                      <SchemaDetails schema={parameter.schema} />
                    </td>
                    <td>
                      {parameter.description}
                      {parameter.schema.default !== undefined && (
                        <small>
                          Default: {JSON.stringify(parameter.schema.default)}
                        </small>
                      )}
                      <Constraints schema={parameter.schema} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <h3>Example request</h3>
      <div
        className="api-languages"
        role="group"
        aria-label={`Example language for ${operation.summary}`}
      >
        {LANGUAGES.map((value) => (
          <button
            key={value}
            aria-pressed={language === value}
            onClick={() => setLanguage(value)}
          >
            {value}
          </button>
        ))}
      </div>
      <Code
        value={codeExample(
          exampleUrl(path, operation),
          language,
          returnsText(operation),
        )}
      />
      <h3>Responses</h3>
      {Object.entries(operation.responses).map(([status, response]) => (
        <div className="api-response" key={status}>
          <span className={`api-status api-status-${status[0]}`}>{status}</span>{" "}
          {response.description}
          {response.content?.["application/json"]?.schema && (
            <>
              {" "}
              →{" "}
              <SchemaDetails
                schema={response.content["application/json"].schema!}
              />
            </>
          )}
        </div>
      ))}
    </section>
  );
}
