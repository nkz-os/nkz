/** The real-time section asks again every few seconds for a machine or a sensor, and once a minute for a weather station. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';

const state = vi.hoisted(() => ({ type: 'WeatherStation', asked: [] as Array<{ deviceId: string; pollingInterval: number; enablePolling: boolean }> }));
vi.mock('@/context/ViewerContext', () => ({
  useViewer: () => ({ selectedEntityId: 'urn:ngsi-ld:Thing:acme:x1', selectedEntityType: state.type, clearSelection: vi.fn() }),
}));
vi.mock('@/context/ModuleContext', () => ({ useModules: () => ({ modules: [] }) }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));
vi.mock('@/components/parcels/ParcelDetailsPanel', () => ({ ParcelDetailsPanel: () => null }));
vi.mock('@/components/Timeline/TimelineView', () => ({ TimelineView: () => null }));
vi.mock('@/services/api', () => ({ default: { getDeviceMeasurements: vi.fn(async () => []) } }));
vi.mock('../SensorChart', () => ({ SensorChart: () => null }));
vi.mock('@/hooks/useTelemetry', () => ({
  useTelemetry: (options: { deviceId: string; pollingInterval: number; enablePolling: boolean }) => {
    state.asked.push(options);
    return { latestTelemetry: null, isLoadingLatest: false, error: null, isConnected: false,
      getMeasurementValue: () => null, getMeasurementUnit: () => null, refreshLatest: vi.fn() };
  },
}));

import CoreContextPanel, { LIVE_POLL_MS, STATION_POLL_MS } from '../CoreContextPanel';

const paceFor = (type: string) => {
  state.type = type; state.asked.length = 0;
  render(<CoreContextPanel entityData={{ id: 'urn:ngsi-ld:Thing:acme:x1', type, name: 'Thing' }} />);
  expect(state.asked.length).toBeGreaterThan(0);
  expect(state.asked.every((o) => o.enablePolling)).toBe(true);
  return [...new Set(state.asked.map((o) => o.pollingInterval))];
};

describe('CoreContextPanel real-time pace', () => {
  beforeEach(() => { state.asked.length = 0; });

  it('asks once a minute for a weather station', () => {
    expect(STATION_POLL_MS).toBe(60_000);
    expect(paceFor('WeatherStation')).toEqual([STATION_POLL_MS]);
    expect(paceFor('WeatherObserved')).toEqual([STATION_POLL_MS]);
  });

  it('keeps asking every few seconds for a machine and for a sensor', () => {
    expect(LIVE_POLL_MS).toBe(5_000);
    expect(paceFor('ManufacturingMachine')).toEqual([LIVE_POLL_MS]);
    expect(paceFor('AgriSensor')).toEqual([LIVE_POLL_MS]);
  });
});
