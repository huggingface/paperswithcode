# Papers with Code API

Experimental beta. Find papers, explore benchmarks, and bring research results
into scripts, notebooks, and agents. No account or API key is required: access
is free, anonymous, and read-only.

- Base URL: `https://paperswithcode.co/api/v1`
- [OpenAPI description](https://paperswithcode.co/api/v1/openapi.json)
- [Interactive documentation](https://paperswithcode.co/docs/api)
- [Remote MCP server](https://paperswithcode.co/mcp)
- [Command-line client, MCP server and agent skill](https://github.com/huggingface/pwc-cli),
  which handles pagination and retries for you
- [Changelog feed (Atom)](https://paperswithcode.co/docs/api/changelog.atom)
- [Service health](https://paperswithcode.co/health): if it does not answer
  `"status":"healthy"`, the service is having trouble
- [Feedback and bug reports](https://github.com/huggingface/paperswithcode/issues)

## Your first request

```
curl --fail-with-body "https://paperswithcode.co/api/v1/papers/search?q=attention&page_size=5"
```

Responses are JSON, except paper full text, which is Markdown served as
`text/plain`. Browser requests from any origin are supported for these public
reads: omit cookies and authorization headers.

## Catalog overview

Four resources make up the catalog. Evaluations connect them: each one is a
score a paper reports on a dataset for a task.

- Papers: search, recent and trending papers, with code and project links, and
  full text as Markdown.
- Tasks: the research task taxonomy, from image classification to agents.
- Datasets: benchmarks and the task and metric pairs that form leaderboards.
- Evaluations: reported scores tying a paper to a dataset, task, and metric.

## Traffic limits

- 120 requests/minute per IP address for all catalog reads, with bursts of up
  to 60 more.
- 60 requests/minute per IP address for list and search endpoints, with bursts
  of up to 6 more. These requests also count toward the catalog allowance.

These are sustained rates with short bursts, not fixed-minute quotas. Successful
responses carry a `RateLimit-Policy` header naming the allowances that apply to
the request, for example `"catalog";q=120;w=60, "list";q=60;w=60`, and a
`RateLimit` header with the state of each allowance after the request, for
example `"catalog";r=58;t=2, "list";r=4;t=3`. `r` is how many more requests
you can send right away, and `t` is the number of seconds until the full burst
is available again. `r` is capped at the burst size (60 or 6), not at the
per-minute rate `q`. Both headers are readable from browser scripts. Limits
count per visitor IP address, the address your requests reach Cloudflare from,
so clients behind the same Cloudflare edge do not share an allowance.

Website browsing and scripts behind the same IP address share these limits. Send
requests sequentially, cache results, and avoid parallel crawls. On HTTP 429,
wait at least the `Retry-After` duration, then retry with increasing delays and
jitter. Browser preflight requests do not consume this allowance.

When the service is at capacity, catalog reads can return HTTP 503 with
`Retry-After: 1` even within your allowance. Retry after a short delay with the
same backoff.

## Caching and conditional requests

- Catalog reads, including paper detail, send `Cache-Control: public,
  max-age=60` and a weak `ETag`. Reuse a response for up to 60 seconds, then
  revalidate it by sending the `ETag` back in `If-None-Match`: an unchanged
  record returns `304 Not Modified` with no body. Revalidations still count
  toward the traffic limits, but they transfer almost nothing.
- Every `GET` endpoint also answers `HEAD` with the same status and headers and
  no body, so link checkers can test whether a record exists.

## Smaller responses

Pass `fields` to `/papers/` or `/papers/search` to return only some fields of
each result, for example `fields=id,title`. Page metadata such as `next_page`
is always kept, and unknown field names return 422 (`invalid_fields`) with the
allowed names. Paper search results are already a compact summary; `/papers/`
results carry the full paper record, about 6 KB each.

## Pagination

- Catalog lists (`/papers/`, `/tasks/`, `/datasets/`, `/evaluations/`) return
  `count`, `results`, `next_page`, and `previous_page`. Pass `page` and
  `page_size`; stop when `next_page` is null.
- Paper search returns `results`, `next_page`, and `previous_page` but no
  `count`, because results are a relevance ranking.
- Paper listing and search stop at page 100, and `next_page` is null on page 100.
- To list more than 100 pages of papers, use `/papers/` with
  `order_by=date_published` or `order_by=citation_count` and follow
  `next_cursor`: pass it back as `cursor`, keeping the same filters, `order_by`
  and `order_dir`. Cursors have no page limit, so they can walk the whole
  catalog.
- Recent and trending papers return a JSON array bounded by `limit` rather than
  a page object.
- Counts and page contents change as the catalog updates; a listing is not a
  snapshot. Walk large listings slowly and within the traffic limits.

The default `order_by=trending` on `/papers/` ranks papers by recent GitHub and
Hugging Face activity. Without a search, date, conference, task, method,
organization, author, framework, repository, or source filter, it lists only
papers with a trending score from the last 24 hours. With any of those filters it
covers the whole catalog, and papers without a recent score sort last. The
`has_code`, `has_official_implementation`, and `has_hf_artifacts` flags narrow
the trending list without widening it: for example, to list every paper with
code, add `order_by=date_published`.

## Search

- `/papers/search` matches titles, abstracts and arXiv IDs. When no paper
  matches a keyword query, it falls back to titles that are spelled similarly,
  so a query with a typo such as `attenton is all you need` still finds the
  paper.
- Results include papers from arXiv and external entries such as model cards,
  technical reports and blog posts (`source: "external"`). Pass `source=arxiv`
  or `source=external` to `/papers/search` or `/papers/` to keep only one kind.
- Search ranks title and abstract matches first, so an author name finds only
  some of their papers. To list all of an author's papers, use
  `/papers/?author=Ashish%20Vaswani&order_by=date_published`. When a name
  belongs to more than one author record, the request returns 409
  `ambiguous_author` with the candidates; repeat it with the candidate's numeric
  ID or `@` Hugging Face username.

## Identifiers

- Paper endpoints accept an arXiv ID or a numeric catalog paper ID, including
  `/research/papers/{paper_id}/read`. Catalog IDs are returned as strings such
  as `"755"` and are accepted as path or filter values.
- A version suffix such as `1706.03762v5` on `/papers/{paper_id}` is ignored
  and the latest version is returned; its `version` field says which one. Use
  `/papers/arxiv/{arxiv_id}?version=v5` for an exact version. It returns 404
  when the catalog does not hold that version.
- Task and dataset detail accept catalog IDs or slugs. Leaderboard metrics and
  evaluation filters such as `dataset_id` and `task_id` require numeric IDs.
- `public-metadata` responses use `id` for the identifier that was resolved
  (a catalog ID, DOI, or arXiv ID). For catalog papers, `catalog_id` holds the
  catalog ID.

## Field conventions

- Missing fields and null values mean a value is unavailable or was not
  requested; they are never zero scores.
- On papers, `repositories` and `project_pages` are null unless the request
  sets `include_resources=true`. With it, null means there are none.
  `code_repository_count` is filled either way. Relations such as
  `predecessor_papers` are loaded on paper detail only.
- `thumbnail_url` on papers is a path relative to `https://paperswithcode.co`.
  Datasets carry `catalog_url`, the absolute URL of their benchmark page.
- Evaluation `metrics` values are strings exactly as reported. `metric_values`
  holds the same metrics as numbers, or null where a value is not a plain
  number.
- On datasets, `paper_count` is the live number of evaluation rows.
  `num_papers` and `pwc_url` are legacy values from the original
  paperswithcode.com dump.
- On trending papers, `id` and `published` mirror `paper_id` and
  `date_published`, matching the names other paper objects use.

## Reading leaderboards

1. Find a dataset: `/datasets/?q=ImageNet`
2. List its tasks: `/datasets/{dataset_id}/tasks/`
3. Pick a metric: `/datasets/{dataset_id}/tasks/{task_id}/metrics`. A task that
   has no leaderboard on the dataset returns 404.
4. Rank evaluations: `/evaluations/?dataset_id=…&task_id=…&ordering=best_rank`

An evaluation includes reported scores and source information; check metric
direction, split, and evaluation setup before comparing results. Unsupported
`ordering` values return 422 with the allowed values.

## Errors

Check the HTTP status before parsing a result. Every error from the endpoints
below has a top-level `code` string, stable and machine-readable, and a
`detail` field with the human-readable explanation. For validation errors
(`code` = `validation_error`), `detail` is a list of the invalid parameters.

```
{"detail": "Task with ID 999999999 not found", "code": "not_found"}
```

- 400 `bad_request`: invalid request.
- 404 `not_found`, or a more specific code such as `paper_not_in_catalog`:
  record not found.
- 422 `validation_error` or `invalid_request`: invalid parameter type or
  value, or a missing parameter.
- 429 `rate_limited`: traffic limit exceeded; obey `Retry-After`.
- 5xx: temporary server failure; retry with bounded backoff.

## Changelog

Planned breaking changes will be announced here at least 14 days before they
take effect. From the announcement until the change, affected operations send a
`Deprecation` header with the announcement time and a `Sunset` header with the
date the change takes effect, and are marked `deprecated` in the OpenAPI
description. Follow the
[Atom feed](https://paperswithcode.co/docs/api/changelog.atom) to be notified.
Urgent security and service-restoration fixes may take effect immediately.
This beta has no uptime or support-response guarantee.

- 2026-12-13: Traffic limits count per visitor IP address instead of per
  Cloudflare edge address, so clients behind the same edge no longer share an
  allowance. The list and search burst drops from 20 to 6 requests to keep one
  client from crowding out others. Reads at capacity return 503 with
  `Retry-After: 1`.
- 2026-11-29: Catalog reads, including paper detail, send `ETag` and
  `Cache-Control: public, max-age=60`, and answer `If-None-Match` with 304.
  Every `GET` endpoint answers `HEAD`. `/papers/` and `/papers/search` gain
  `fields` and `source`, and keyword search falls back to similarly spelled
  titles when nothing matches. OpenAPI operations get short `operationId`s
  such as `listPapers` and `searchPapers` (code generated from the old
  description keeps working, but regenerated clients get new method names),
  tags have descriptions, and every response field is described.

- 2026-11-26: Successful responses gain a `RateLimit` header with the remaining
  burst and seconds until it refills. Unknown `/api/v1/` paths return errors
  with a top-level `code`, and `/api/v1` redirects to this guide.
- 2026-11-26: Errors gain a top-level `code`. `/papers/` gains `cursor` and
  `next_cursor`. Trending papers gain `id` and `published`, evaluations gain
  `metric_values`, and datasets gain `catalog_url`. Paper full text and public
  metadata endpoints join the OpenAPI description. Unsupported `ordering`
  values and unlinked leaderboard metrics now return 422 and 404. Search and
  date filters on `/papers/` cover the whole catalog with the default trending
  order.
- Initial experimental beta: core catalog reads, keyword search, public
  schemas, and anonymous browser access.
