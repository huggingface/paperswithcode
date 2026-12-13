import type { PdfToolbarResources } from "@/components/pdf/PdfToolbar";
import type { Paper } from "@/lib/api/papers.types";
import { assetUrl } from "@/lib/apiUrl";
import { safeExternalHref } from "@/lib/safeExternalHref";

// Venue and publisher landing pages show an abstract, not the paper. Mirrors
// LANDING_PAGE_HOSTS in backend/services/external_page_markdown_service.py.
const LANDING_PAGE_HOSTS = new Set([
  "aclanthology.org",
  "dl.acm.org",
  "doi.org",
  "dx.doi.org",
  "eccv.ecva.net",
  "ieeexplore.ieee.org",
  "link.springer.com",
  "openaccess.thecvf.com",
  "openreview.net",
  "sciencedirect.com",
  "zenodo.org",
]);

function looksLikePdfUrl(value: unknown): boolean {
  const href = safeExternalHref(value);
  if (!href) return false;
  const parsed = new URL(href);
  const marker = `${parsed.pathname}?${parsed.search}`.toLowerCase();
  return marker.includes(".pdf") || parsed.pathname.toLowerCase().includes("/pdf");
}

/**
 * The original PDF an external paper is archived from. Mirrors
 * external_pdf_url in .github/workflows/scripts/hourly/backfill_paper_markdown.py.
 */
export function externalPaperPdf(paper: Paper): string | null {
  if (looksLikePdfUrl(paper.source_url)) return safeExternalHref(paper.source_url);
  return safeExternalHref(paper.conference_url_pdf);
}

function hasExternalPdf(paper: Paper): boolean {
  return Boolean(externalPaperPdf(paper));
}

/** The web page an HTML-only external paper is read from, as Markdown. */
export function externalPaperWebPage(paper: Paper): string | null {
  if (paper.source !== "external" || hasExternalPdf(paper)) return null;
  const href = safeExternalHref(paper.source_url);
  if (!href) return null;
  const parsed = new URL(href);
  // A fragment points into a page that lists many papers.
  if (parsed.hash || LANDING_PAGE_HOSTS.has(parsed.hostname.replace(/^www\./, ""))) return null;
  return href;
}

/**
 * Whether a web paper's original page is known to allow framing without
 * asking the server. GitHub Pages cannot send X-Frame-Options or CSP headers;
 * other pages are framed only once the hourly header check allowed them,
 * because a blocked frame renders blank.
 */
export function framesOriginalPage(href: string): boolean {
  const parsed = new URL(href);
  return parsed.protocol === "https:" && parsed.hostname.toLowerCase().endsWith(".github.io");
}

/** Whether two links open the same page, ignoring scheme, `www.`, and a trailing slash. */
export function sameWebPage(left: string, right: string): boolean {
  const key = (href: string) => {
    const parsed = new URL(href);
    return `${parsed.hostname.replace(/^www\./, "")}${parsed.pathname.replace(/\/+$/, "")}${parsed.search}`;
  };
  return key(left) === key(right);
}

export function paperReaderRoute(paper: Paper, fallbackRoute: string): string | null {
  if (paper.source === "external") {
    const readable = hasExternalPdf(paper) || Boolean(externalPaperWebPage(paper));
    return readable && paper.id ? `/pdf/${paper.id}` : null;
  }
  const route = (paper.arxiv_id || fallbackRoute).replace(/v\d+$/i, "");
  return safeExternalHref(paper.url_pdf) && route ? `/pdf/${route}` : null;
}

// Per-paper reader state in sessionStorage, keyed by the reader route ID.
export const readerSessionKey = (readerId: string) => `pwc:reader:session:${readerId}`;
export const readerCollapsedKey = (readerId: string) => `pwc:reader:assistant-collapsed:${readerId}`;
export const readerPageKey = (readerId: string) => `pwc:reader:page:${readerId}`;

/** Opens the reader on page 1 with a fresh, expanded assistant. */
export function resetReaderSession(readerRoute: string): void {
  const readerId = readerRoute.slice("/pdf/".length);
  sessionStorage.removeItem(readerSessionKey(readerId));
  sessionStorage.removeItem(readerCollapsedKey(readerId));
  sessionStorage.removeItem(readerPageKey(readerId));
}

