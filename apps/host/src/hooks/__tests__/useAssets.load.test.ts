/** useAssets load: a read that failed is never a read that found nothing. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';

const { api, parcelApi } = vi.hoisted(() => ({
  api: { listRobots: vi.fn(), listWeatherStations: vi.fn(), getSDMEntityInstances: vi.fn(), deleteSDMEntity: vi.fn() },
  parcelApi: { listParcels: vi.fn() },
}));
vi.mock('@/services/api', () => ({ default: api }));
vi.mock('@/services/parcelApi', () => ({ parcelApi }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({}) }));
vi.mock('@/utils/logger', () => ({ logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() } }));

import { useAssets } from '../useAssets';

const parcel = { id: 'urn:ngsi-ld:AgriParcel:acme:p1', type: 'AgriParcel', name: 'North field' };
const animal = { id: 'urn:ngsi-ld:LivestockAnimal:acme:a1', type: 'LivestockAnimal', name: 'a1' };
const answered = (status: number, data: unknown = { error: 'Traceback (most recent call last)' }) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } });

/** Every read answers; `sdm` says what each broker type holds and which ones fail. */
function answering(sdm: Record<string, unknown[] | Error> = {}, parcels: unknown[] = []) {
  parcelApi.listParcels.mockResolvedValue(parcels);
  api.listRobots.mockResolvedValue([]);
  api.listWeatherStations.mockResolvedValue([]);
  api.getSDMEntityInstances.mockImplementation(async (type: string) => {
    const held = sdm[type] ?? [];
    if (held instanceof Error) throw held;
    return held;
  });
}
function failing(error: Error) {
  parcelApi.listParcels.mockRejectedValue(error);
  api.listRobots.mockRejectedValue(error);
  api.listWeatherStations.mockRejectedValue(error);
  api.getSDMEntityInstances.mockRejectedValue(error);
}
async function loaded() {
  const hook = renderHook(() => useAssets());
  await waitFor(() => expect(hook.result.current.isLoading).toBe(false));
  return hook;
}
const ids = (hook: { result: { current: { assets: Array<{ id: string }> } } }) => hook.result.current.assets.map((a) => a.id);

describe('useAssets load', () => {
  beforeEach(() => vi.clearAllMocks());

  it.each([
    [500, 'entities.assets.load_error. failure.unavailable'],
    [401, 'entities.assets.load_error. failure.not_allowed'],
    [403, 'entities.assets.load_error. failure.not_allowed'],
  ])('says the load failed when no read answers (%s), never that there is nothing', async (status, message) => {
    failing(answered(status));
    const hook = await loaded();
    expect(hook.result.current.error).toBe(message);
    expect(hook.result.current.incomplete).toBe(false);
    expect(hook.result.current.error).not.toMatch(/Traceback|status code/);
  });

  it('lists what answered and says it is not everything when some reads fail', async () => {
    answering({ LivestockAnimal: answered(504), Device: answered(500) }, [parcel]);
    const hook = await loaded();
    expect(ids(hook)).toEqual([parcel.id]);
    expect(hook.result.current.error).toBeNull();
    expect(hook.result.current.incomplete).toBe(true);
  });

  it('is plainly empty when every read answers with nothing', async () => {
    answering();
    const hook = await loaded();
    expect(ids(hook)).toEqual([]);
    expect(hook.result.current.error).toBeNull();
    expect(hook.result.current.incomplete).toBe(false);
  });

  it('takes a tenant the broker holds nothing for yet as empty, not as a failure', async () => {
    answering(Object.fromEntries(['AgriSensor', 'Device', 'LivestockAnimal', 'AgriCrop'].map((type) =>
      [type, answered(404, { type: 'https://uri.etsi.org/ngsi-ld/errors/NonExistingTenant' })])));
    const hook = await loaded();
    expect(hook.result.current.error).toBeNull();
    expect(hook.result.current.incomplete).toBe(false);
  });

  it('keeps the last good read of a source whose refresh fails, and drops what is gone once it answers again', async () => {
    answering({ LivestockAnimal: [animal] }, [parcel]);
    const hook = await loaded();
    expect(ids(hook)).toEqual(expect.arrayContaining([parcel.id, animal.id]));

    // The refresh cannot read the animals: they stay, and the list says it is not everything.
    answering({ LivestockAnimal: answered(503) }, [parcel]);
    await act(async () => { await hook.result.current.refresh(); });
    expect(ids(hook)).toEqual(expect.arrayContaining([parcel.id, animal.id]));
    expect(hook.result.current.incomplete).toBe(true);

    // The animals answer again and the animal is really gone.
    answering({ LivestockAnimal: [] }, [parcel]);
    await act(async () => { await hook.result.current.refresh(); });
    expect(ids(hook)).toEqual([parcel.id]);
    expect(hook.result.current.incomplete).toBe(false);
  });

  it('keeps the list on screen, marked as not everything, when a refresh gets no answer at all, and recovers', async () => {
    answering({}, [parcel]);
    const hook = await loaded();
    failing(answered(502));
    await act(async () => { await hook.result.current.refresh(); });
    expect(hook.result.current.isRefreshing).toBe(false);
    expect(hook.result.current.error).toBeNull();
    expect(hook.result.current.incomplete).toBe(true);
    expect(ids(hook)).toEqual([parcel.id]);
    answering({}, [parcel]);
    await act(async () => { await hook.result.current.refresh(); });
    expect(hook.result.current.incomplete).toBe(false);
    expect(ids(hook)).toEqual([parcel.id]);
  });

  it('counts a plain 404 as a failed read: only the typed answer of an unknown tenant is empty', async () => {
    failing(answered(404, { error: 'Not Found' }));
    const all = await loaded();
    expect(all.result.current.isLoading).toBe(false);
    expect(all.result.current.error).toBe('entities.assets.load_error. failure.not_found');
    all.unmount();

    answering({ Device: answered(404, '<html>404 page not found</html>') }, [parcel]);
    const some = await loaded();
    expect(some.result.current.incomplete).toBe(true);
    expect(ids(some)).toEqual([parcel.id]);
  });
});
