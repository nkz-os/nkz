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

describe('a tenant the broker holds nothing for', () => {
  const notFound = (data: unknown) => Object.assign(new Error('Request failed with status code 404'), { response: { status: 404, data } });
  const unknownTenant = () => notFound({
    type: 'https://uri.etsi.org/ngsi-ld/errors/NonExistingTenant',
    title: 'No such tenant',
    detail: 'acme',
  });
  const ALL: [string, () => Promise<unknown[]>][] = [
    ...LISTS.map(([name, list]) => [name, list] as [string, () => Promise<unknown[]>]),
    ['sensors', () => api.listSensors()],
  ];

  it.each(ALL)('%s: the typed 404 is an empty list', async (_name, list) => {
    get.mockRejectedValue(unknownTenant());
    await expect(list()).resolves.toEqual([]);
  });

  it.each(ALL)('%s: any other 404 is still a failure', async (_name, list) => {
    get.mockRejectedValue(notFound({ type: 'https://uri.etsi.org/ngsi-ld/errors/ResourceNotFound', title: 'Not found' }));
    await expect(list()).rejects.toThrow();
    get.mockRejectedValue(notFound(''));
    await expect(list()).rejects.toThrow();
  });
});

