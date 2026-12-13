export function ApiChangelog() {
  return (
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
      <h3>December 13, 2026</h3>
      <p>
        Traffic limits count per visitor IP address instead of per
        Cloudflare edge address, so clients behind the same edge no longer
        share an allowance. The list and search burst drops from 20 to 6
        requests to keep one client from crowding out others. Reads at
        capacity return 503 with <code>Retry-After: 1</code>.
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
  );
}
