import { Braces, Gauge, KeyRound } from "lucide-react";
import { shortPath, type PublicSpec } from "@/lib/api/publicDocs";
import { Code } from "./ApiCode";
import { ResourceMap } from "./ApiResourceMap";

const FEEDBACK =
  "https://github.com/huggingface/paperswithcode/issues/new?template=api.yml";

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

/** The hand-written guide sections that precede the changelog. */
export function ApiGuides({ spec }: { spec?: PublicSpec }) {
  const endpointCount = spec ? Object.keys(spec.paths).length : null;
  return (
    <>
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
        {spec ? (
          <ResourceMap spec={spec} />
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
            <p>List and search endpoints · bursts of up to 6 more</p>
          </div>
        </div>
        <p>
          Each IP address shares a catalog allowance of 120 requests/minute.
          List and search endpoints also share a stricter allowance of 60
          requests/minute. These are sustained rates with short bursts of up
          to 60 and 6 excess requests respectively, not fixed-minute quotas.
          Limits count per visitor IP address, the address your requests
          reach Cloudflare from, so clients behind the same Cloudflare edge
          do not share an allowance.
        </p>
        <p>
          Successful responses carry a <code>RateLimit-Policy</code> header
          naming the allowances that apply, for example{" "}
          <code>"catalog";q=120;w=60, "list";q=60;w=60</code>, and a{" "}
          <code>RateLimit</code> header with the state of each allowance
          after the request, for example{" "}
          <code>"catalog";r=58;t=2, "list";r=4;t=3</code>. <code>r</code> is
          how many more requests you can send right away and <code>t</code>{" "}
          the seconds until the full burst is available again.{" "}
          <code>r</code> is capped at the burst size (60 or 6), not at the
          per-minute rate <code>q</code>.
        </p>
        <p>
          Website browsing and scripts behind the same IP address share these
          limits. Send requests sequentially, cache results, and avoid
          parallel crawls. On HTTP 429, wait at least the{" "}
          <code>Retry-After</code> duration, then retry with increasing
          delays and jitter. Browser preflight requests do not consume this
          allowance.
        </p>
        <p>
          When the service is at capacity, catalog reads can return HTTP 503
          with <code>Retry-After: 1</code> even within your allowance. Retry
          after a short delay with the same backoff.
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
            const operationId = spec?.paths[step.path]?.get.operationId;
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
    </>
  );
}
