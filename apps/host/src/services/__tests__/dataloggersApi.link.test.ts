import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  delete: vi.fn(),
}));
vi.mock('../api', () => ({ default: mocks }));

import {
  activateLink,
  apiErrorBody,
  changeSensorOutputs,
  createPairingCode,
  getLinkStatus,
  placeSensor,
  stopOutput,
  unpairDatalogger,
  type PlaceSensorRequest,
} from '../dataloggersApi';

const OUT = 'a6c2e1b4-1d3f-4b0a-8f55-2c7d9e0b3a01';
const SENSOR = '3b1f0c52-7a9e-4d2b-9c61-0e5a4f7d1a10';

const placement: PlaceSensorRequest = {
  name: 'Soil probe',
  location: { lat: 42.5, lon: -1.6 },
  controlledAsset: ['urn:ngsi-ld:AgriParcel:tenant-a:p1'],
  windowSeconds: 60,
  outputs: [{ outputUid: OUT, sdmAttribute: 'airTemperature', statistics: ['mean'] }],
  observationContext: { medium: 'ambientAir' },
  channelOverrides: {},
};

beforeEach(() => {
  mocks.get.mockReset();
  mocks.post.mockReset();
  mocks.put.mockReset();
  mocks.delete.mockReset();
});

describe('createPairingCode', () => {
  const answer = {
    code: 'NKZ-ABCD-EFGH-JKMN-PQRS',
    expiresAt: '2026-12-09T10:30:00+00:00',
    issueMqttPassword: true,
    defaultIssueMqttPassword: true,
  };

  it('posts an empty object when nothing is asked', async () => {
    mocks.post.mockResolvedValue({ data: answer });
    await expect(createPairingCode('dl-1')).resolves.toEqual(answer);
    expect(mocks.post).toHaveBeenCalledWith('/api/sensors/dataloggers/dl-1/pairing-code', {});
  });

  it('sends issueMqttPassword when given, including false', async () => {
    mocks.post.mockResolvedValue({ data: answer });
    await createPairingCode('dl-1', true);
    expect(mocks.post).toHaveBeenLastCalledWith('/api/sensors/dataloggers/dl-1/pairing-code', {
      issueMqttPassword: true,
    });
    await createPairingCode('dl-1', false);
    expect(mocks.post).toHaveBeenLastCalledWith('/api/sensors/dataloggers/dl-1/pairing-code', {
      issueMqttPassword: false,
    });
  });

  it('encodes the id', async () => {
    mocks.post.mockResolvedValue({ data: answer });
    await createPairingCode('a/b c');
    expect(mocks.post).toHaveBeenCalledWith('/api/sensors/dataloggers/a%2Fb%20c/pairing-code', {});
  });
});

describe('getLinkStatus', () => {
  it('gets the status payload as is', async () => {
    const status = { paired: false, routingState: null, sensors: [] };
    mocks.get.mockResolvedValue({ data: status });
    await expect(getLinkStatus('dl-1')).resolves.toBe(status);
    expect(mocks.get).toHaveBeenCalledWith('/api/sensors/dataloggers/dl-1/link');
  });
});

describe('activateLink', () => {
  it('posts and returns the routing state and version', async () => {
    mocks.post.mockResolvedValue({ data: { routingState: 'platform', routingVersion: 3 } });
    await expect(activateLink('dl-1')).resolves.toEqual({ routingState: 'platform', routingVersion: 3 });
    expect(mocks.post).toHaveBeenCalledWith('/api/sensors/dataloggers/dl-1/link/activate');
  });
});

describe('placeSensor', () => {
  it('posts the body to the confirm route with encoded ids', async () => {
    const created = { entity_id: 'urn:ngsi-ld:Device:tenant-a:probe-a-3fa9c1', externalId: 'probe-a-3fa9c1' };
    mocks.post.mockResolvedValue({ data: created });
    await expect(placeSensor('dl-1', SENSOR, placement)).resolves.toEqual(created);
    expect(mocks.post).toHaveBeenCalledWith(
      `/api/sensors/dataloggers/dl-1/link/sensors/${SENSOR}/confirm`,
      placement,
    );
  });

  it('encodes the sensor uid and keeps resumed / needs_rotation', async () => {
    const answer = { entity_id: 'urn:x', externalId: 'x', resumed: true, needs_rotation: true };
    mocks.post.mockResolvedValue({ data: answer });
    await expect(placeSensor('dl 1', 's/1', placement)).resolves.toEqual(answer);
    expect(mocks.post).toHaveBeenCalledWith('/api/sensors/dataloggers/dl%201/link/sensors/s%2F1/confirm', placement);
  });
});

