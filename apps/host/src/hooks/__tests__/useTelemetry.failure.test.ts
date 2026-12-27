/** useTelemetry: a failed request leaves its reason, never the text it carried. */
import { describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

const { latest } = vi.hoisted(() => ({ latest: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { getDeviceLatestTelemetry: latest } }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn(), debug: vi.fn() } }));

import { useTelemetry } from '../useTelemetry';

describe('useTelemetry failure', () => {
  it.each([
    [Object.assign(new Error('Request failed with status code 500'), { response: { status: 500, data: { error: 'timeseries-reader crashed' } } }), 'unavailable'],
    [Object.assign(new Error('timeout of 30000ms exceeded'), { code: 'ECONNABORTED' }), 'timeout'],
  ])('%s', async (failure, reason) => {
    latest.mockRejectedValue(failure);
    const { result } = renderHook(() => useTelemetry({ deviceId: 'urn:ngsi-ld:Device:acme:d1', autoFetch: true }));
    await waitFor(() => expect(result.current.error).not.toBeNull());
    expect(result.current.error).toBe(reason);
  });
});
