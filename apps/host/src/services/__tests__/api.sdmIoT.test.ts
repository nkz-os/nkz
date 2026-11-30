/** IoT entities are created through the gateway's SDM route, like every other API call. */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));

vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));

vi.mock('axios', () => {
  const client = {
    get: vi.fn(),
    post,
    patch: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    request: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { default: { create: () => client }, create: () => client };
});

import { api } from '../api';

beforeEach(() => {
  post.mockReset();
  post.mockResolvedValue({ data: { id: 'urn:ngsi-ld:Device:d1' } });
});

describe('createSDMIoTEntity', () => {
  it('posts to the gateway SDM route', async () => {
    await api.createSDMIoTEntity('Device', { name: 'Probe' });

    expect(post).toHaveBeenCalledWith('/api/sdm/entities/Device/instances', { name: 'Probe' });
  });
});
