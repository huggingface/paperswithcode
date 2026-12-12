"""Durable-data freshness SQL for operations jobs, keyed by job id."""

from __future__ import annotations

from backend.services.conference_deadline_service import FRESHNESS_SQL

OPERATIONS_FRESHNESS_QUERIES: dict[str, str] = {
    "send_research_digests": """
            WITH windows AS (
              SELECT
                date_trunc('week', (now() AT TIME ZONE 'UTC') - interval '8 hours')
                  + interval '8 hours' AS current_utc
            ),
            bounds AS (
              SELECT current_utc AT TIME ZONE 'UTC' AS current_window,
                     (current_utc - interval '7 days') AT TIME ZONE 'UTC' AS previous_window
              FROM windows
            )
            SELECT
              floor(extract(epoch FROM now() - b.current_window) / 60)::bigint
                AS current_window_age_minutes,
              count(d.*) FILTER (WHERE d.window_end = b.current_window) AS current_window_digests,
              count(d.*) FILTER (
                WHERE d.window_end = b.current_window AND d.status = 'sent'
              ) AS current_window_sent,
              count(d.*) FILTER (WHERE d.window_end = b.previous_window) AS previous_window_digests,
              count(d.*) FILTER (
                WHERE d.status = 'uncertain' AND d.window_end >= b.previous_window
              ) AS uncertain_digests,
              count(d.*) FILTER (
                WHERE d.status = 'pending' AND d.window_end < now() - interval '24 hours'
              ) AS overdue_pending_digests
            FROM bounds b
            LEFT JOIN research_digests d ON d.window_end >= b.previous_window
            GROUP BY b.current_window
        """,
    "update_hot_github_trending": """
            WITH hot_repositories AS (
                SELECT DISTINCT
                    r.id,
                    r.created_at AS repository_created_at,
                    r.num_stars_updated_at
                FROM repositories r
                JOIN paper_repositories pr
                  ON pr.repository_id = r.id
                 AND pr.is_official = TRUE
                JOIN papers p
                  ON p.id = pr.paper_id
                 AND p.is_latest_version = TRUE
                WHERE p.date_published >= now() - INTERVAL '30 days'
                  AND COALESCE(r.owner, '') != ''
                  AND COALESCE(r.name, '') != ''
            ),
            history AS (
                SELECT
                    hr.id,
                    hr.repository_created_at,
                    count(rsh.id) AS snapshot_count,
                    min(rsh.snapshot_at) AS first_snapshot_at,
                    max(rsh.snapshot_at) AS last_snapshot_at,
                    -- 404/451 repositories get no snapshot, but the job still
                    -- stamps num_stars_updated_at, which also drives selection.
                    COALESCE(
                        GREATEST(max(rsh.snapshot_at), hr.num_stars_updated_at),
                        hr.repository_created_at
                    ) AS last_checked_at
                FROM hot_repositories hr
                LEFT JOIN repository_star_history rsh
                  ON rsh.repository_id = hr.id
                GROUP BY hr.id, hr.repository_created_at, hr.num_stars_updated_at
            ),
            stale_papers AS (
                SELECT count(DISTINCT p.id) AS count
                FROM papers p
                JOIN paper_repositories pr
                  ON pr.paper_id = p.id
                 AND pr.is_official = TRUE
                JOIN hot_repositories hr ON hr.id = pr.repository_id
                JOIN repositories r ON r.id = hr.id
                LEFT JOIN LATERAL (
                    (
                        SELECT h.num_stars, 0 AS preference
                        FROM repository_star_history h
                        WHERE h.repository_id = r.id
                          AND h.snapshot_at <= now() - INTERVAL '24 hours'
                        ORDER BY h.snapshot_at DESC
                        LIMIT 1
                    )
                    UNION ALL
                    (
                        SELECT h.num_stars, 1 AS preference
                        FROM repository_star_history h
                        WHERE h.repository_id = r.id
                          AND h.snapshot_at < now() - INTERVAL '30 minutes'
                        ORDER BY h.snapshot_at ASC
                        LIMIT 1
                    )
                    ORDER BY preference
                    LIMIT 1
                ) base ON TRUE
                WHERE p.is_latest_version = TRUE
                  AND p.date_published >= CURRENT_DATE - INTERVAL '365 days'
                  AND r.trending_score > 0
                  AND (
                    (p.trending_score IS NULL AND r.num_stars > base.num_stars)
                    OR (
                      p.trending_score IS NOT NULL
                      AND p.trending_score_updated_at < r.trending_score_updated_at
                    )
                  )
            )
            SELECT
                max(last_snapshot_at) AS last_write,
                count(*) AS hot_repository_count,
                count(*) FILTER (
                  WHERE last_snapshot_at > now() - interval '30 minutes'
                ) AS recent_writes,
                count(*) FILTER (
                  WHERE snapshot_count = 1
                    AND first_snapshot_at < now() - interval '30 minutes'
                ) AS one_snapshot_over_30m,
                (SELECT count FROM stale_papers) AS stale_paper_scores,
                COALESCE(
                  EXTRACT(EPOCH FROM (
                    now() - min(last_checked_at)
                      FILTER (
                        WHERE last_checked_at < now() - interval '15 minutes'
                      )
                  )) / 60,
                  0
                )::bigint AS oldest_eligible_wait_minutes
            FROM history
        """,
    "update_github_stars": """
            SELECT max(num_stars_updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE num_stars_updated_at > now() - interval '6 hours'
                   ) AS recent_writes
            FROM repositories
            WHERE num_stars_updated_at IS NOT NULL
        """,
    "update_citations": """
            SELECT max(citation_updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE citation_updated_at > now() - interval '6 hours'
                   ) AS recent_writes
            FROM papers
        """,
    "extract_urls": """
            WITH extracted AS (
                SELECT created_at FROM repositories WHERE source = 'ai_extraction'
                UNION ALL
                SELECT created_at FROM project_pages WHERE source = 'ai_extraction'
            )
            SELECT max(created_at) AS last_write,
                   count(*) FILTER (
                     WHERE created_at > now() - interval '7 days'
                   ) AS recent_writes
            FROM extracted
        """,
    "calculate_trending_scores": """
            SELECT max(trending_score_updated_at) AS last_write,
                   count(*) AS eligible_population,
                   count(*) FILTER (
                     WHERE trending_score_updated_at > now() - interval '6 hours'
                   ) AS recent_writes,
                   count(*) FILTER (
                     WHERE trending_score > 0
                       AND trending_score_updated_at > now() - interval '24 hours'
                   ) AS fresh_positive_scores
            FROM repositories
        """,
    "calculate_paper_trending_scores": """
            SELECT max(trending_score_updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE is_latest_version
                       AND date_published >= CURRENT_DATE - interval '365 days'
                   ) AS eligible_population,
                   count(*) FILTER (
                     WHERE trending_score_updated_at > now() - interval '6 hours'
                   ) AS recent_writes,
                   count(*) FILTER (
                     WHERE github_trending_component > 0
                       AND trending_score_updated_at > now() - interval '24 hours'
                   ) AS fresh_github_component_scores
            FROM papers
        """,
    "update_hf_artifacts": """
            SELECT GREATEST(
                     COALESCE((SELECT max(fetched_at) FROM hf_artifacts), '-infinity'::timestamp),
                     COALESCE((SELECT max(hf_artifacts_scanned_at) FROM papers), '-infinity'::timestamp),
                     COALESCE((SELECT max(created_at) FROM paper_hf_artifacts), '-infinity'::timestamp)
                   ) AS last_write,
                   (
                     SELECT count(*)
                     FROM hf_artifacts
                     WHERE fetched_at > now() - interval '6 hours'
                   ) AS recent_writes,
                   (
                     SELECT count(*)
                     FROM papers
                     WHERE hf_artifacts_scanned_at > now() - interval '6 hours'
                   ) AS papers_scanned,
                   (
                     SELECT count(*)
                     FROM paper_hf_artifacts
                     WHERE created_at > now() - interval '24 hours'
                   ) AS links_created
        """,
    "import_hf_daily_papers": None,
    "enqueue_hf_daily_paper_curation": """
            WITH daily_workflows AS (
                SELECT workflow.*,
                       workflow.cohort_date >= CURRENT_DATE - 7 AS in_cohort
                FROM paper_curation_workflows AS workflow
                WHERE EXISTS (
                    SELECT 1
                    FROM paper_curation_jobs AS job
                    WHERE job.parent_workflow_id = workflow.id
                      AND job.trigger = 'hf-daily-cron'
                )
            ), workflow_metrics AS (
                SELECT max(updated_at) AS last_write,
                       count(*) FILTER (WHERE status = 'queued') AS queued_workflows,
                       count(*) FILTER (WHERE status = 'running') AS running_workflows,
                       count(*) FILTER (WHERE status = 'deferred') AS deferred_workflows,
                       -- Only the rolling seven-day cohort the enqueuer revisits;
                       -- older partials are settled validator rejections.
                       count(*) FILTER (
                           WHERE status = 'failed' AND in_cohort
                       ) AS failed_workflows,
                       count(*) FILTER (
                           WHERE status = 'partial' AND in_cohort
                       ) AS partial_workflows
                FROM daily_workflows
            ), job_metrics AS (
                SELECT count(*) FILTER (WHERE status = 'queued') AS queued_jobs,
                       count(*) FILTER (WHERE status IN ('dispatching','running')) AS running_jobs,
                       EXTRACT(EPOCH FROM (now() - min(created_at) FILTER (
                           WHERE status = 'queued'))) / 60 AS oldest_queued_age_minutes,
                       EXTRACT(EPOCH FROM (now() - min(
                           COALESCE(started_at, created_at)
                       ) FILTER (WHERE status IN ('dispatching','running')))) / 60
                           AS oldest_running_age_minutes
                FROM paper_curation_jobs
                WHERE trigger = 'hf-daily-cron'
            )
            SELECT workflow_metrics.*,
                   job_metrics.*,
                   state.dispatch_enabled,
                   state.paused_at,
                   state.pause_condition
            FROM workflow_metrics
            CROSS JOIN job_metrics
            LEFT JOIN paper_curation_scheduler_state AS state ON state.id = 1
        """,
    "enqueue_hf_trending_model_curation": """
            WITH candidate_metrics AS (
                SELECT max(last_seen_at) AS last_write,
                   count(*) FILTER (WHERE status IN ('discovered','queued','resolving')) AS active,
                   count(*) FILTER (WHERE status = 'resolved') AS resolved,
                   count(*) FILTER (
                       WHERE status = 'failed'
                         AND last_seen_at > now() - interval '7 days'
                   ) AS failed
                FROM trending_model_candidates
            ), workflow_metrics AS (
                SELECT count(*) FILTER (WHERE status = 'failed') AS failed_workflows,
                       count(*) FILTER (WHERE status = 'partial') AS partial_workflows
                FROM paper_curation_workflows AS workflow
                WHERE workflow.status IN ('failed', 'partial')
                  AND workflow.cohort_date >= CURRENT_DATE - 7
                  AND EXISTS (
                    SELECT 1 FROM paper_curation_jobs AS job
                    WHERE job.parent_workflow_id = workflow.id
                      AND job.trigger = 'hf-trending-cron'
                )
                  AND NOT EXISTS (
                    SELECT 1 FROM paper_curation_workflows AS later
                    WHERE later.paper_id = workflow.paper_id
                      AND later.created_at > workflow.created_at
                      AND later.status IN ('completed', 'satisfied')
                )
            )
            SELECT candidate_metrics.*, workflow_metrics.*
            FROM candidate_metrics CROSS JOIN workflow_metrics
        """,
    "enqueue_benchmark_gap_review": """
            SELECT max(reviewed_at) AS last_write,
                   count(*) FILTER (WHERE status = 'approved') AS approved,
                   count(*) FILTER (WHERE status = 'promoted') AS promoted,
                   count(*) FILTER (WHERE status = 'rejected') AS rejected
            FROM benchmark_curation_candidates
        """,
    "sweep_conference_deadlines": FRESHNESS_SQL,
    "merge_duplicate_authors": """
            SELECT count(*) AS merged_author_aliases FROM author_aliases
        """,
    "link_google_scholar_profiles": """
            SELECT greatest(max(s2_checked_at), max(serpapi_checked_at))
                       AS last_write,
                   count(*) AS candidates,
                   count(*) FILTER (WHERE serpapi_evidence IS NOT NULL)
                     AS profiles_read,
                   (SELECT count(*) FROM author_google_scholar_profiles)
                     AS linked_authors,
                   max(s2_checked_at) AS last_s2_check,
                   max(serpapi_checked_at) AS last_profile_read
            FROM author_google_scholar_candidates
        """,
    "refresh_conference_deadlines": FRESHNESS_SQL,
    "refresh_x_post_likes": """
            SELECT max(last_read_at) AS last_write,
                   count(*) FILTER (WHERE next_read_at IS NOT NULL) AS tracked_posts
            FROM x_post_metrics
        """,
    "link_abstract_mentions": """
            SELECT max(created_at) AS last_write,
                   count(*) FILTER (WHERE created_at > now() - interval '3 hours')
                       AS recent_writes
            FROM paper_abstract_mentions
        """,
    "judge_research_topics": """
            WITH followed AS (
              SELECT DISTINCT s.topic_id FROM research_topic_follows s
              JOIN research_topics t ON t.id = s.topic_id
              WHERE t.backfill_status = 'done'
            ), recent AS (
              SELECT id, created_at FROM papers
              WHERE is_latest_version
                AND date_published BETWEEN current_date - 90 AND current_date
            )
            SELECT (SELECT max(judged_at) FROM research_topic_verdicts) AS last_write,
                   (SELECT count(*) FROM research_topic_verdicts
                    WHERE judged_at > now() - interval '3 hours') AS recent_writes,
                   (SELECT extract(epoch FROM now() - min(r.created_at)) / 60
                    FROM recent r CROSS JOIN followed f
                    WHERE NOT EXISTS (
                      SELECT 1 FROM research_topic_verdicts v
                      WHERE v.topic_id = f.topic_id AND v.paper_id = r.id
                    )) AS oldest_unjudged_age_minutes,
                   (SELECT extract(epoch FROM now() - min(t.created_at)) / 60
                    FROM research_topics t
                    WHERE t.backfill_status IN ('pending', 'running')
                      AND t.id IN (SELECT topic_id FROM research_topic_follows))
                       AS oldest_pending_backfill_minutes,
                   (SELECT count(*) FROM research_topics t
                    WHERE t.backfill_status = 'failed'
                      AND t.id IN (SELECT topic_id FROM research_topic_follows))
                       AS failed_backfills
        """,
    "backfill_research_topics": """
            SELECT greatest(max(backfill_finished_at), max(backfill_claimed_at))
                       AS last_write,
                   (SELECT extract(epoch FROM now() - min(t.created_at)) / 60
                    FROM research_topics t
                    WHERE t.backfill_status IN ('pending', 'running')
                      AND t.id IN (SELECT topic_id FROM research_topic_follows))
                       AS oldest_pending_backfill_minutes,
                   count(*) FILTER (
                     WHERE backfill_status = 'failed'
                       AND id IN (SELECT topic_id FROM research_topic_follows)
                   ) AS failed_backfills
            FROM research_topics
        """,
    "rescan_abstract_mentions": None,
    "warm_paper_suggested_questions": """
            WITH home_feed AS (
                SELECT id
                FROM papers
                WHERE is_latest_version = TRUE
                  AND date_published >= CURRENT_DATE - 6
                  -- The home feed lists only trending-scored papers.
                  AND trending_score IS NOT NULL
                ORDER BY trending_score DESC, id
                LIMIT 90
            )
            SELECT (SELECT max(created_at) FROM paper_suggested_questions)
                       AS last_write,
                   (SELECT count(*) FROM paper_suggested_questions
                    WHERE created_at > now() - interval '3 hours')
                       AS recent_writes,
                   count(*) AS visible_papers,
                   count(*) FILTER (
                     WHERE NOT EXISTS (
                       SELECT 1 FROM paper_suggested_questions AS questions
                       WHERE questions.paper_id = home_feed.id
                     )
                   ) AS visible_missing
            FROM home_feed
        """,
    "sync_hf_organizations": """
            SELECT max(last_hf_synced_at) AS last_write,
                   count(*) FILTER (
                     WHERE last_hf_synced_at > now() - interval '30 hours'
                   ) AS recent_writes
            FROM organizations
            WHERE is_featured = TRUE
              AND slug IN (
                'microsoft','google','nvidia','anthropic','deepseek-ai','facebook',
                'qwen','black-forest-labs','stabilityai','moonshotai','zai-org',
                'bytedance','bytedance-seed','mistralai','allenai','xai-org',
                'openai','apple','tencent','minimaxai','baidu','sensenova',
                'ultralytics','openbmb'
              )
        """,
    "sync_hf_author_profiles": """
            SELECT max(updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE updated_at > now() - interval '30 hours'
                   ) AS recent_writes,
                   count(*) AS linked_authors
            FROM authors
            WHERE hf_username IS NOT NULL
        """,
    "link_openalex_organizations": """
            SELECT count(*) AS openalex_links,
                   count(DISTINCT po.paper_id) FILTER (
                     WHERE p.date_published >= CURRENT_DATE - 60
                   ) AS recent_linked_papers
            FROM paper_organizations po
            JOIN papers p ON p.id = po.paper_id
            WHERE po.source = 'openalex'
        """,
    "calculate_organization_trending_scores": """
            SELECT max(o.trending_score_updated_at) AS last_write,
                   count(h.organization_id) FILTER (
                     WHERE h.snapshot_date = CURRENT_DATE
                   ) AS recent_writes,
                   count(DISTINCT o.id) AS featured_organizations,
                   count(DISTINCT o.id) FILTER (
                     WHERE h.organization_id IS NULL
                   ) AS missing_today_snapshots
            FROM organizations o
            LEFT JOIN organization_trending_history h
              ON h.organization_id = o.id
             AND h.snapshot_date = CURRENT_DATE
            WHERE o.is_featured = TRUE
              AND o.slug IN (
                'microsoft','google','nvidia','anthropic','deepseek-ai','facebook',
                'qwen','black-forest-labs','stabilityai','moonshotai','zai-org',
                'bytedance','bytedance-seed','mistralai','allenai','xai-org',
                'openai','apple','tencent','minimaxai','baidu','sensenova',
                'ultralytics','openbmb'
              )
        """,
    "refresh_paper_embeddings": """
            WITH active_generation AS (
                SELECT id
                FROM paper_embedding_generations
                WHERE status = 'active'
            )
            SELECT max(e.created_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.created_at > now() - interval '6 hours'
                   ) AS recent_writes,
                   (
                     SELECT count(*)
                     FROM papers p
                     CROSS JOIN active_generation g
                     LEFT JOIN paper_embeddings missing
                       ON missing.paper_id = p.id
                      AND missing.generation_id = g.id
                     WHERE p.is_latest_version
                       AND missing.paper_id IS NULL
                   ) AS missing_embeddings,
                   COALESCE((
                     SELECT (run.details ->> 'content_hash_mismatches')::bigint
                     FROM embedding_pipeline_runs AS run
                     CROSS JOIN active_generation AS latest_generation
                     WHERE run.generation_id = latest_generation.id
                       AND run.kind = 'import'
                       AND run.status = 'complete'
                     ORDER BY run.completed_at DESC NULLS LAST
                     LIMIT 1
                   ), 0) AS content_hash_mismatches
            FROM paper_embeddings e
            JOIN active_generation g ON g.id = e.generation_id
        """,
    "preload_thumbnails": None,
    "mirror_thumbnails_to_disk": None,
    "link_methods_by_references": """
            SELECT max(methods_scanned_at) AS last_write,
                   count(*) FILTER (
                     WHERE methods_scanned_at > now() - interval '8 days'
                   ) AS recent_writes
            FROM papers
        """,
    "backfill_method_keywords": """
            WITH current_run AS (
                SELECT keyword_catalog_sha256
                FROM method_keyword_backfill_runs
                ORDER BY started_at DESC NULLS LAST, updated_at DESC
                LIMIT 1
            )
            SELECT max(updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE updated_at > now() - interval '26 hours'
                   ) AS recent_writes,
                   count(*) FILTER (
                     WHERE status = 'running'
                       AND updated_at < now() - interval '26 hours'
                   ) AS stale_running,
                   count(*) FILTER (WHERE status = 'running') AS running_runs,
                   count(*) FILTER (WHERE status = 'failed') AS failed_runs,
                   COALESCE(EXTRACT(EPOCH FROM (
                     now() - min(started_at) FILTER (WHERE status = 'running')
                   )) / 60, 0)::bigint AS blocking_run_age_minutes,
                   COALESCE(EXTRACT(EPOCH FROM (
                     now() - max(updated_at) FILTER (WHERE status = 'running')
                   )) / 60, 0)::bigint AS checkpoint_age_minutes,
                   max(cursor_paper_id) FILTER (WHERE status = 'running') AS resume_cursor
            FROM method_keyword_backfill_runs
            WHERE keyword_catalog_sha256 = (
                SELECT keyword_catalog_sha256 FROM current_run
            )
        """,
    "backfill_method_references": """
            WITH frontier AS (
                SELECT min(month_start) AS month_start
                FROM method_reference_backfill_months
                WHERE status != 'complete'
            )
            SELECT count(*) AS total_partitions,
                   count(*) FILTER (WHERE status != 'complete') AS incomplete_partitions,
                   count(*) FILTER (
                       WHERE eligible_papers != processed_papers + unresolvable_papers
                   ) AS unaccounted_partitions,
                   max(updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE updated_at > now() - interval '12 hours'
                   ) AS recent_writes,
                   count(*) FILTER (
                     WHERE status = 'running'
                       AND month_start = (SELECT month_start FROM frontier)
                       AND updated_at < now() - interval '7 hours'
                   ) AS stale_running,
                   count(*) FILTER (
                     WHERE status = 'failed'
                       AND month_start = (SELECT month_start FROM frontier)
                   ) AS failed_runs,
                   sum(retryable_failures) FILTER (
                     WHERE month_start = (SELECT month_start FROM frontier)
                   ) AS retryable_failures,
                   count(*) FILTER (
                     WHERE month_start = (SELECT month_start FROM frontier)
                       AND last_error ILIKE '%429%'
                   ) AS provider_429_rows,
                   COALESCE(EXTRACT(EPOCH FROM (
                     now() - min(started_at) FILTER (
                       WHERE status = 'running'
                         AND month_start = (SELECT month_start FROM frontier)
                     )
                   )) / 60, 0)::bigint AS blocking_run_age_minutes,
                   max(cursor_paper_id) FILTER (
                     WHERE status = 'running'
                       AND month_start = (SELECT month_start FROM frontier)
                   ) AS resume_cursor
            FROM method_reference_backfill_months
        """,
    "link_papers_by_task_keywords": None,
    "process_curation_thumbnails": """
            SELECT max(COALESCE(thumbnail_finished_at, thumbnail_requested_at)) AS last_write,
                   count(*) FILTER (
                     WHERE thumbnail_finished_at > now() - interval '35 minutes'
                   ) AS recent_writes,
                   count(*) FILTER (WHERE thumbnail_status = 'queued') AS queued,
                   count(*) FILTER (WHERE thumbnail_status = 'processing') AS processing,
                   count(*) FILTER (
                     WHERE thumbnail_status = 'processing'
                       AND thumbnail_claimed_at < now() - interval '30 minutes'
                   ) AS stale_processing,
                   count(*) FILTER (
                     WHERE thumbnail_status = 'failed'
                       AND thumbnail_finished_at > now() - interval '24 hours'
                   ) AS failed,
                   COALESCE(EXTRACT(EPOCH FROM (
                     now() - min(thumbnail_requested_at)
                       FILTER (WHERE thumbnail_status = 'queued')
                   )) / 60, 0)::bigint AS oldest_wait_minutes
            FROM paper_curation_jobs
            WHERE thumbnail_status IS NOT NULL
        """,
}
