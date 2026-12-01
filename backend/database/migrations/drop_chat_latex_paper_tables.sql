-- Drop the retired private LaTeX paper storage (feature removed in #1283).
-- Destructive: deletes every latex_paper artifact and its versions, figures and
-- cleanup queue. Run as postgres once with search_path public and once with
-- search_path staging,public, after both environments run a release without
-- LaTeX paper code. Bucket objects under the paper prefixes are not touched.
BEGIN;

DO $$
BEGIN
    IF current_schema() NOT IN ('staging', 'public') THEN
        RAISE EXCEPTION
            'drop_chat_latex_paper_tables.sql must run with search_path staging,public or public';
    END IF;
END $$;

DELETE FROM chat_artifacts WHERE kind = 'latex_paper';

DROP INDEX IF EXISTS idx_chat_artifacts_preview_head;
DROP INDEX IF EXISTS idx_chat_artifacts_source_head;
DROP INDEX IF EXISTS uq_chat_artifacts_session_latex_paper;

ALTER TABLE chat_artifacts
    DROP CONSTRAINT IF EXISTS chat_artifacts_preview_head_version_fkey,
    DROP CONSTRAINT IF EXISTS chat_artifacts_source_head_version_fkey;
ALTER TABLE chat_artifacts
    DROP COLUMN IF EXISTS preview_head_version_id,
    DROP COLUMN IF EXISTS source_head_version_id;

DROP TABLE IF EXISTS chat_latex_paper_figure_references;
DROP TABLE IF EXISTS chat_latex_paper_figure_blobs;
DROP TABLE IF EXISTS chat_latex_paper_storage_cleanup;
DROP TABLE IF EXISTS chat_latex_paper_versions;

ALTER TABLE chat_artifacts
    DROP CONSTRAINT IF EXISTS chat_artifacts_kind_check;
ALTER TABLE chat_artifacts
    ADD CONSTRAINT chat_artifacts_kind_check CHECK (kind = 'posterly');

COMMIT;
