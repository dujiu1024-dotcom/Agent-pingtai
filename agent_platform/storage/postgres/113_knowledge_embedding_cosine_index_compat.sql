-- Keep the migration set replayable after 107 and 110.
--
-- The deployment runner applies each file once and records it in
-- platform_schema_migrations, but integration fixtures, downgrade/upgrade checks
-- and recovery drills replay the whole directory on an already-migrated database.
-- Three historical behaviours break that replay:
--   1. 006/098 declare the cosine index as
--      CREATE INDEX IF NOT EXISTS idx_knowledge_embeddings_cosine
--          ON knowledge_embeddings USING hnsw (embedding vector_cosine_ops);
--      107 removes the column typmod so 1024- and 1536-dimensional vectors can
--      share the table, and pgvector then rejects an HNSW index over an
--      unconstrained vector column ("column does not have dimensions").
--   2. 107 adds knowledge_embeddings_identity_key,
--      knowledge_embeddings_vector_dimensions_check and
--      knowledge_embeddings_lookup_idx without IF NOT EXISTS.
--   3. 110 adds platform_runs_lease_token_nonnegative without IF NOT EXISTS.
-- The historical files stay byte-identical because databases that already
-- applied them would abort on a checksum mismatch. Instead this migration binds
-- the historical cosine index name to the 1024 partial index and re-homes the
-- objects above under versioned names, so the originals can be created again on
-- the next replay while every constraint and index stays enforced exactly once.
-- No column type, row data or column is dropped.
BEGIN;

-- 1. Historical cosine index name bound to the 1024 partial expression index.
DROP INDEX IF EXISTS knowledge_embeddings_cosine_1024_idx;
DROP INDEX IF EXISTS idx_knowledge_embeddings_cosine;

CREATE INDEX idx_knowledge_embeddings_cosine
    ON knowledge_embeddings USING hnsw
    ((embedding::vector(1024)) vector_cosine_ops)
    WHERE dimensions = 1024;

-- 2. Re-home the objects that 107 and 110 create without IF NOT EXISTS.
ALTER TABLE knowledge_embeddings
    DROP CONSTRAINT IF EXISTS knowledge_embeddings_identity_key_v113,
    DROP CONSTRAINT IF EXISTS knowledge_embeddings_vector_dimensions_check_v113;

ALTER TABLE platform_runs
    DROP CONSTRAINT IF EXISTS platform_runs_lease_token_nonnegative_v113;

DROP INDEX IF EXISTS knowledge_embeddings_lookup_v113_idx;

DO $$
DECLARE
    target record;
BEGIN
    FOR target IN
        SELECT table_name, constraint_name
          FROM (VALUES
              ('knowledge_embeddings', 'knowledge_embeddings_identity_key'),
              ('knowledge_embeddings', 'knowledge_embeddings_vector_dimensions_check'),
              ('platform_runs', 'platform_runs_lease_token_nonnegative')
          ) AS planned(table_name, constraint_name)
    LOOP
        IF EXISTS (
            SELECT 1
              FROM pg_constraint c
              JOIN pg_class t ON t.oid = c.conrelid
             WHERE t.relname = target.table_name
               AND c.conname = target.constraint_name
        ) THEN
            EXECUTE format(
                'ALTER TABLE %I RENAME CONSTRAINT %I TO %I',
                target.table_name,
                target.constraint_name,
                target.constraint_name || '_v113'
            );
        END IF;
    END LOOP;
END
$$;

DO $$
BEGIN
    IF to_regclass('knowledge_embeddings_lookup_idx') IS NOT NULL THEN
        EXECUTE 'ALTER INDEX knowledge_embeddings_lookup_idx RENAME TO knowledge_embeddings_lookup_v113_idx';
    END IF;
END
$$;

COMMIT;
