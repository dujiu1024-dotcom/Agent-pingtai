-- Keep the historical cosine index name usable on the dual-dimension vector column.
--
-- 006 and 098 declare the cosine index as
--   CREATE INDEX IF NOT EXISTS idx_knowledge_embeddings_cosine
--       ON knowledge_embeddings USING hnsw (embedding vector_cosine_ops);
-- 107 removes the column typmod so 1024- and 1536-dimensional embeddings can
-- share the table, and replaces that index with two partial expression indexes.
-- pgvector rejects an HNSW index over an unconstrained vector column with
-- "column does not have dimensions", so replaying the historical migrations
-- (integration fixtures, disaster-recovery drills, downgrade/upgrade checks)
-- fails once 107 has been applied, because the old name no longer exists and
-- CREATE INDEX IF NOT EXISTS is keyed on the name only.
--
-- This migration binds the historical index name to the 1024 partial expression
-- index. Historical replays then short-circuit on the name, 1536 rows stay
-- covered by knowledge_embeddings_cosine_1536_idx, and no data or column type is
-- rewritten. Only index DDL is executed, so the table stays readable throughout.
BEGIN;

DROP INDEX IF EXISTS knowledge_embeddings_cosine_1024_idx;
DROP INDEX IF EXISTS idx_knowledge_embeddings_cosine;

CREATE INDEX idx_knowledge_embeddings_cosine
    ON knowledge_embeddings USING hnsw
    ((embedding::vector(1024)) vector_cosine_ops)
    WHERE dimensions = 1024;

COMMIT;
