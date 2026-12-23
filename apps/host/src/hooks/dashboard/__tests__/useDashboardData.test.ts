/**
 * Dashboard data hook: a failed request is flagged per call and never turned
 * into an empty answer; retry repeats only the failed calls.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor, act } from '@testing-library/react';
import { useDashboardData } from '../useDashboardData';

const api = vi.hoisted(() => ({
  get: vi.fn(),
  listRobots: vi.fn(),
  listSensors: vi.fn(),
  listParcels: vi.fn(),
  listMachines: vi.fn(),
  listLivestock: vi.fn(),
  listWeatherStations: vi.fn(),
  getTenantUsage: vi.fn(),
}));

vi.mock('@/services/api', () => ({ default: api }));

// Stable identities, as the real context gives: the hook reloads when they change.
const auth = vi.hoisted(() => ({ user: { tenant: 'tenant-a', roles: ['Farmer'] }, getToken: () => 'token' }));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => auth }));

const parcel = { id: 'urn:ngsi-ld:AgriParcel:tenant-a:p1' };

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset());
  api.listRobots.mockResolvedValue([]);
  api.listSensors.mockResolvedValue([]);
  api.listParcels.mockResolvedValue([parcel]);
  api.listMachines.mockResolvedValue([]);
  api.listLivestock.mockResolvedValue([]);
  api.listWeatherStations.mockResolvedValue([]);
  api.getTenantUsage.mockResolvedValue({ usage: { sensors: 0 }, limits: {} });
  api.get.mockResolvedValue({ data: { days_remaining: 12.7, expires_at: '2027-01-05', plan: 'basic' } });
});

describe('useDashboardData', () => {
  it('flags no call when every request answers, even with empty lists', async () => {
    api.listParcels.mockResolvedValue([]);
    const { result } = renderHook(() => useDashboardData());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(Object.values(result.current.failed).some(Boolean)).toBe(false);
    expect(result.current.parcels).toEqual([]);
    expect(result.current.expirationInfo?.days_remaining).toBe(12);
  });

  it('flags only the failed call and leaves the others answered', async () => {
    api.listParcels.mockRejectedValue(new Error('timeout of 30000ms exceeded'));
    const { result } = renderHook(() => useDashboardData());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.failed.parcels).toBe(true);
    expect(result.current.failed.sensors).toBe(false);
    expect(result.current.failed.usage).toBe(false);
    expect(result.current.tenantUsage).not.toBeNull();
  });

  it('flags the plan calls instead of reporting no plan', async () => {
    api.get.mockRejectedValue(new Error('Network Error'));
    api.getTenantUsage.mockRejectedValue(new Error('Network Error'));
    const { result } = renderHook(() => useDashboardData());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.failed.expiration).toBe(true);
    expect(result.current.failed.usage).toBe(true);
    expect(result.current.failed.parcels).toBe(false);
  });

  it('retries only the failed calls and clears the flag when they answer', async () => {
    api.listParcels.mockRejectedValueOnce(new Error('timeout')).mockResolvedValue([parcel]);
    const { result } = renderHook(() => useDashboardData());
    await waitFor(() => expect(result.current.failed.parcels).toBe(true));

    await act(async () => { await result.current.retryFailed(); });

    expect(result.current.failed.parcels).toBe(false);
    expect(result.current.parcels).toEqual([parcel]);
    expect(api.listParcels).toHaveBeenCalledTimes(2);
    expect(api.listSensors).toHaveBeenCalledTimes(1);
    expect(api.getTenantUsage).toHaveBeenCalledTimes(1);
  });

  it('keeps the last answer when a later attempt fails', async () => {
    const { result } = renderHook(() => useDashboardData());
    await waitFor(() => expect(result.current.parcels).toEqual([parcel]));

    api.listParcels.mockRejectedValue(new Error('timeout'));
    await act(async () => { await result.current.loadData(); });

    expect(result.current.failed.parcels).toBe(true);
    expect(result.current.parcels).toEqual([parcel]);
  });
});
