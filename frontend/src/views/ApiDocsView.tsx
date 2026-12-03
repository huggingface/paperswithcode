import { type CopyStatus, useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentType,
  type RefObject,
} from "react";
import ReactMarkdown from "react-markdown";
import { useQuery } from "@tanstack/react-query";
import {
  Braces,
  Database,
  FileText,
  Gauge,
  KeyRound,
  ListTree,
  Trophy,
  type LucideProps,
} from "lucide-react";
import {
  codeExample,
  returnsText,
  exampleUrl,
  groupByTag,
  publicSpecQuery,
  schemaLabel,
  shortPath,
  type Operation,
  type PublicSpec,
  type Schema,
} from "@/lib/api/publicDocs";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import "./ApiDocsView.css";

const LANGUAGES = ["curl", "Python", "JavaScript"];
const FEEDBACK =
  "https://github.com/huggingface/paperswithcode/issues/new?template=api.yml";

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

function resource(tag: string) {
  return (
    RESOURCES[tag] ?? {
      label: tag.charAt(0).toUpperCase() + tag.slice(1),
      blurb: "",
      icon: Braces,
    }
  );
}

const MIN_BAND_WIDTH = 900;

const LEADERBOARD_STEPS = [
  { title: "Find a dataset", path: "/api/v1/datasets/", query: "?q=ImageNet" },
  {
    title: "List its tasks",
    path: "/api/v1/datasets/{dataset_id}/tasks/",
    query: "",
  },
  {
    title: "Pick a metric",
    path: "/api/v1/datasets/{dataset_id}/tasks/{task_id}/metrics",
    query: "",
  },
  {
    title: "Rank evaluations",
    path: "/api/v1/evaluations/",
    query: "?dataset_id=…&task_id=…&ordering=best_rank",
  },
];

const ERRORS = [
  { status: "400", tone: "warn", text: "Invalid request." },
  { status: "404", tone: "warn", text: "Record not found." },
  {
    status: "422",
    tone: "warn",
    text: "Invalid parameter type, value, or missing parameter.",
  },
  {
    status: "429",
    tone: "limit",
    text: (
      <>
        Traffic limit exceeded; obey <code>Retry-After</code>.
      </>
    ),
  },
  {
    status: "5xx",
    tone: "error",
    text: "Temporary server failure; retry with bounded backoff.",
  },
];

const COPY_LABELS: Record<CopyStatus, string> = {
  idle: "Copy",
  copied: "Copied",
  failed: "Select and copy the code below",
};

function Code({ value }: { value: string }) {
  const { status, copy } = useCopyToClipboard();
  return (
    <div className="api-code">
      <pre>
        <code>{value}</code>
      </pre>
      <button onClick={() => void copy(value)} aria-live="polite">
        {COPY_LABELS[status]}
      </button>
    </div>
  );
}

function Method() {
  return <span className="api-method">GET</span>;
}

function openModel(name: string) {
  const model = document.getElementById(`model-${name}`);
  if (model instanceof HTMLDetailsElement) model.open = true;
}

