/** useTelemetry: a measured 0 is a value, not a missing reading. */
import { describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

const { latest } = vi.hoisted(() => ({ latest: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { getDeviceLatestTelemetry: latest } }));

import { useTelemetry } from '../useTelemetry';

describe('useTelemetry readings of zero', () => {
  it('returns 0 for a measured 0, bare or with its unit', async () => {
    latest.mockResolvedValue({
      observed_at: '2026-06-15T09:00:00Z',
      payload: { temperature: 0, humidity: { value: 0, unitCode: 'P1' } },
    });
    const { result } = renderHook(() => useTelemetry({ deviceId: 'urn:ngsi-ld:Device:acme:d1', autoFetch: true }));
    await waitFor(() => expect(result.current.latestTelemetry).not.toBeNull());

    expect(result.current.getMeasurementValue('temperature')).toBe(0);
    expect(result.current.getMeasurementValue('humidity')).toBe(0);
    expect(result.current.getMeasurementUnit('humidity')).toBe('P1');
    expect(result.current.getMeasurementValue('pressure')).toBeNull();
  });

  it('does not let another spelling of the key replace a measured 0', async () => {
    latest.mockResolvedValue({
      observed_at: '2026-06-15T09:00:00Z',
      payload: { Temperature: 0, temperature: 21.5 },
    });
    const { result } = renderHook(() => useTelemetry({ deviceId: 'urn:ngsi-ld:Device:acme:d1', autoFetch: true }));
    await waitFor(() => expect(result.current.latestTelemetry).not.toBeNull());

    expect(result.current.getMeasurementValue('Temperature')).toBe(0);
  });
});
