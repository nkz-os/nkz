-- =============================================================================
-- Migration 128: covering index for exact per-series reads of telemetry_measurements
-- =============================================================================
-- Predicates: tenant_id, entity_id, attribute_name, observed_at range; the value
-- is included, so min, max, last and circular means over days of raw rows are
-- served from the index alone (index-only scans on the uncompressed chunks).
--
-- Additive, expand-only. No BEGIN/COMMIT, and it must run OUTSIDE a transaction
-- block (psql without -1 / --single-transaction): transaction_per_chunk builds
-- and commits each chunk's index on its own, so writers wait only while their
-- own chunk is indexed. Applied manually, at a time when the newest chunk holds
-- few rows (shortly after a chunk boundary).
--
-- Idempotent. A valid index -> nothing to do. A build cut midway leaves the
-- index INVALID on the hypertable with only some chunks indexed, and
-- CREATE INDEX IF NOT EXISTS alone would skip it: that leftover is dropped and
-- rebuilt. lock_timeout keeps the DROP and each chunk's lock from queueing
-- writers behind a long transaction; on a lock timeout, run the file again.
-- Rollback: DROP INDEX IF EXISTS public.idx_telemetry_measurements_series_cover;
-- =============================================================================

SET lock_timeout = '5s';

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_index
               WHERE indexrelid = to_regclass('public.idx_telemetry_measurements_series_cover')
                 AND NOT indisvalid) THEN
        DROP INDEX public.idx_telemetry_measurements_series_cover;
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_telemetry_measurements_series_cover
    ON public.telemetry_measurements (tenant_id, entity_id, attribute_name, observed_at)
    INCLUDE (value)
    WITH (timescaledb.transaction_per_chunk);

COMMENT ON INDEX public.idx_telemetry_measurements_series_cover IS
    'Covering index for exact per-series reads (min, max, last, circular mean) over raw rows.';

RESET lock_timeout;
