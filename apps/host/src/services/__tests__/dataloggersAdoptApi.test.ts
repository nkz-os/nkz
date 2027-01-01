import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('../api', () => ({ default: mocks }));

import { adoptAllSensors, adoptSensor } from '../dataloggersAdoptApi';

// Braces matter: a function returned from beforeEach is run as a teardown, and the mock is a function.
beforeEach(() => {
  mocks.post.mockReset();
});

describe('convert to own profile: calls', () => {
  it('converts one sensor with a POST without body, ids encoded', async () => {
    mocks.post.mockResolvedValue({ data: { sensorUid: 's 1', result: 'adopted', entityId: 'urn:ngsi-ld:Device:tenant-a:x' } });
    const done = await adoptSensor('logger/1', 's 1');
    expect(mocks.post).toHaveBeenCalledTimes(1);
    expect(mocks.post).toHaveBeenCalledWith('/api/sensors/dataloggers/logger%2F1/link/sensors/s%201/adopt');
    expect(done.result).toBe('adopted');
  });

  it('converts the whole logger with a POST without body', async () => {
    mocks.post.mockResolvedValue({ data: { dataloggerId: 'logger-1', sensors: [] } });
    const all = await adoptAllSensors('logger-1');
    expect(mocks.post).toHaveBeenCalledWith('/api/sensors/dataloggers/logger-1/link/adopt');
    expect(all.sensors).toEqual([]);
  });

  it('lets a refusal reach the caller', async () => {
    const refusal = { response: { status: 409, data: { error: 'adopt_would_change_routing' } } };
    mocks.post.mockRejectedValue(refusal);
    await expect(adoptSensor('logger-1', 's1')).rejects.toBe(refusal);
  });
});
