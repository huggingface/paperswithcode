# ADR 0011: Thumbnails and images

Status: accepted

Decisions moved out of backend code comments. Each section names the code it governs; update or remove a section when that code changes.

## Author portrait crops keep the top of tall photos

Author photos are cropped to a square with the vertical offset at one sixth of the spare height rather than centred, because portraits frame the face high in the image. Centring would cut off heads on tall photos.

Code: `backend/database/import_author_photo.py::square_jpeg`

## External downloads accept generic binary content types and verify content

raw.githubusercontent.com and many object stores serve PDFs and images as application/octet-stream or binary/octet-stream. External downloads therefore accept those content types and rely on content checks instead: the %PDF magic bytes for PDFs and Pillow decoding for artwork. Restricting to exact MIME types would reject many legitimate sources.

Some object stores label images as generic binary, so artwork downloads accept octet-stream content types and let Pillow decide whether the bytes are an image.

Code: `backend/services/paper_thumbnails/service.py::EXTERNAL_PDF_CONTENT_TYPES`, `backend/services/paper_thumbnails/service.py::EXTERNAL_ARTWORK_CONTENT_TYPES`

## External PDFs are fetched from any public host

External PDF downloads have no host allowlist. Every hop, including redirects, goes through `fetch_public_resource`, which resolves only public addresses, pins DNS, caps redirects, size and time, and the body must start with `%PDF`. Open hosts such as GitHub and the Hugging Face Hub already let anyone publish a PDF, so a host list added no trust while it turned PDFs on unlisted lab sites (for example allenai.org) into title cards. A source URL without a `.pdf` suffix is probed as a PDF first; a permanent failure of that probe (an HTML content type, a bot wall, a 404) falls back to page artwork, and a transient one raises so the paper is retried rather than judged by an incomplete check.

Code: `backend/services/paper_thumbnails/service.py::ThumbnailService._download_external_pdf`

## Generated thumbnails are chmod 0644

The shared thumbnail cache is written by CRON and admin processes but served by the unprivileged production backend under a different service user. Thumbnails are public, so every generated JPEG is explicitly made world-readable rather than inheriting the writer's umask, which could leave files the backend cannot serve.

Code: `backend/services/paper_thumbnails/service.py::ThumbnailService._save_thumbnail`

## PDF thumbnails keep the page's native aspect ratio

Paper cards display thumbnails in a 160x220 box, but PDF pages have their own MediaBox/CropBox ratio (US Letter at width 400 is about 518px tall). PDF thumbnails are rendered at native, variable height and the frontend containment frame absorbs the small difference; only non-PDF fallbacks use the nominal card height. Forcing PDFs to the card ratio would crop or distort pages.

EXPECTED_THUMBNAIL_HEIGHT is the nominal card height used for card-sized non-PDF fallbacks. PDF thumbnails use a native, variable height instead, so this constant must not be used to validate or resize PDF renders.

Code: `backend/services/paper_thumbnails/service.py::CARD_THUMB_ASPECT`, `backend/services/paper_thumbnails/service.py::EXPECTED_THUMBNAIL_HEIGHT`

## Persist external thumbnail URL by checking the ORM row, not the API model

PaperService hydrates the API model's thumbnail_url from the on-disk thumbnail, so it can be set even when the stored papers.thumbnail_url column is empty. The thumbnail endpoint therefore reads the DBPaper row directly to decide whether to backfill the column; checking the API model would skip the write forever.

Code: `backend/routers/thumbnails.py::generate_thumbnail`

## Regenerated thumbnails persist a versioned explicit URL

The API prefers a paper's explicit thumbnail_url over its derived arXiv thumbnail URL. Regeneration writes a URL carrying a per-generation cache-bust token (file mtime) to the paper row, so a new image cannot stay hidden behind browser or CDN caches or an older explicit URL.

Code: `backend/services/paper_thumbnails/regeneration.py::regenerate_paper_thumbnail`

## Sparse-footer cropping is limited to the bottom 5% of the page

Thumbnail rendering strips sparse rows such as copyright lines and page numbers, but only within the bottom 5% of the page. Without that limit, low-density body text like abstract paragraphs looks like a footer and gets cropped away.

Code: `backend/services/paper_thumbnails/service.py::MAX_SPARSE_FOOTER_HEIGHT_FRACTION`

## Task and method images are deferred blobs flagged by mime type

Task hero images and method figures are stored in the database as image_data bytes, mapped with deferred loading so list queries never pull the potentially large blob. The small image_mime_type column is always loaded and serves as the has-a-DB-image flag the API uses to build the /api/v1/tasks/{slug}/image URL. Loading image_data to test presence would defeat the deferral.

Code: `backend/models/database/taxonomy.py::Task`

## Thumbnail artwork filters reject logos, covers and extreme shapes

Paper thumbnails embed artwork from source pages only when it is likely to depict the paper. Images under 200x100 px (favicons, logos, Springer's 153 px proceedings covers) and images wider than 2.6:1 (banners that become an unreadable strip on a portrait card) are rejected, as are generic site images matched by path such as publisher logos (arXiv's arxiv-logo-fb.png), favicons, Zenodo's zenodo-og.png, and Springer journal or book covers. Rejected artwork leaves the paper without a thumbnail (see below), which is better than showing these images.

Repository and profile cards are rejected by host: GitHub's generated repository cards (opengraph.githubassets.com) and uploaded social previews (repository-images.githubusercontent.com), GitHub and Hugging Face avatars, and Hugging Face repo social cards (cdn-thumbnails.huggingface.co). They show a repo name and stats, not the paper. On the 2026-12-01 re-render, 25 of 42 automatic artwork thumbnails were such cards or bare logos.

