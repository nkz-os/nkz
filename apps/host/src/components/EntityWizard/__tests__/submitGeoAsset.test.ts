import { beforeEach, describe, expect, it, vi } from 'vitest';

const { createSDMEntity, createParcel } = vi.hoisted(() => ({ createSDMEntity: vi.fn(), createParcel: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { createSDMEntity } }));
vi.mock('@/services/parcelApi', () => ({ parcelApi: { createParcel } }));

import { submitGeoAsset } from '../submission/submitGeoAsset';
import type { GeoAssetFormData } from '../types';
import type { PlacementState } from '@/machines/placementMachine';

function form(additionalAttributes: Record<string, unknown> = {}): GeoAssetFormData {
  return {
    macroCategory: 'energy',
    name: 'T1',
    description: '',
    geometry: { type: 'Point', coordinates: [1, 2] },
    geometryType: 'Point',
    additionalAttributes,
    modelScale: 1,
    modelRotation: [0, 0, 0],
  } as unknown as GeoAssetFormData;
}

const arrayState = { mode: 'single', stampedInstances: [] } as unknown as PlacementState;

describe('submitGeoAsset PhotovoltaicDevice', () => {
  beforeEach(() => {
    createSDMEntity.mockReset();
    createSDMEntity.mockResolvedValue({});
  });
  const parcel = { id: 'urn:ngsi-ld:AgriParcel:p1', type: 'AgriParcel', name: 'p1', geometry: null };

  it('stamps dateLastReported and invents neither panel size nor power', async () => {
    await submitGeoAsset('PhotovoltaicDevice', form(), arrayState);
    const [type, body] = createSDMEntity.mock.calls[0];
    expect(type).toBe('PhotovoltaicDevice');
    expect(body.type).toBe('PhotovoltaicDevice');
    expect(body.dateLastReported.value['@type']).toBe('DateTime');
    expect(Number.isNaN(Date.parse(body.dateLastReported.value['@value']))).toBe(false);
    expect(body.panelDimension).toBeUndefined();
    expect(body.NominalPower).toBeUndefined();
    expect(body.tilt).toBeUndefined();
    expect(body.azimuth).toBeUndefined();
    expect(body.location.type).toBe('GeoProperty');
  });

  it('keeps a NominalPower given by the user and links the parcel with hasAgriParcel', async () => {
    const f = { ...form({ NominalPower: '600' }), parentEntity: parcel, isSubdivision: false };
    await submitGeoAsset('PhotovoltaicDevice', f as GeoAssetFormData, arrayState);
    const body = createSDMEntity.mock.calls[0][1];
    expect(body.NominalPower).toEqual({ type: 'Property', value: 600 });
    expect(body.hasAgriParcel).toEqual({ type: 'Relationship', object: parcel.id });
    expect(body.refAgriParcel).toBeUndefined();
  });
});

describe('submitGeoAsset AgriParcel subdivision', () => {
  const parent = { id: 'urn:ngsi-ld:AgriParcel:p-1', type: 'AgriParcel', name: 'P', geometry: null };
  const parcelForm = (extra: Record<string, unknown>) =>
    ({ ...form(), geometry: { type: 'Polygon', coordinates: [] }, ...extra }) as unknown as GeoAssetFormData;

  beforeEach(() => {
    createParcel.mockReset();
    createParcel.mockResolvedValue({});
  });

  it('passes the parent of a subdivision', async () => {
    await submitGeoAsset('AgriParcel', parcelForm({ isSubdivision: true, parentEntity: parent }), arrayState);
    expect(createParcel.mock.calls[0][0].refParent).toBe(parent.id);
  });

  it('passes no parent when the parcel is not a subdivision', async () => {
    await submitGeoAsset('AgriParcel', parcelForm({ isSubdivision: false, parentEntity: parent }), arrayState);
    expect(createParcel.mock.calls[0][0].refParent).toBeUndefined();
  });
});

describe('submitGeoAsset canonical SDM types', () => {
  beforeEach(() => {
    createSDMEntity.mockReset();
    createSDMEntity.mockResolvedValue({});
  });

  const single = { mode: 'single', stampedInstances: [] } as unknown as PlacementState;

  it('links an Animal to its parcel with locatedAt', async () => {
    const f = { ...form({ species: 'sheep', legalId: 'ES0123', sex: 'female' }),
      parentEntity: { id: 'urn:ngsi-ld:AgriParcel:p1', type: 'AgriParcel', name: 'p1', geometry: null },
      isSubdivision: false };
    await submitGeoAsset('Animal', f as GeoAssetFormData, single);
    const [type, body] = createSDMEntity.mock.calls[0];
    expect(type).toBe('Animal');
    expect(body.locatedAt).toEqual({ type: 'Relationship', object: 'urn:ngsi-ld:AgriParcel:p1' });
    expect(body.refAgriParcel).toBeUndefined();
    expect(body.legalId).toEqual({ type: 'Property', value: 'ES0123' });
  });
});
