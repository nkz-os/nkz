/**
 * Only entity-manager may write parcels (the gateway answers 403 to a parcel write
 * on the broker path), so deleting a parcel goes through its parcel route, which
 * also removes the parcel's zones. Other entities are deleted on the broker.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { del } = vi.hoisted(() => ({ del: vi.fn() }));

vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));

vi.mock('axios', () => {
  const client = {
    get: vi.fn(),
    post: vi.fn(),
    patch: vi.fn(),
    put: vi.fn(),
    delete: del,
    request: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { default: { create: () => client }, create: () => client };
});

import { api, setKeycloakRef } from '../api';

beforeEach(() => {
  del.mockReset();
  del.mockResolvedValue({ status: 204 });
});

describe('deleteSDMEntity', () => {
  it('deletes a parcel through entity-manager', async () => {
    await api.deleteSDMEntity('AgriParcel', 'urn:ngsi-ld:AgriParcel:p1');

    expect(del).toHaveBeenCalledWith('/api/entities/parcels/urn%3Angsi-ld%3AAgriParcel%3Ap1');
  });

  it('deletes any other entity on the broker', async () => {
    await api.deleteSDMEntity('Device', 'urn:ngsi-ld:Device:d1');

    expect(del).toHaveBeenCalledWith('/ngsi-ld/v1/entities/urn:ngsi-ld:Device:d1');
    await api.deleteSDMEntity('WeatherObserved', 'urn:ngsi-ld:WeatherObserved:acme:w1');
    expect(del).toHaveBeenLastCalledWith('/ngsi-ld/v1/entities/urn:ngsi-ld:WeatherObserved:acme:w1');
  });

  it('deletes a tenant-scoped Device through the sensors API', async () => {
    await api.deleteSDMEntity('Device', 'urn:ngsi-ld:Device:tenant-a:probe_1');

    expect(del).toHaveBeenCalledWith('/api/sensors/devices/urn%3Angsi-ld%3ADevice%3Atenant-a%3Aprobe_1');
  });

  it('keeps a Device whose tenant segment is not canonical on the broker path', async () => {
    await api.deleteSDMEntity('Device', 'urn:ngsi-ld:Device:Tenant_A:probe_1');
    expect(del).toHaveBeenLastCalledWith('/ngsi-ld/v1/entities/urn:ngsi-ld:Device:Tenant_A:probe_1');
    await api.deleteSDMEntity('Device', 'urn:ngsi-ld:Device:-a-:probe_1');
    expect(del).toHaveBeenLastCalledWith('/ngsi-ld/v1/entities/urn:ngsi-ld:Device:-a-:probe_1');
  });

  it('routes a multi-hyphen tenant and dotted external id through the sensors API', async () => {
    await api.deleteSDMEntity('Device', 'urn:ngsi-ld:Device:acme-farm-2:probe.1-b');
    expect(del).toHaveBeenLastCalledWith('/api/sensors/devices/urn%3Angsi-ld%3ADevice%3Aacme-farm-2%3Aprobe.1-b');
  });
});

// The sensors API registers `urn:ngsi-ld:<Device|ManufacturingMachine>:<tenant>:<externalId>` with
// the caller's tenant; entity-manager removes through it only ids whose tenant segment is the
// caller's (any other answers 404). The fleet wizard writes `<Type>:current:<ms>`, which must
// stay removable on the broker path.
describe('deleteSDMEntity with a known session tenant', () => {
  const session = (claims: Record<string, unknown>) => {
    const payload = btoa(JSON.stringify(claims));
    setKeycloakRef({ token: `h.${payload}.s`, updateToken: async () => true });
  };

  afterEach(() => setKeycloakRef(null));

  it('deletes a registered machine of the session tenant through the sensors API', async () => {
    session({ tenant_id: 'tenant-a' });
    await api.deleteSDMEntity('ManufacturingMachine', 'urn:ngsi-ld:ManufacturingMachine:tenant-a:tractor_1');

    expect(del).toHaveBeenLastCalledWith(
      '/api/sensors/devices/urn%3Angsi-ld%3AManufacturingMachine%3Atenant-a%3Atractor_1',
    );
  });

  it('keeps a machine whose segment is not the session tenant on the broker path', async () => {
    session({ tenant_id: 'tenant-a' });
    await api.deleteSDMEntity('ManufacturingMachine', 'urn:ngsi-ld:ManufacturingMachine:current:1766800000000');

    expect(del).toHaveBeenLastCalledWith('/ngsi-ld/v1/entities/urn:ngsi-ld:ManufacturingMachine:current:1766800000000');
  });

  it('keeps a Device of another tenant segment on the broker path', async () => {
    session({ tenant_id: 'tenant-a' });
    await api.deleteSDMEntity('Device', 'urn:ngsi-ld:Device:tenant-b:probe_1');

    expect(del).toHaveBeenLastCalledWith('/ngsi-ld/v1/entities/urn:ngsi-ld:Device:tenant-b:probe_1');
  });

  it('still sends a registered Device of the session tenant to the sensors API', async () => {
    session({ 'tenant-id': 'tenant-a' });
    await api.deleteSDMEntity('Device', 'urn:ngsi-ld:Device:tenant-a:probe_1');

    expect(del).toHaveBeenLastCalledWith('/api/sensors/devices/urn%3Angsi-ld%3ADevice%3Atenant-a%3Aprobe_1');
  });

  it('reads the type from the id, not from the caller', async () => {
    session({ tenant_id: 'tenant-a' });
    await api.deleteSDMEntity('https://smartdatamodels.org/dataModel.ManufacturingMachine/ManufacturingMachine',
      'urn:ngsi-ld:ManufacturingMachine:tenant-a:tractor_1');

    expect(del).toHaveBeenLastCalledWith(
      '/api/sensors/devices/urn%3Angsi-ld%3AManufacturingMachine%3Atenant-a%3Atractor_1',
    );
  });

  it('keeps other types of the session tenant on the broker path', async () => {
    session({ tenant_id: 'tenant-a' });
    await api.deleteSDMEntity('AgriCrop', 'urn:ngsi-ld:AgriCrop:tenant-a:crop_1');

    expect(del).toHaveBeenLastCalledWith('/ngsi-ld/v1/entities/urn:ngsi-ld:AgriCrop:tenant-a:crop_1');
  });
});

// Without a canonical session tenant (no token yet, a list claim, a non-canonical value) the
// rule is the one deployed before machines: a Device by its shape, a machine on the broker path.
describe('deleteSDMEntity without a canonical session tenant', () => {
  afterEach(() => setKeycloakRef(null));

  it.each([
    ['no token', null],
    ['a list claim', { tenant_id: ['tenant-a'] }],
    ['a non-canonical claim', { tenant_id: 'Tenant_A' }],
  ])('%s: a Device goes by its shape, a machine to the broker', async (_label, claims) => {
    setKeycloakRef(claims ? { token: `h.${btoa(JSON.stringify(claims))}.s`, updateToken: async () => true } : null);

    await api.deleteSDMEntity('Device', 'urn:ngsi-ld:Device:tenant-a:probe_1');
    expect(del).toHaveBeenLastCalledWith('/api/sensors/devices/urn%3Angsi-ld%3ADevice%3Atenant-a%3Aprobe_1');
    await api.deleteSDMEntity('ManufacturingMachine', 'urn:ngsi-ld:ManufacturingMachine:tenant-a:tractor_1');
    expect(del).toHaveBeenLastCalledWith('/ngsi-ld/v1/entities/urn:ngsi-ld:ManufacturingMachine:tenant-a:tractor_1');
  });
});
