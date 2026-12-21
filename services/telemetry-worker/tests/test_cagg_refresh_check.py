"""The refresh-job check fails closed: missing, duplicated, unscheduled or late jobs and a bucket mismatch are red."""

from telemetry_worker import cagg_refresh_check as c


def _ok_rows():
    return [
        c.JobRow("public.telemetry_10m", 1, True, 300, 120),
        c.JobRow("public.telemetry_1h", 2, True, 900, 600),
        c.JobRow("public.telemetry_1d", 3, True, 3600, 3000),
    ]


def test_healthy_jobs_pass():
    assert c.evaluate_jobs(_ok_rows()) == []


def test_missing_job_fails():
    problems = c.evaluate_jobs(_ok_rows()[:2])
    assert problems == ["public.telemetry_1d: 0 refresh jobs, expected 1"]


def test_no_jobs_at_all_fails_for_every_aggregate():
    assert len(c.evaluate_jobs([])) == 3


def test_duplicated_job_fails():
    rows = _ok_rows() + [c.JobRow("public.telemetry_10m", 9, True, 300, 60)]
    assert any("2 refresh jobs" in p for p in c.evaluate_jobs(rows))


def test_unscheduled_job_fails():
    rows = _ok_rows()
    rows[1] = c.JobRow("public.telemetry_1h", 2, False, 900, 60)
    assert any("not scheduled" in p for p in c.evaluate_jobs(rows))


def test_never_succeeded_fails():
    rows = _ok_rows()
    rows[0] = c.JobRow("public.telemetry_10m", 1, True, 300, None)
    assert any("never succeeded" in p for p in c.evaluate_jobs(rows))


def test_backup_length_gap_on_10m_job_passes():
    # 16 min backup + one 5 min interval + slack stays under the 45 min floor.
    rows = _ok_rows()
    rows[0] = c.JobRow("public.telemetry_10m", 1, True, 300, 44 * 60)
    assert c.evaluate_jobs(rows) == []


def test_stale_10m_job_fails():
    rows = _ok_rows()
    rows[0] = c.JobRow("public.telemetry_10m", 1, True, 300, 46 * 60)
    assert any("last succeeded 46 min ago" in p for p in c.evaluate_jobs(rows))


def test_stale_1d_job_uses_three_intervals():
    rows = _ok_rows()
    rows[2] = c.JobRow("public.telemetry_1d", 3, True, 3600, 3 * 3600 - 60)
    assert c.evaluate_jobs(rows) == []
    rows[2] = c.JobRow("public.telemetry_1d", 3, True, 3600, 3 * 3600 + 60)
    assert c.evaluate_jobs(rows) != []


def test_unexpected_cagg_job_fails():
    rows = _ok_rows() + [c.JobRow("public.other", 7, True, 300, 10)]
    assert any("unexpected" in p for p in c.evaluate_jobs(rows))


def test_parity_match_and_late_rows_pass():
    assert c.evaluate_parity((1, 2, 0, 100, 100, 100)) == []
    # Late rows: ingested after the refresh, not yet materialized.
    assert c.evaluate_parity((1, 2, 0, 105, 100, 100)) == []


def test_parity_dropped_values_fail():
    assert c.evaluate_parity((1, 2, 0, 100, 100, 0)) != []


def test_parity_invented_values_fail():
    assert c.evaluate_parity((1, 2, 0, 100, 100, 101)) != []


def test_parity_without_watermark_fails():
    assert c.evaluate_parity(None) != []


def test_missing_dsn_fails(monkeypatch):
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    assert c.main() == 1


def test_query_error_fails(monkeypatch):
    def boom(_dsn):
        raise RuntimeError("connection refused")

    monkeypatch.setenv("POSTGRES_URL", "postgresql://example.invalid/db")
    monkeypatch.setattr(c.psycopg2, "connect", boom)
    assert c.main() == 1


def test_parity_watermark_not_past_bucket_fails():
    # A materialization that lost its newest rows pulls the watermark back.
    assert any("watermark" in p for p in c.evaluate_parity((2, 2, 7, 100, 100, 100)))
    assert c.evaluate_parity((None, None, 0, 0, 0, 0)) != []


def test_parity_quiet_period_passes():
    # No raw rows since the watermark: the bucket is empty, nothing to compare.
    assert c.evaluate_parity((3, 2, 0, 0, 0, 0)) == []


def test_parity_skipped_when_last_run_failed():
    # A run that gave up on a lock: freshness decides, parity does not compare.
    assert c.evaluate_parity("last run of the telemetry_10m job is Failed; freshness decides") == []


class _Cursor:
    def __init__(self, rows):
        self.rows = list(rows)
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def fetchone(self):
        return self.rows.pop(0)


def test_read_parity_skips_after_failed_run():
    cur = _Cursor([("_timescaledb_internal", "_materialized_hypertable_11", 2, 1, "Failed")])
    assert isinstance(c.read_parity(cur), str)
    assert len(cur.executed) == 1


def test_read_parity_without_job_returns_none():
    assert c.read_parity(_Cursor([None])) is None
