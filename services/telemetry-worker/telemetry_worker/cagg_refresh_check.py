"""Check of the continuous-aggregate refresh jobs of migration 129.

telemetry_10m, telemetry_1h and telemetry_1d are refreshed by one
`nkz_refresh_cagg_nowait` job each. A job that gives up on a busy lock fails
and retries, which is expected for a while; a job that stops succeeding, is
unscheduled, is missing or is duplicated is not, and nothing else reports it.

The check fails when:

* an aggregate does not have exactly one job, or its job is not scheduled;
* a job has never succeeded, or its last success is older than
  max(3 x its interval, 45 min) (a backup of up to ~16 min plus one interval
  stays below that for the 10-minute job);
* the watermark of telemetry_10m is behind raw rows that the last successful
  refresh covered (with no such rows, a quiet period, there is nothing to
  compare), or the last bucket that refresh covered disagrees with the raw rows: fewer values
  than the rows ingested before the last successful refresh (data dropped), or
  more than all raw rows of the bucket (data invented). Rows that arrive late
  sit between the two and do not fail the check.

Any query error is a failure too. Runs as nkz_core, the owner of the jobs, in a
read-only session.
Exit code is the result: 0 green, 1 red.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass

import psycopg2
from psycopg2 import sql

logger = logging.getLogger("cagg-refresh-check")

EXPECTED_CAGGS = ("public.telemetry_10m", "public.telemetry_1h", "public.telemetry_1d")
MIN_STALE_S = 45 * 60

JOBS_SQL = """
SELECT j.config->>'cagg'::text AS cagg,
       j.job_id,
       j.scheduled,
       extract(epoch FROM j.schedule_interval)::bigint AS interval_s,
       extract(epoch FROM now() - s.last_successful_finish)::bigint AS since_success_s
FROM timescaledb_information.jobs j
LEFT JOIN timescaledb_information.job_stats s USING (job_id)
WHERE j.proc_schema = 'public' AND j.proc_name = 'nkz_refresh_cagg_nowait'
"""

ERRORS_SQL = """
SELECT e.job_id, e.sqlerrcode, count(*)
FROM timescaledb_information.job_errors e
JOIN timescaledb_information.jobs j USING (job_id)
WHERE j.proc_schema = 'public' AND j.proc_name = 'nkz_refresh_cagg_nowait'
  AND e.start_time > now() - interval '24 hours'
GROUP BY 1, 2
ORDER BY 1, 2
"""

# Where to compare: the 10m materialization table, its watermark and the start
# of the last run of its job (only used when that run succeeded).
PARITY_META_SQL = """
SELECT h.schema_name, h.table_name,
       _timescaledb_internal.to_timestamp(_timescaledb_internal.cagg_watermark(ca.mat_hypertable_id)),
       s.last_run_started_at, s.last_run_status
FROM _timescaledb_catalog.continuous_agg ca
JOIN _timescaledb_catalog.hypertable h ON h.id = ca.mat_hypertable_id
JOIN timescaledb_information.jobs j
  ON j.proc_schema = 'public' AND j.proc_name = 'nkz_refresh_cagg_nowait'
 AND j.config->>'cagg'::text = 'public.telemetry_10m'
JOIN timescaledb_information.job_stats s ON s.job_id = j.job_id
WHERE ca.user_view_schema = 'public' AND ca.user_view_name = 'telemetry_10m'
"""

# One bucket that run fully covered (its window ends 5 min before its start),
# chosen by time and not by the watermark, so a materialization that lost rows
# cannot hide by pulling the watermark back. Only rows ingested 5 min before the
# run started must be in it. Every read is bounded to at most 70 min of
# observed_at (source index) or one bucket (materialization index), and the
# materialization is read directly, not through the real-time view.
PARITY_SQL = """
WITH b AS (SELECT time_bucket('10 minutes', %(started)s::timestamptz - interval '20 minutes') AS b)
SELECT b.b,
       (SELECT count(*) FROM telemetry_measurements m
         WHERE m.observed_at >= greatest(%(wm)s::timestamptz, b.b - interval '1 hour')
           AND m.observed_at < b.b + interval '10 minutes'
           AND m.ingested_at < %(started)s::timestamptz - interval '5 minutes') AS raw_behind_watermark,
       (SELECT count(*) FROM telemetry_measurements m
         WHERE m.observed_at >= b.b AND m.observed_at < b.b + interval '10 minutes') AS raw_total,
       (SELECT count(*) FROM telemetry_measurements m
         WHERE m.observed_at >= b.b AND m.observed_at < b.b + interval '10 minutes'
           AND m.ingested_at < %(started)s::timestamptz - interval '5 minutes') AS raw_before_refresh,
       (SELECT coalesce(sum(num_vals(t.stats_summary)), 0)::bigint FROM {mat} t
         WHERE t.bucket = b.b) AS materialized
