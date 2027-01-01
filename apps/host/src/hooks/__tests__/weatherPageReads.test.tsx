import { describe, expect, it, vi } from 'vitest';
import { act, render, renderHook, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { createWeatherPageReads, useWeatherPageReads } from '../weatherPageReads';
import { WeatherPageReadsProvider } from '../WeatherPageReadsProvider';

describe('the reads of a page', () => {
  it('asks once for two equal requests, in flight or answered', async () => {
    const reads = createWeatherPageReads();
    const load = vi.fn().mockImplementation(() => Promise.resolve({ state: 'data' }));
    const [a, b] = [reads.once('weather:latest:00001', load), reads.once('weather:latest:00001', load)];
    expect(await a).toBe(await b);
    await reads.once('weather:latest:00001', load);
    expect(load).toHaveBeenCalledTimes(1);
    await reads.once('weather:latest:00002', load);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('keeps a failure: nothing asks again by itself', async () => {
    const reads = createWeatherPageReads();
    const failing = vi.fn().mockImplementation(() => Promise.resolve({ state: 'failed', retryAfter: 30 }));
    const rejecting = vi.fn().mockImplementation(() => Promise.reject(new Error('down')));
    await reads.once('weather:a', failing);
    await reads.once('weather:a', failing);
    await expect(reads.once('parcels', rejecting)).rejects.toThrow('down');
    await expect(reads.once('parcels', rejecting)).rejects.toThrow('down');
    expect(failing).toHaveBeenCalledTimes(1);
    expect(rejecting).toHaveBeenCalledTimes(1);
  });

  it('asks again on retry only for what failed', async () => {
    const reads = createWeatherPageReads();
    const good = vi.fn().mockImplementation(() => Promise.resolve({ state: 'data' }));
    const bad = vi.fn().mockImplementation(() => Promise.resolve({ state: 'failed', retryAfter: 30 }));
    const broken = vi.fn().mockImplementation(() => Promise.reject(new Error('down')));
    await reads.once('weather:good', good); await reads.once('weather:bad', bad);
    await reads.once('parcels', broken).catch(() => undefined);
    const before = reads.version();
    reads.retry();
    expect(reads.version()).toBe(before + 1);
    await reads.once('weather:good', good); await reads.once('weather:bad', bad);
    await reads.once('parcels', broken).catch(() => undefined);
    expect(good).toHaveBeenCalledTimes(1);
    expect(bad).toHaveBeenCalledTimes(2);
    expect(broken).toHaveBeenCalledTimes(2);
  });

  it('asks again for nothing, by retry or refresh, before the wait the service asked for has passed', async () => {
    vi.useFakeTimers();
    try {
      const reads = createWeatherPageReads();
      const down = vi.fn().mockImplementation(() => Promise.resolve({ state: 'failed', retryAfter: 30, at: Date.now() }));
      await reads.once('weather:x', down);
      vi.advanceTimersByTime(29_000);
      reads.retry(); await reads.once('weather:x', down);
      reads.refresh(); await reads.once('weather:x', down);
      expect(down).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(1_000);
      reads.retry(); await reads.once('weather:x', down);
      expect(down).toHaveBeenCalledTimes(2);
    } finally { vi.useRealTimers(); }
  });

  it('asks the weather again on refresh, and keeps the lists', async () => {
    const reads = createWeatherPageReads();
    const weather = vi.fn().mockImplementation(() => Promise.resolve({ state: 'data' }));
    const list = vi.fn().mockImplementation(() => Promise.resolve([]));
    await reads.once('weather:x', weather); await reads.once('parcels', list);
    reads.refresh();
    await reads.once('weather:x', weather); await reads.once('parcels', list);
    expect(weather).toHaveBeenCalledTimes(2);
    expect(list).toHaveBeenCalledTimes(1);
  });

  it('tells its readers when a parcel is chosen, once per change', () => {
    const reads = createWeatherPageReads();
    const listener = vi.fn();
    reads.subscribe(listener);
    reads.chooseParcel('p1'); reads.chooseParcel('p1');
    expect(reads.chosenParcel()).toBe('p1');
    expect(listener).toHaveBeenCalledTimes(1);
  });
});

describe('cards on a page', () => {
  const page = (owner: string) => ({ children }: { children: ReactNode }) =>
    <WeatherPageReadsProvider owner={owner}>{children}</WeatherPageReadsProvider>;

  it('share one store under the provider and keep their own without it', async () => {
    const load = vi.fn().mockImplementation(() => Promise.resolve(1));
    const Card = ({ name }: { name: string }) => {
      const { reads } = useWeatherPageReads();
      void reads.once('weather:k', load);
      return <span>{name}</span>;
    };
    render(<WeatherPageReadsProvider owner="acme:u1"><Card name="a" /><Card name="b" /></WeatherPageReadsProvider>);
    expect(screen.getByText('b')).toBeTruthy();
    expect(load).toHaveBeenCalledTimes(1);
    render(<><Card name="c" /><Card name="d" /></>);
    expect(load).toHaveBeenCalledTimes(3);
  });

  it('render again when a retry is asked for, and see the chosen parcel', () => {
    const { result } = renderHook(() => useWeatherPageReads(), { wrapper: page('acme:u1') });
    const first = result.current.version;
    act(() => result.current.reads.retry());
    expect(result.current.version).toBe(first + 1);
    act(() => result.current.reads.chooseParcel('p2'));
    expect(result.current.chosenParcel).toBe('p2');
  });

  it('never show one owner what another was answered', async () => {
    const load = vi.fn().mockImplementation(() => Promise.resolve(1));
    let owner = 'acme:u1';
    const wrapper = ({ children }: { children: ReactNode }) => <WeatherPageReadsProvider owner={owner}>{children}</WeatherPageReadsProvider>;
    const { result, rerender } = renderHook(() => useWeatherPageReads(), { wrapper });
    await result.current.reads.once('weather:k', load);
    act(() => result.current.reads.chooseParcel('p1'));
    owner = 'demo-coop:u9'; rerender();
    expect(result.current.chosenParcel).toBeNull();
    await result.current.reads.once('weather:k', load);
    expect(load).toHaveBeenCalledTimes(2);
  });
});