function SchemaDetails({ schema }: { schema: Schema }) {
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

function Constraints({ schema }: { schema: Schema }) {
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

function Fields({ schema }: { schema: Schema }) {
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

function Endpoint({ path, operation }: { path: string; operation: Operation }) {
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

function ResourceMap({ spec }: { spec: PublicSpec }) {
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

function openHashTarget() {
  const target = window.location.hash
    ? document.getElementById(decodeURIComponent(window.location.hash.slice(1)))
    : null;
  if (!target) return;
  const details = target.closest("details");
  if (details) details.open = true;
  target.scrollIntoView();
}

function useHeaderBand(ref: RefObject<HTMLDivElement>) {
  useLayoutEffect(() => {
    const docs = ref.current;
    const header = document.querySelector<HTMLElement>(".app-header-inner");
    const nav = header?.querySelector<HTMLElement>(".nav");
    const search = header?.querySelector<HTMLElement>(".search-trigger");
    if (!docs || !header || !nav || !search) return;
    const align = () => {
      const left = nav.getBoundingClientRect().left;
      const searchBox = search.getBoundingClientRect();
      const right = document.documentElement.clientWidth - searchBox.left;
      const banded =
        searchBox.width > 0 &&
        searchBox.left - left >= MIN_BAND_WIDTH;
      docs.classList.toggle("api-docs-banded", banded);
      docs.style.setProperty("--api-band-left", `${left}px`);
      docs.style.setProperty("--api-band-right", `${right}px`);
    };
    const resizes = new ResizeObserver(align);
    const observeHeader = () => {
      resizes.disconnect();
      resizes.observe(document.documentElement);
      for (const child of header.children) resizes.observe(child);
      align();
    };
    observeHeader();
    const mutations = new MutationObserver(observeHeader);
    mutations.observe(header, { childList: true });
    return () => {
      resizes.disconnect();
      mutations.disconnect();
    };
  }, [ref]);
}

export default function ApiDocsView() {
  const docsRef = useRef<HTMLDivElement>(null);
  useHeaderBand(docsRef);
  const { data, isPending, isError, refetch } = useQuery(publicSpecQuery);
  useDocumentTitle("API documentation — Papers With Code", { restorePrevious: true });
  useEffect(() => {
    if (!data) return;
    const frame = requestAnimationFrame(openHashTarget);
    window.addEventListener("hashchange", openHashTarget);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("hashchange", openHashTarget);
    };
  }, [data]);
  const groups = data ? groupByTag(data.paths) : [];
  const endpointCount = data ? Object.keys(data.paths).length : null;
  return (
    <div className="api-docs" ref={docsRef}>
      <nav className="api-sidebar" aria-label="API documentation">
        <strong>API documentation</strong>
        <div className="api-sidebar-group">
          <span>Guides</span>
          <a href="#getting-started">Getting started</a>
          <a href="#overview">Catalog overview</a>
          <a href="#limits">Traffic limits</a>
          <a href="#caching">Caching & smaller responses</a>
          <a href="#search">Search</a>
          <a href="#pagination">Pagination & identifiers</a>
          <a href="#benchmarks">Reading leaderboards</a>
          <a href="#errors">Errors</a>
          <a href="#changelog">Changelog</a>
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
      <div className="api-content">
        <section id="getting-started" className="api-hero">
          <span className="api-beta">Experimental beta</span>
          <h1>Papers with Code API</h1>
          <p className="api-lead">
            Find papers, explore benchmarks, and bring research results into
            your scripts and applications.
          </p>
          <div className="api-facts">
            <div>
              <KeyRound size={18} aria-hidden="true" />
              <b>No API key</b>
              <span>Free, anonymous, read-only access</span>
            </div>
            <div>
              <Gauge size={18} aria-hidden="true" />
              <b>120 / minute</b>
              <span>Per IP, with short bursts</span>
            </div>
            <div>
              <Braces size={18} aria-hidden="true" />
              <b>
                {endpointCount === null
                  ? "OpenAPI"
                  : `${endpointCount} endpoints`}
              </b>
              <span>JSON responses, OpenAPI schema</span>
            </div>
          </div>
          <p>
            No account or API key required. The public beta covers paper
            search, core catalog lookups, and paper full text.
          </p>
          <p>
            <a href="https://paperswithcode.co/api/v1/openapi.json">
              Download the public OpenAPI specification
            </a>{" "}
            · <a href="/docs/api.md">Read this guide as Markdown</a> ·{" "}
            <a href="https://github.com/huggingface/pwc-cli">
              Use the command-line client
            </a>{" "}
            · <a href="/health">Check service health</a> ·{" "}
            <a href={FEEDBACK}>Report a bug or request a feature</a>
          </p>
          <h2>Your first request</h2>
          <div className="api-terminal">
            <div className="api-terminal-bar" aria-hidden="true">
              Shell
            </div>
            <Code
              value={
                'curl --fail-with-body "https://paperswithcode.co/api/v1/papers/search?q=attention&page_size=5"'
              }
            />
          </div>
          <p>
            Responses are JSON. Python examples require{" "}
            <code>pip install requests</code>; JavaScript examples use built-in{" "}
            <code>fetch</code>. Browser requests from any origin are supported
            for these public reads: omit cookies and authorization headers.
          </p>
          <p>
            Base URL: <code>https://paperswithcode.co/api/v1</code>
          </p>
        </section>
        <section id="overview">
          <h2>Catalog overview</h2>
          <p>
            Four resources make up the catalog. Evaluations connect them: each
            one is a score a paper reports on a dataset for a task.
          </p>
          {data ? (
            <ResourceMap spec={data} />
          ) : (
            <p className="api-muted">The endpoint overview loads with the reference below.</p>
          )}
        </section>
        <section id="limits">
          <h2>Traffic limits</h2>
          <div className="api-limits">
            <div>
              <b>120</b>
              <span>requests/minute</span>
              <p>All catalog reads · bursts of up to 60 more</p>
            </div>
            <div>
              <b>60</b>
              <span>requests/minute</span>
              <p>List and search endpoints · bursts of up to 20 more</p>
            </div>
          </div>
          <p>
            Each IP address shares a catalog allowance of 120 requests/minute.
            List and search endpoints also share a stricter allowance of 60
            requests/minute. These are sustained rates with short bursts of up
            to 60 and 20 excess requests respectively, not fixed-minute quotas.
          </p>
          <p>
            Successful responses carry a <code>RateLimit-Policy</code> header
            naming the allowances that apply, for example{" "}
            <code>"catalog";q=120;w=60, "list";q=60;w=60</code>, and a{" "}
            <code>RateLimit</code> header with the state of each allowance
            after the request, for example{" "}
            <code>"catalog";r=58;t=2, "list";r=18;t=3</code>. <code>r</code> is
            how many more requests you can send right away and <code>t</code>{" "}
            the seconds until the full burst is available again.{" "}
            <code>r</code> is capped at the burst size (60 or 20), not at the
            per-minute rate <code>q</code>.
          </p>
          <p>
            Website browsing and scripts on the same network share these limits.
            Send requests sequentially, cache results, and avoid parallel
            crawls. On HTTP 429, wait at least the <code>Retry-After</code>{" "}
            duration, then retry with increasing delays and jitter. Browser
            preflight requests do not consume this allowance.
          </p>
        </section>
        <section id="caching">
          <h2>Caching & smaller responses</h2>
          <p>
            Catalog reads, including paper detail, send{" "}
            <code>Cache-Control: public, max-age=60</code> and a weak{" "}
            <code>ETag</code>. Reuse a response for up to 60 seconds, then
            revalidate it by sending the <code>ETag</code> back in{" "}
            <code>If-None-Match</code>: an unchanged record returns{" "}
            <code>304 Not Modified</code> with no body. Revalidations still
            count toward the traffic limits, but transfer almost nothing. Every{" "}
            <code>GET</code> endpoint also answers <code>HEAD</code>.
          </p>
          <p>
            Pass <code>fields</code> to <code>/papers/</code> or{" "}
            <code>/papers/search</code> to return only some fields of each
            result, for example <code>fields=id,title</code>. Page metadata is
            always kept, and unknown names return 422 with the allowed fields.
          </p>
        </section>
        <section id="search">
          <h2>Search</h2>
          <p>
            Paper search matches titles, abstracts, and arXiv IDs. When no
            paper matches a keyword query, it falls back to similarly spelled
            titles, so <code>attenton is all you need</code> still finds the
            paper. Results include external entries such as model cards and
            blog posts (<code>source: "external"</code>); pass{" "}
            <code>source=arxiv</code> or <code>source=external</code> to keep
            one kind.
          </p>
          <p>
            An author name finds only some of their papers. To list all of
            them, use <code>/papers/?author=…&order_by=date_published</code>.
            When a name belongs to more than one author record, the request
            returns 409 <code>ambiguous_author</code> with the candidates;
            repeat it with a candidate&apos;s numeric ID or <code>@</code>{" "}
            Hugging Face username.
          </p>
        </section>
        <section id="pagination">
          <h2>Pagination & identifiers</h2>
          <p>
            Paginated endpoints return <code>results</code>,{" "}
            <code>next_page</code>, and <code>previous_page</code>. Catalog
            lists also return <code>count</code>; paper search omits it. Pass{" "}
            <code>page</code> and <code>page_size</code>; stop when{" "}
            <code>next_page</code> is null. Recent and trending endpoints
            instead return arrays bounded by <code>limit</code>.
          </p>
          <p>
            Paper listing and search stop at page 100, where{" "}
            <code>next_page</code> is null. To go further, list{" "}
            <code>/papers/</code> with <code>order_by=date_published</code> or{" "}
            <code>citation_count</code> and pass each response&apos;s{" "}
            <code>next_cursor</code> back as <code>cursor</code> with the same
            filters; cursors have no page limit. Counts and page contents may
            change as the catalog updates; a listing is not a snapshot.
          </p>
          <p>
            The default <code>order_by=trending</code> lists only papers with a
            recent trending score when no search, date, source, or catalog
            filter is set. With a filter it covers the whole catalog and
            unscored papers sort last. The <code>has_code</code>,{" "}
            <code>has_official_implementation</code>, and{" "}
            <code>has_hf_artifacts</code> flags narrow the trending list
            without widening it: to list every paper with code, add{" "}
            <code>order_by=date_published</code>.
          </p>
          <p>
            Use identifiers returned by lookups. Paper endpoints, including full
            text, accept an arXiv ID or numeric catalog ID; the arXiv endpoint
            takes an arXiv ID. A version suffix on paper detail is ignored and
            the latest version is returned: request an exact version from the
            arXiv endpoint with <code>?version=</code>. Task
            and dataset detail accept their catalog IDs or slugs. Leaderboard
            metrics require numeric task and dataset IDs. Evaluation filters
            such as <code>dataset_id</code> and <code>task_id</code> require
            numeric catalog IDs. Example IDs may no longer exist: replace them
            with current lookup results.
          </p>
        </section>
        <section id="benchmarks">
          <h2>Reading leaderboards</h2>
          <ol className="api-steps">
            {LEADERBOARD_STEPS.map((step, index) => {
              const operationId = data?.paths[step.path]?.get.operationId;
              const label = (
                <code>
                  {shortPath(step.path)}
                  {step.query}
                </code>
              );
              return (
                <li key={step.path}>
                  <span className="api-step-number" aria-hidden="true">
                    {index + 1}
                  </span>
                  <b>{step.title}</b>
                  {operationId ? <a href={`#${operationId}`}>{label}</a> : label}
                </li>
              );
            })}
          </ol>
          <p>
            Search datasets, select a dataset, then fetch its tasks and the
            metrics for a dataset/task pair. Fetch{" "}
            <code>/evaluations/?dataset_id=…&task_id=…&ordering=best_rank</code>{" "}
            using the numeric IDs. An evaluation includes reported scores and
            source information; check metric direction, split, and evaluation
            setup before comparing results.
          </p>
          <p>
            Use <code>include_resources=true</code> on paper list/detail
            requests for linked repositories and project pages; without it
            those fields are always null, so null means not requested. Missing
            fields or null values mean data is unavailable; they are not zero
            scores. Evaluation <code>metrics</code> are strings as reported;{" "}
            <code>metric_values</code> holds the same values as numbers. A task
            with no leaderboard on a dataset returns 404 from the metrics
            endpoint, and unsupported <code>ordering</code> values return 422.
          </p>
        </section>
        <section id="errors">
          <h2>Errors</h2>
          <p>
            Check the HTTP status before parsing a successful result. Every
            error from these endpoints has a stable, machine-readable{" "}
            <code>code</code> string, such as <code>not_found</code>,{" "}
            <code>validation_error</code>, or <code>rate_limited</code>, and a
            human-readable <code>detail</code>. For validation errors{" "}
            <code>detail</code> lists the invalid parameters.
          </p>
          <ul className="api-errors">
            {ERRORS.map(({ status, tone, text }) => (
              <li key={status}>
                <span className={`api-status api-status-${tone}`}>{status}</span>
                <span>{text}</span>
              </li>
            ))}
          </ul>
          <Code
            value={
              '{ "detail": "API traffic limit exceeded. Retry with backoff.", "code": "rate_limited" }'
            }
          />
        </section>
        <section id="changelog">
          <h2>Changelog</h2>
          <p>
            Planned breaking changes are announced here at least 14 days before
            they take effect. Until then, affected operations send{" "}
            <code>Deprecation</code> and <code>Sunset</code> headers and are
            marked <code>deprecated</code> in the OpenAPI description.{" "}
            <a href="/docs/api/changelog.atom">Follow the Atom feed</a>. Urgent
            security and service-restoration fixes may take effect immediately.
            This beta has no uptime or support-response guarantee.
          </p>
          <h3>November 29, 2026</h3>
          <p>
            Catalog reads, including paper detail, send <code>ETag</code> and{" "}
            <code>Cache-Control: public, max-age=60</code>, and answer{" "}
            <code>If-None-Match</code> with 304. Every <code>GET</code> endpoint
            answers <code>HEAD</code>. <code>/papers/</code> and{" "}
            <code>/papers/search</code> gain <code>fields</code> and{" "}
            <code>source</code>, and keyword search falls back to similarly
            spelled titles when nothing matches. OpenAPI operations get short{" "}
            <code>operationId</code>s such as <code>listPapers</code>, so
            regenerated clients get new method names; tags and all response
            fields are described.
          </p>
          <h3>November 26, 2026</h3>
          <p>
            Successful responses gain a <code>RateLimit</code> header with the
            remaining burst and seconds until it refills. Unknown{" "}
            <code>/api/v1/</code> paths return errors with a top-level{" "}
            <code>code</code>, and <code>/api/v1</code> redirects to this
            guide.
          </p>
          <p>
            Errors gain a top-level <code>code</code>. <code>/papers/</code>{" "}
            gains <code>cursor</code> and <code>next_cursor</code>. Trending
            papers gain <code>id</code> and <code>published</code>, evaluations
            gain <code>metric_values</code>, and datasets gain{" "}
            <code>catalog_url</code>. Paper full text and public metadata join
            the reference. Unsupported <code>ordering</code> values and
            unlinked leaderboard metrics now return 422 and 404. Search and date
            filters on <code>/papers/</code> cover the whole catalog with the
            default trending order.
          </p>
          <h3>Initial experimental beta</h3>
          <p>
            Core catalog reads, keyword search, public schemas, and anonymous
            browser access.
          </p>
        </section>
        {isPending && <p role="status">Loading endpoint reference…</p>}
        {isError && (
          <div role="alert">
            <p>Could not load the endpoint reference.</p>
            <button onClick={() => void refetch()}>Retry</button>
          </div>
        )}
        {data && (
          <>
            {Object.entries(data.paths).map(([path, { get }]) => (
              <Endpoint key={path} path={path} operation={get} />
            ))}
            <section id="response-models">
              <h2>Response models</h2>
              <p className="api-muted">
                Expand a model to see its fields. Type links jump to the model.
              </p>
              {Object.entries(data.components.schemas).map(([name, schema]) => (
                <details id={`model-${name}`} key={name} className="api-model">
                  <summary>
                    <code>{name}</code>
                    {schema.description && <span>{schema.description}</span>}
                  </summary>
                  <Fields schema={schema} />
                </details>
              ))}
            </section>
          </>
        )}
      </div>
    </div>
  );
}
