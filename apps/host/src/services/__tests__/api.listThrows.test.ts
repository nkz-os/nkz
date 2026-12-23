/**
 * The `list*` calls throw when the request fails, so a caller can tell a
 * failure from an empty answer. The `get*` calls keep answering an empty list.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));

vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));

vi.mock('axios', () => {
  const client = {
    get,
    post: vi.fn(),
    patch: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    request: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { default: { create: () => client }, create: () => client };
});

import { api, clearApiCache } from '../api';
import { parcelApi } from '../parcelApi';

const timeout = () => Object.assign(new Error('timeout of 30000ms exceeded'), { code: 'ECONNABORTED' });

const LISTS: [string, () => Promise<unknown[]>, () => Promise<unknown[]>][] = [
  ['parcels', () => api.listParcels(), () => api.getParcels()],
  ['machines', () => api.listMachines(), () => api.getMachines()],
  ['livestock', () => api.listLivestock(), () => api.getLivestock()],
  ['weather stations', () => api.listWeatherStations(), () => api.getWeatherStations()],
  ['robots', () => api.listRobots(), () => api.getRobots()],
  ['parcels (parcel client)', () => parcelApi.listParcels(), () => parcelApi.getParcels()],
];

beforeEach(() => {
  get.mockReset();
  clearApiCache();
});

describe.each(LISTS)('%s', (_name, list, lenient) => {
  it('list throws when the request fails', async () => {
    get.mockRejectedValue(timeout());
    await expect(list()).rejects.toThrow('timeout');
  });

  it('list answers an empty list for a correct empty answer', async () => {
    get.mockResolvedValue({ data: [] });
    await expect(list()).resolves.toEqual([]);
  });

  it('get still answers an empty list when the request fails', async () => {
    get.mockRejectedValue(timeout());
    await expect(lenient()).resolves.toEqual([]);
  });
});