An og:image that the site's homepage also declares is the site's default card (for example sakana_ogp.png or Google's share image), so it is rejected too. This costs one extra page fetch per source page with artwork; when the homepage cannot be fetched, the candidates are kept.

Code: `backend/services/paper_thumbnails/artwork.py`, `backend/services/paper_thumbnails/service.py::fetch_page_artwork`

## Thumbnail lookup failures never block paper hydration

Legacy catalog arXiv identifiers can be malformed, making thumbnail path construction raise ThumbnailGenerationError. Because the thumbnail is optional, _resolve_thumbnail_url returns None in that case so a single bad identifier cannot fail hydration of the paper or of a whole card batch.

Code: `backend/services/papers/service.py::PaperService._resolve_thumbnail_url`

## Thumbnail validation only rejects landscape or square renders

Older renders clipped the height and produced squat thumbnails around H/W 0.65. Validation rejects anything below a 1.0 height-to-width ratio to catch those, but stays permissive above it because PDF pages may use custom portrait dimensions.

Code: `backend/services/paper_thumbnails/service.py::MIN_THUMBNAIL_HEIGHT_TO_WIDTH_RATIO`

## Transient external PDF failures raise instead of falling back to a card

When an external paper's PDF URL fails transiently and no archived copy exists, thumbnail generation raises so the job retries later. Falling back to a metadata card would cache a generic thumbnail in place of the real first page and it would not be regenerated.

Code: `backend/services/paper_thumbnails/service.py::ThumbnailService.generate_external_thumbnail`

## External papers never get a generated title card

An external paper with neither a PDF nor usable source-page artwork gets no thumbnail: generation raises `ThumbnailUnavailableError`, nothing is written or uploaded, and the paper card shows the frontend's placeholder. Generated title cards (title text and hostname on white, and the bioRxiv/medRxiv metadata card) looked like real thumbnails, hid the gap from audits, and stopped every job from retrying. Real artwork for these papers comes from curation (`create-thumbnail`), which can read READMEs, project pages and model cards.

Code: `backend/services/paper_thumbnails/service.py::ThumbnailService.generate_external_thumbnail`


## Curation agents hand off artwork; the VPS publishes it

Remote curation jobs run without database or bucket access. When they find an official PDF or artwork for an external paper, they return its URL in `enrich.thumbnail_source` instead of uploading an image. The callback queues the existing durable thumbnail request on the job row, and the per-minute `process_curation_thumbnails` worker reads the source from the stored proposal (no schema change), fetches it through `fetch_public_resource`, applies the automatic pipeline's size and shape checks and its host-based rejection of platform cards and avatars (but not the `logo` path heuristic, since the agent has looked at the image and a release's own logo can be its artwork), and publishes it under a content-addressed `paper_<id>_source_pdf_<sha12>.jpg` or `paper_<id>_source_art_<sha12>.jpg` name, so a changed image always gets a new URL. Handoffs are accepted only for external papers, since arXiv papers always use their first page, and never from scheduled jobs.

Code: `backend/models/curation.py::CurationThumbnailSource`, `backend/services/paper_thumbnails/regeneration.py::publish_supplied_paper_thumbnail`

## External papers without a thumbnail go to a capped agent queue

The hourly `pwc-cron-queue-thumbnail-artwork` lane (:55, five minutes after the trending preload lane) first queues every top-trending external paper that still has no thumbnail: this week's top 50 and the all-time top 50, the two lists the homepage Trending tab and the trending preload lane use. These jobs ignore the minimum age and the daily cap, run at priority 10 ahead of other admin work, and are queued in trending order. On 2026-12-04, Qwen4-35B-A3B (134520) was the #1 trending paper. Its source was a Hugging Face model card whose og:image the preload rejects, so it had no thumbnail and would have waited 2½ days for the backlog queue below. The cooldown and the live-job check still apply, so a new external paper's own enrich job gets the first try.

After that, the lane queues backlog external papers that are at least 2 days old and still have no thumbnail. Each gets one admin-lane `enrich-paper` job under policy `thumbnail-artwork-v1` at priority 80, so it runs after other admin work, and at most one such job runs at a time. At most 20 backlog jobs are created per rolling 24 hours (trending jobs do not count), and a paper is not queued again within 30 days; this bounds agent cost on the 1,556-paper backlog of 2026-12-01. The preload lanes skip a paper while its artwork job or thumbnail request is live, so the automatic and agent paths never write the same paper at once.

A source host can refuse the VPS for a while even after the agent fetched it from HF Jobs (microsoft.ai did on 2026-12-01). Before queuing new papers, the lane re-queues failed handoffs whose paper still has no thumbnail: the worker refetches the URL the agent already chose, which costs no agent run, up to 3 attempts at least 12 hours apart and only within the 30-day cooldown. When a retry publishes the image, a standalone job that failed only on its thumbnail is marked completed; jobs inside a workflow keep their status so the workflow is not advanced out of band.

OpenReview answers both the VPS and Hugging Face Jobs with a bot challenge (HTTP 403) on `openreview.net/pdf` and `api2.openreview.net`; only the forum HTML is reachable, and only from Hugging Face Jobs. Its roughly 1,030 papers cannot be rendered from OpenReview, so the agent looks for the same paper's arXiv or proceedings PDF instead.

Code: `backend/services/external_paper_curation_service.py::enqueue_missing_thumbnail_artwork`, `deploy/cron_schedules.py`

## bioRxiv/medRxiv PDFs via requester-pays S3 with Europe PMC fallback

bioRxiv and medRxiv full-text PDFs come from their TDM requester-pays S3 bucket, which needs AWS credentials and incurs transfer cost. The credentials are optional: when unset, thumbnail generation falls back to Europe PMC PDF mirrors where available.

Code: `backend/config.py::Settings.biorxiv_aws_access_key_id`
