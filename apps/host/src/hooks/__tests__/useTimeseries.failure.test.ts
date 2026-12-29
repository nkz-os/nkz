/** useTimeseries: a failed request leaves its reason, never the text it carried. */
import { describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

const { series } = vi.hoisted(() => ({ series: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { getTimeseriesData: series, getTimeseriesStats: vi.fn(async () => ({})) } }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn(), debug: vi.fn(), log: vi.fn() } }));

import { useTimeseries } from '../useTimeseries';

describe('useTimeseries failure', () => {
  it.each([
    [Object.assign(new Error('Request failed with status code 500'), { response: { status: 500, data: { error: 'timeseries-reader: relation telemetry_events missing' } } }), 'unavailable'],
    [Object.assign(new Error('Request failed with status code 403'), { response: { status: 403, data: { error: 'tenant mismatch' } } }), 'not_allowed'],
    [Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' }), 'offline'],
  ])('%s', async (failure, reason) => {
    series.mockRejectedValue(failure);
    const { result } = renderHook(() => useTimeseries({
      entityId: 'urn:ngsi-ld:Device:acme:d1',
      autoFetch: true,
      timeRange: { start_time: '2026-01-01T00:00:00Z', end_time: '2026-01-02T00:00:00Z' },
    }));
    await waitFor(() => expect(result.current.error).not.toBeNull());
    expect(result.current.error).toBe(reason);
  });
});
