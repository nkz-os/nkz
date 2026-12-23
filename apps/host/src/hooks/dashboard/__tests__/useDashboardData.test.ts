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
    expect(result.current.loaded.parcels).toBe(true);
    expect(result.current.parcels).toEqual([parcel]);
  });

  it('marks a call as loaded only once it has answered', async () => {
    api.listParcels.mockRejectedValue(new Error('timeout'));
    const { result } = renderHook(() => useDashboardData());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.loaded.parcels).toBe(false);
    expect(result.current.loaded.sensors).toBe(true);
  });

  const http = (status: number) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status } });

  it('takes a 403 on usage as "not for this role", not as a failure', async () => {
    api.getTenantUsage.mockRejectedValue(http(403));
    const { result } = renderHook(() => useDashboardData());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.failed.usage).toBe(false);
    expect(result.current.tenantUsage).toBeNull();
    expect(result.current.expirationInfo?.days_remaining).toBe(12);
  });

  it('leaves a 401 to the session handling on every call', async () => {
    Object.values(api).forEach((mock) => mock.mockRejectedValue(http(401)));
    const { result } = renderHook(() => useDashboardData());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(Object.values(result.current.failed).some(Boolean)).toBe(false);
  });

  it('still flags a server error on usage', async () => {
    api.getTenantUsage.mockRejectedValue(http(503));
    const { result } = renderHook(() => useDashboardData());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.failed.usage).toBe(true);
  });

  it('reuses a request that is still pending instead of sending it again', async () => {
    let answer: (value: unknown[]) => void = () => {};
    api.listParcels.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    const { result } = renderHook(() => useDashboardData());
    await waitFor(() => expect(api.listSensors).toHaveBeenCalledTimes(1));

    // A second load while the first parcels request has not answered.
    let second: Promise<void> = Promise.resolve();
    act(() => { second = result.current.loadData(); });
    await waitFor(() => expect(api.listSensors).toHaveBeenCalledTimes(2));
    expect(api.listParcels).toHaveBeenCalledTimes(1);

    await act(async () => { answer([parcel]); await second; });
    expect(result.current.parcels).toEqual([parcel]);
    expect(result.current.failed.parcels).toBe(false);
  });
});
