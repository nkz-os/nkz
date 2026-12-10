/**
 * Regression: the map draws the 3D model the wizard and the editor store as `ref3DModel`, but the
 * machine, livestock and weather-station lists dropped it, so the default model was drawn instead.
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

const GLB = '/api/assets/acme/models/sprayer.glb';

function serve(byType: Record<string, unknown[]>) {
  get.mockImplementation(async (_url: string, cfg: { params: { type: string; offset?: number } }) => {
    if ((cfg.params.offset ?? 0) > 0) return { data: [] };
    return { data: cfg.params.type.split(',').flatMap((t) => byType[t] ?? []) };
  });
}

describe('entity lists keep the assigned 3D model', () => {
  beforeEach(() => {
    get.mockReset();
    clearApiCache();
  });

  it('machines and robots', async () => {
    serve({
      ManufacturingMachine: [{ id: 'urn:ngsi-ld:ManufacturingMachine:acme:m1', type: 'ManufacturingMachine', ref3DModel: GLB }],
      AutonomousMobileRobot: [{ id: 'urn:ngsi-ld:AutonomousMobileRobot:acme:r1', type: 'AutonomousMobileRobot', ref3DModel: GLB }],
    });
    const out = [...await api.getMachines(), ...await api.getRobots()];
    expect(out.map((m) => (m as { ref3DModel?: string }).ref3DModel)).toEqual([GLB, GLB]);
  });

  it('livestock', async () => {
    serve({ Animal: [{ id: 'urn:ngsi-ld:Animal:acme:a1', type: 'Animal', ref3DModel: GLB }] });
    const out = await api.getLivestock();
    expect(out[0].ref3DModel).toBe(GLB);
  });

  it('weather stations, read normalized', async () => {
    const prop = { type: 'Property', value: GLB };
    serve({ WeatherObserved: [{ id: 'urn:ngsi-ld:WeatherObserved:acme:w1', type: 'WeatherObserved', ref3DModel: prop }] });
    const out = await api.getWeatherStations();
    expect(out[0].ref3DModel).toEqual(prop);
  });

  it('an entity without a model keeps none (the map then draws its default)', async () => {
    serve({ ManufacturingMachine: [{ id: 'urn:ngsi-ld:ManufacturingMachine:acme:m2', type: 'ManufacturingMachine' }] });
    const out = await api.getMachines();
    expect(out[0].ref3DModel).toBeUndefined();
  });

  it('the icon, the scale and the rotation travel with it', async () => {
    const visual = { ref3DModel: GLB, modelScale: 2, modelRotation: [90, 0, 0], icon2d: 'icon:sun' };
    serve({
      ManufacturingMachine: [{ id: 'urn:ngsi-ld:ManufacturingMachine:acme:m1', type: 'ManufacturingMachine', ...visual }],
      Animal: [{ id: 'urn:ngsi-ld:Animal:acme:a1', type: 'Animal', ...visual }],
      WeatherObserved: [{ id: 'urn:ngsi-ld:WeatherObserved:acme:w1', type: 'WeatherObserved', ...visual }],
    });
    expect((await api.getMachines())[0]).toMatchObject(visual);
    expect((await api.getLivestock())[0]).toMatchObject(visual);
    expect((await api.getWeatherStations())[0]).toMatchObject(visual);
  });
});
