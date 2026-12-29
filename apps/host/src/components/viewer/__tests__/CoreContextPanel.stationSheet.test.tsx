/** The sheet of a weather station shows its readings as readings, never as raw data, whether or not telemetry answers. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const state = vi.hoisted(() => ({ type: 'WeatherStation', error: null as unknown }));
vi.mock('@/context/ViewerContext', () => ({
  useViewer: () => ({ selectedEntityId: 'urn:ngsi-ld:WeatherObserved:acme:w1', selectedEntityType: state.type, clearSelection: vi.fn() }),
}));
vi.mock('@/context/ModuleContext', () => ({ useModules: () => ({ modules: [] }) }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));
vi.mock('@/components/parcels/ParcelDetailsPanel', () => ({ ParcelDetailsPanel: () => null }));
vi.mock('@/components/Timeline/TimelineView', () => ({ TimelineView: () => null }));
vi.mock('@/services/api', () => ({ default: { getDeviceMeasurements: vi.fn(async () => []) } }));
vi.mock('../SensorChart', () => ({ SensorChart: () => null }));
vi.mock('@/hooks/useTelemetry', () => ({
  useTelemetry: () => ({
    latestTelemetry: null, isLoadingLatest: false, error: state.error, isConnected: false,
    getMeasurementValue: () => null, getMeasurementUnit: () => null, refreshLatest: vi.fn(),
  }),
}));

import CoreContextPanel from '../CoreContextPanel';

const station = (readings: Record<string, unknown>) =>
  ({ id: 'urn:ngsi-ld:WeatherObserved:acme:w1', type: 'WeatherStation', name: 'North station', readings });
const notFound = { response: { status: 404 } };

describe('CoreContextPanel sheet of a weather station', () => {
  beforeEach(() => { state.type = 'WeatherStation'; state.error = null; });

  it('shows the readings the station carries, and no raw data', () => {
    state.error = notFound;
    render(<CoreContextPanel entityData={station({ temperature: 21.4, humidity: 63, observedAt: '2026-06-15T09:51:00Z' })} />);
    expect(screen.getByText('21.4')).toBeTruthy();
    expect(screen.getByText('weather.temperature')).toBeTruthy();
    expect(screen.queryByText('Readings')).toBeNull();
    expect(document.body.textContent).not.toMatch(/\{"|"temperature"/);
    expect(screen.queryByText(/viewer\.telemetry\.load_error/)).toBeNull();
  });

  it('says there is no data for a station without readings, instead of an error or an empty sheet', () => {
    state.error = notFound;
    render(<CoreContextPanel entityData={station({})} />);
    expect(screen.getAllByText('viewer.telemetry.no_data').length).toBeGreaterThan(0);
    expect(screen.queryByText('Readings')).toBeNull();
    expect(document.body.textContent).not.toContain('{}');
    expect(screen.queryByText(/viewer\.telemetry\.load_error/)).toBeNull();
  });

  it('keeps telling a machine that its telemetry could not be read', () => {
    state.type = 'ManufacturingMachine'; state.error = notFound;
    render(<CoreContextPanel entityData={{ id: 'urn:ngsi-ld:ManufacturingMachine:acme:m1', type: 'ManufacturingMachine', name: 'Tractor' }} />);
    expect(screen.getByText(/viewer\.telemetry\.load_error/)).toBeTruthy();
  });
});
