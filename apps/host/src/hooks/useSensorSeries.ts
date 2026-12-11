import { useCallback, useEffect, useRef, useState } from 'react';
import api from '@/services/api';
import { hasExtremes, pointsFor, Preset, presetSpan, SeriesPoint, seriesPoints, Span } from '@/utils/sensorSeries';

interface State { key: string; span: Span | null; points: SeriesPoint[] | null; failed: boolean }

/** A magnitude of a sensor over a range. A range that ends now is read again as it moves on. */
export function useSensorSeries(deviceId: string, reading: { channel: string; low?: string; high?: string }, range: Preset | Span) {
  const { channel, low, high } = reading;
  const custom = typeof range === 'string' ? null : range;
  const preset = typeof range === 'string' ? range : null;
  const key = JSON.stringify([deviceId, channel, low, high, range]);
  const [state, setState] = useState<State>({ key, span: null, points: null, failed: false });
  const run = useRef(0);

  const read = useCallback(async () => {
    const mine = ++run.current;
    const [deviceUrn, name, lowest, highest, wanted] = JSON.parse(key) as [string, string, string | null, string | null, Preset | Span];
    const span = typeof wanted === 'string' ? presetSpan(wanted, Date.now()) : wanted;
    let points: SeriesPoint[] | null = null;
    try {
      points = seriesPoints(await api.getSensorSeries(deviceUrn,
        { channel: name, low: lowest ?? undefined, high: highest ?? undefined }, span, pointsFor(span), hasExtremes(span)));
    } catch { /* told through `failed` */ }
    if (mine !== run.current) return;
    setState((s) => (points !== null ? { key, span, points, failed: false }
      : { key, span: s.key === key && s.points ? s.span : span, points: s.key === key ? s.points : null, failed: true }));
  }, [key]);

  useEffect(() => {
    void read();
    const timer = custom ? null : setInterval(() => void read(), preset === '2h' ? 60_000 : 300_000);
    return () => {
      if (timer) clearInterval(timer);
      run.current += 1;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` holds the range
  }, [read]);

  return state.key === key ? state : { key, span: null, points: null, failed: false };
}
