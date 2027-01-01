/** Parcel names for lists: one attribute per parcel, no outlines. */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/utils/logger', () => ({ logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() } }));
vi.mock('axios', () => {
  const client = {
    get, delete: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), request: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { default: { create: () => client }, create: () => client };
});

import { parcelApi } from '../parcelApi';

const urn = (id: string) => `urn:ngsi-ld:AgriParcel:acme:${id}`;

beforeEach(() => get.mockReset());

describe('parcel names', () => {
  it('asks the broker for the name only, with the platform context', async () => {
    get.mockResolvedValue({ data: [] });
    await parcelApi.listParcelNames();
    const [url, config] = get.mock.calls.find(([called]) => called === '/ngsi-ld/v1/entities')!;
    expect(url).toBe('/ngsi-ld/v1/entities');
    expect(config.params).toMatchObject({ type: 'AgriParcel', attrs: 'name' });
    expect(config.headers.Link).toContain('rel="http://www.w3.org/ns/json-ld#context"');
  });

  it('gives the name of each parcel by id and leaves out a parcel without one', async () => {
    get.mockImplementation(async (url: string, config?: { params?: { offset?: number } }) => ({
      data: url === '/ngsi-ld/v1/entities' && config?.params?.offset === 0
        ? [{ id: urn('p1'), type: 'AgriParcel', name: { type: 'Property', value: 'Upper field' } }, { id: urn('p2'), type: 'AgriParcel' }]
        : [],
    }));
    const names = await parcelApi.listParcelNames();
    expect([...names]).toEqual([[urn('p1'), 'Upper field']]);
  });

  it('fails when the read fails: no names is not the same as not knowing', async () => {
    get.mockImplementation(async (url: string) => {
      if (url === '/ngsi-ld/v1/entities') throw Object.assign(new Error('Request failed with status code 500'), { response: { status: 500 } });
      return { data: [] };
    });
    await expect(parcelApi.listParcelNames()).rejects.toBeTruthy();
  });
});