describe('changeSensorOutputs', () => {
  it('puts window and outputs to the outputs route', async () => {
    const body = { windowSeconds: 300, outputs: placement.outputs };
    const answer = { entity_id: 'urn:x', externalId: 'x', outputs: { [OUT]: 'airTemperature' } };
    mocks.put.mockResolvedValue({ data: answer });
    await expect(changeSensorOutputs('dl-1', SENSOR, body)).resolves.toEqual(answer);
    expect(mocks.put).toHaveBeenCalledWith(`/api/sensors/dataloggers/dl-1/link/sensors/${SENSOR}/outputs`, body);
  });
});

describe('changeSensorOutputs with no window', () => {
  it('sends a null window as null', async () => {
    mocks.put.mockResolvedValue({ data: {} });
    await changeSensorOutputs('dl-1', SENSOR, { windowSeconds: null, outputs: placement.outputs });
    expect(mocks.put.mock.calls[0][1]).toEqual({ windowSeconds: null, outputs: placement.outputs });
    expect(mocks.put.mock.calls[0][1].windowSeconds).toBeNull();
  });
});

describe('stopOutput', () => {
  it('posts to the stop route and returns nothing', async () => {
    mocks.post.mockResolvedValue({ data: '', status: 204 });
    await expect(stopOutput('dl-1', OUT)).resolves.toBeUndefined();
    expect(mocks.post).toHaveBeenCalledWith(`/api/sensors/dataloggers/dl-1/link/outputs/${OUT}/stop`);
  });

  it('encodes the output uid', async () => {
    mocks.post.mockResolvedValue({ data: '' });
    await stopOutput('dl-1', 'o/1');
    expect(mocks.post).toHaveBeenCalledWith('/api/sensors/dataloggers/dl-1/link/outputs/o%2F1/stop');
  });
});

describe('unpairDatalogger', () => {
  it('deletes the link and returns nothing', async () => {
    mocks.delete.mockResolvedValue({ data: '', status: 204 });
    await expect(unpairDatalogger('dl-1')).resolves.toBeUndefined();
    expect(mocks.delete).toHaveBeenCalledWith('/api/sensors/dataloggers/dl-1/link');
  });
});

describe('apiErrorBody', () => {
  it('reads an output_invalid 422', () => {
    const err = {
      response: { status: 422, data: { error: 'output_invalid', outputUid: OUT, problem: 'unit_mismatch' } },
    };
    expect(apiErrorBody(err)).toEqual({
      status: 422,
      error: 'output_invalid',
      step: null,
      outputUid: OUT,
      problem: 'unit_mismatch',
      entityId: null,
      externalId: null,
    });
  });

  it('reads a placed_with_earlier_values 409', () => {
    const err = {
      response: {
        status: 409,
        data: { error: 'placed_with_earlier_values', entity_id: 'urn:ngsi-ld:Device:tenant-a:p-1', externalId: 'p-1' },
      },
    };
    expect(apiErrorBody(err)).toEqual({
      status: 409,
      error: 'placed_with_earlier_values',
      step: null,
      outputUid: null,
      problem: null,
      entityId: 'urn:ngsi-ld:Device:tenant-a:p-1',
      externalId: 'p-1',
    });
  });

  it('reads the step of a 502', () => {
    const err = { response: { status: 502, data: { error: 'Device update failed', step: 'device_update' } } };
    expect(apiErrorBody(err)).toMatchObject({ status: 502, error: 'Device update failed', step: 'device_update' });
  });

  it('gives all null without a response', () => {
    const nulls = {
      status: null,
      error: null,
      step: null,
      outputUid: null,
      problem: null,
      entityId: null,
      externalId: null,
    };
    expect(apiErrorBody(new Error('Network Error'))).toEqual(nulls);
    expect(apiErrorBody(undefined)).toEqual(nulls);
    expect(apiErrorBody(null)).toEqual(nulls);
    expect(apiErrorBody({ response: {} })).toEqual(nulls);
  });

  it('turns non-string and empty fields into null, and a non-numeric status too', () => {
    const err = {
      response: { status: '500', data: { error: 5, step: '', outputUid: {}, problem: [], entity_id: 1, externalId: null } },
    };
    expect(apiErrorBody(err)).toEqual({
      status: null,
      error: null,
      step: null,
      outputUid: null,
      problem: null,
      entityId: null,
      externalId: null,
    });
  });

  it('survives a non-object body', () => {
    expect(apiErrorBody({ response: { status: 500, data: 'Bad Gateway' } })).toMatchObject({
      status: 500,
      error: null,
    });
  });
});