const CANONICAL_HEADER = /^Title: [^\n]*\n\nURL Source: [^\n]*\n\nMarkdown Content:\n/;

/** A web paper's own Markdown, without the canonical paper-Markdown header. */
export function webPaperBody(markdown: string): string {
  return markdown.replace(CANONICAL_HEADER, "").trim();
}

function directArxivPdfHref(value: unknown): string | null {
  const href = safeExternalHref(value);
  if (!href) return null;
  const parsed = new URL(href);
  if (
    (parsed.hostname === "arxiv.org" || parsed.hostname === "www.arxiv.org")
    && parsed.pathname.startsWith("/pdf/")
    && parsed.pathname.endsWith(".pdf")
  ) {
    parsed.pathname = parsed.pathname.slice(0, -4);
  }
  return parsed.href;
}

const ARXIV_PDF_PATH = /^\/pdf\/(\d{4}\.\d{4,5}(?:v\d{1,3})?|[a-z]+(?:-[a-z]+)*(?:\.[A-Z]{2})?\/\d{7}(?:v\d{1,3})?)$/;

// arXiv hides Accept-Ranges from cross-origin fetches, which makes pdf.js
// download the whole file before page 1. nginx serves arXiv PDFs same-origin
// with range requests intact.
function rangeReadablePdfHref(href: string): string {
  const parsed = new URL(href);
  const match = parsed.pathname.match(ARXIV_PDF_PATH);
  if ((parsed.hostname === "arxiv.org" || parsed.hostname === "www.arxiv.org") && match && !parsed.search) {
    return assetUrl(`/paper-assets/arxiv-pdf/${match[1]}`) ?? href;
  }
  return href;
}

function resourceHostname(href: string): string {
  return new URL(href).hostname.replace(/^www\./, "");
}

export function readerToolbarResources(paper: Paper | undefined): PdfToolbarResources {
  if (!paper) return {};
  const resources: PdfToolbarResources = {};
  for (const repository of paper.repositories ?? []) {
    if (!repository.is_official) continue;
    const href = safeExternalHref(repository.url);
    if (!href) continue;
    const parsed = new URL(href);
    const parts = parsed.pathname.split("/").filter(Boolean);
    if ((parsed.hostname === "github.com" || parsed.hostname === "www.github.com")
      && parts.length >= 2) {
      resources.repository = {
        href,
        stars: repository.num_stars || 0,
      };
      break;
    }
  }
  const projectPages = [...(paper.project_pages ?? [])]
    .sort((left, right) => Number(right.is_official) - Number(left.is_official));
  for (const projectPage of projectPages) {
    const href = safeExternalHref(projectPage.url);
    if (!href) continue;
    resources.projectPage = { href, label: resourceHostname(href) };
    break;
  }
  const artifactCount = paper.hf_artifact_summary
    ? paper.hf_artifact_summary.model_count
      + paper.hf_artifact_summary.dataset_count
      + paper.hf_artifact_summary.space_count
    : new Set([...(paper.hf_models ?? []), ...(paper.hf_datasets ?? []), ...(paper.hf_spaces ?? [])]).size;
  if (artifactCount > 0 && paper.arxiv_id) {
    resources.huggingFace = {
      href: `https://huggingface.co/papers/${paper.arxiv_id.replace(/v\d+$/i, "")}`,
      count: artifactCount,
    };
  }
  return resources;
}

export interface ReaderDocument {
  webPage: string | null;
  originalPdfUrl: string | null;
  pdfUrl: string | null;
  externalSourcePdf: string | null;
}

/** Where the reader loads a paper's text from: a web page or a PDF. */
export function readerDocument(paper: Paper | undefined): ReaderDocument {
  const webPage = paper ? externalPaperWebPage(paper) : null;
  const originalPdfUrl = webPage ? null : paper?.source === "external"
    ? assetUrl(`/paper-assets/external/${paper.id}/paper.pdf`)
    : directArxivPdfHref(paper?.url_pdf);
  const pdfUrl = originalPdfUrl && paper?.source !== "external"
    ? rangeReadablePdfHref(originalPdfUrl)
    : originalPdfUrl;
  // Until the Markdown backfill archives an external PDF, read the author's copy.
  const externalSourcePdf = !webPage && paper?.source === "external" ? externalPaperPdf(paper) : null;
  return { webPage, originalPdfUrl, pdfUrl, externalSourcePdf };
}
