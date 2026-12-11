import { describe, expect, it, vi } from 'vitest';
import api from '../api';

describe('getSensorSeries', () => {
  const ask = async (extremes: boolean, reading = { channel: 'x', low: 'xMin', high: 'xMax' } as { channel: string; low?: string; high?: string }) => {
    const post = vi.spyOn((api as any).client, 'post').mockResolvedValue({ data: {} });
    await api.getSensorSeries('urn:d', reading, { from: 0, to: 3_600_000 }, 60, extremes);
    return post.mock.lastCall! as any[];
  };

  it('asks for the mean, the minimum and the maximum, with the gaps', async () => {
    const [url, body] = await ask(true);
    expect(url).toBe('/api/timeseries/v2/query');
    expect(body).toMatchObject({ time_from: '1970-01-01T00:00:00.000Z', time_to: '1970-01-01T01:00:00.000Z', resolution: 60, fill: 'none' });
    expect(body.series.map((s: any) => [s.entity_urn, s.attribute, s.agg])).toEqual([['urn:d', 'x', 'avg'], ['urn:d', 'xMin', 'min'], ['urn:d', 'xMax', 'max']]);
  });

  it('without channels of its own, the extremes are of the magnitude; or none', async () => {
    expect((await ask(true, { channel: 'x' }))[1].series.map((s: any) => s.attribute)).toEqual(['x', 'x', 'x']);
    expect((await ask(false))[1].series).toHaveLength(1);
  });
});
