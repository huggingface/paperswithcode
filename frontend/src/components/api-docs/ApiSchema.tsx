import { schemaLabel, type PublicSpec, type Schema } from "@/lib/api/publicDocs";

function openModel(name: string) {
  const model = document.getElementById(`model-${name}`);
  if (model instanceof HTMLDetailsElement) model.open = true;
}

export function SchemaDetails({ schema }: { schema: Schema }) {
  if (schema.$ref) {
    const name = schemaLabel(schema);
    return (
      <a href={`#model-${name}`} onClick={() => openModel(name)}>
        {name}
      </a>
    );
  }
  if (schema.anyOf || schema.allOf)
    return (
      <>
        {(schema.anyOf ?? schema.allOf)!.map((part, index) => (
          <span key={index}>
            {index > 0 && " | "}
            <SchemaDetails schema={part} />
          </span>
        ))}
      </>
    );
  if (schema.type === "array")
    return (
      <>
        array of <SchemaDetails schema={schema.items ?? {}} />
      </>
    );
  return <code>{schemaLabel(schema)}</code>;
}

export function Constraints({ schema }: { schema: Schema }) {
  return (
    <>
      {(["minimum", "maximum", "minLength", "maxLength"] as const).map(
        (bound) =>
          schema[bound] !== undefined && (
            <small key={bound}>
              {bound}: {schema[bound]}
            </small>
          ),
      )}
      {(schema.anyOf ?? schema.allOf ?? []).map((part, index) => (
        <Constraints key={index} schema={part} />
      ))}
    </>
  );
}

export function Fields({ schema }: { schema: Schema }) {
  if (!schema.properties) return <SchemaDetails schema={schema} />;
  return (
    <div className="api-table-wrap">
      <table>
        <thead>
          <tr>
            <th>Field</th>
            <th>Type</th>
            <th>Description</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(schema.properties).map(([name, field]) => (
            <tr key={name}>
              <td>
                <code>{name}</code>
                {schema.required?.includes(name) && <small>required</small>}
              </td>
              <td>
                <SchemaDetails schema={field} />
              </td>
              <td>
                {field.description}
                {field.format && <small>Format: {field.format}</small>}
                {field.default !== undefined && (
                  <small>Default: {JSON.stringify(field.default)}</small>
                )}
                {field.properties && <Fields schema={field} />}
                {typeof field.additionalProperties === "object" && (
                  <p>
                    Values:{" "}
                    <SchemaDetails schema={field.additionalProperties} />
                  </p>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ResponseModels({ spec }: { spec: PublicSpec }) {
  return (
    <section id="response-models">
      <h2>Response models</h2>
      <p className="api-muted">
        Expand a model to see its fields. Type links jump to the model.
      </p>
      {Object.entries(spec.components.schemas).map(([name, schema]) => (
        <details id={`model-${name}`} key={name} className="api-model">
          <summary>
            <code>{name}</code>
            {schema.description && <span>{schema.description}</span>}
          </summary>
          <Fields schema={schema} />
        </details>
      ))}
    </section>
  );
}