FROM b
"""


@dataclass(frozen=True)
class JobRow:
    cagg: str
    job_id: int
    scheduled: bool
    interval_s: int
    since_success_s: int | None


def evaluate_jobs(rows: list[JobRow]) -> list[str]:
    """Problems with the refresh jobs; empty when every aggregate is healthy."""
    problems: list[str] = []
    for cagg in EXPECTED_CAGGS:
        mine = [r for r in rows if r.cagg == cagg]
        if len(mine) != 1:
            problems.append(f"{cagg}: {len(mine)} refresh jobs, expected 1")
            continue
        job = mine[0]
        limit_s = max(3 * job.interval_s, MIN_STALE_S)
        if not job.scheduled:
            problems.append(f"{cagg}: job {job.job_id} is not scheduled")
        elif job.since_success_s is None:
            problems.append(f"{cagg}: job {job.job_id} has never succeeded")
        elif job.since_success_s > limit_s:
            problems.append(
                f"{cagg}: job {job.job_id} last succeeded {job.since_success_s // 60} min ago "
                f"(limit {limit_s // 60} min)"
            )
    for extra in sorted({r.cagg for r in rows} - set(EXPECTED_CAGGS)):
        problems.append(f"{extra}: unexpected refresh job")
    return problems


def evaluate_parity(row: tuple | None | str) -> list[str]:
    """Problems with the last closed 10-minute bucket; empty when it matches."""
    if isinstance(row, str):
        logger.info("parity skipped: %s", row)
        return []
    if row is None:
        return ["telemetry_10m: no watermark or no refresh job to compare against"]
    bucket, watermark, raw_behind, raw_total, raw_before, materialized = row
    if bucket is None or watermark is None:
        return ["telemetry_10m: no watermark or no successful refresh to compare against"]
    if bucket >= watermark:
        if raw_behind:
            return [
                f"telemetry_10m: watermark {watermark} is behind {raw_behind} raw rows "
                f"that the last refresh covered (up to bucket {bucket})"
            ]
        return []  # No data since the watermark: nothing to compare.
    if materialized < raw_before:
        return [
            f"telemetry_10m bucket {bucket}: {materialized} values materialized, "
            f"{raw_before} raw rows were ingested before the last refresh"
        ]
    if materialized > raw_total:
        return [f"telemetry_10m bucket {bucket}: {materialized} values materialized, only {raw_total} raw rows"]
    return []


def read_parity(cur) -> tuple | None | str:
    """The parity row; None when there is nothing to compare against; a str when skipped."""
    cur.execute(PARITY_META_SQL)
    meta = cur.fetchone()
    if meta is None:
        return None
    schema, table, watermark, started, status = meta
    if status != "Success" or started is None:
        return f"last run of the telemetry_10m job is {status}; freshness decides"
    cur.execute(
        sql.SQL(PARITY_SQL).format(mat=sql.Identifier(schema, table)),
        {"started": started, "wm": watermark},
    )
    bucket, raw_behind, raw_total, raw_before, materialized = cur.fetchone()
    return bucket, watermark, raw_behind, raw_total, raw_before, materialized


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    dsn = os.getenv("POSTGRES_URL", "")
    if not dsn:
        logger.error("POSTGRES_URL is not set, so there is nothing to check")
        return 1
    conn = None
    try:
        conn = psycopg2.connect(dsn)
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute("SET statement_timeout = '30s'")
            cur.execute(JOBS_SQL)
            jobs = [JobRow(*r) for r in cur.fetchall()]
            cur.execute(ERRORS_SQL)
            errors = cur.fetchall()
            parity = read_parity(cur)
    except Exception as exc:
        logger.error("RESULT: FAILED — the check could not read the jobs: %s", exc)
        return 1
    finally:
        if conn is not None:
            conn.close()

    for job_id, code, count in errors:
        logger.info("job %s: %s failures with %s in the last 24 h", job_id, count, code)
    problems = evaluate_jobs(jobs) + evaluate_parity(parity)
    if problems:
        for p in problems:
            logger.error("RESULT: FAILED — %s", p)
        return 1
    logger.info("RESULT: OK — %d refresh jobs on time; last closed 10-minute bucket matches", len(jobs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
