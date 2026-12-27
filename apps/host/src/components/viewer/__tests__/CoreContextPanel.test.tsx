import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

let selectedEntityType = 'AgriSensor';
vi.mock('@/context/ViewerContext', () => ({
  useViewer: () => ({ selectedEntityId: 'urn:ngsi-ld:Device:acme:d1', selectedEntityType, clearSelection: vi.fn() }),
}));
vi.mock('@/context/ModuleContext', () => ({ useModules: () => ({ modules: [] }) }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));
vi.mock('@/components/parcels/ParcelDetailsPanel', () => ({ ParcelDetailsPanel: () => null }));
vi.mock('@/components/Timeline/TimelineView', () => ({ TimelineView: () => null }));
const measurements = vi.hoisted(() => vi.fn(async (_id: string): Promise<unknown[]> => []));
vi.mock('@/services/api', () => ({ default: { getDeviceMeasurements: measurements } }));
vi.mock('../SensorChart', () => ({ SensorChart: () => null }));
vi.mock('@/hooks/useTelemetry', () => ({
  useTelemetry: () => ({
    latestTelemetry: null,
    isLoadingLatest: false,
    error: null,
    isConnected: false,
    getMeasurementValue: () => null,
    getMeasurementUnit: () => null,
    refreshLatest: vi.fn(),
  }),
}));

import CoreContextPanel from '../CoreContextPanel';

const base = { id: 'urn:ngsi-ld:Device:acme:d1', type: 'Device', name: { type: 'Property', value: 'Probe' } };

describe('CoreContextPanel official Device attributes', () => {
  it('renders an array controlledProperty as a comma list', () => {
    selectedEntityType = 'AgriSensor';
    render(<CoreContextPanel entityData={{ ...base, controlledProperty: { type: 'Property', value: ['humidity', 'temperature'] } }} />);
    expect(screen.getAllByText('humidity, temperature').length).toBeGreaterThan(0);
  });

  it('shows deviceState as the header status of a Device', () => {
    selectedEntityType = 'Device';
    render(<CoreContextPanel entityData={{ ...base, deviceState: { type: 'Property', value: 'working' }, status: 'error' }} />);
    const badges = screen.getAllByText('working').filter((el) => el.className.includes('rounded-full'));
    expect(badges).toHaveLength(1);
    expect(screen.queryAllByText('error').filter((el) => el.className.includes('rounded-full'))).toHaveLength(0);
  });
});

describe('CoreContextPanel of a registered sensor', () => {
  const probe = { ...base, deviceCategory: { type: 'Property', value: 'sensor' },
    controlledAsset: { type: 'Relationship', object: 'urn:ngsi-ld:AgriParcel:acme:p1' },
    photosyntheticPhotonFluxDensity: { type: 'Property', value: 812 } };

  it('opens the sensor panel, with every measurement', () => {
    selectedEntityType = 'Device';
    render(<CoreContextPanel entityData={probe} />);
    expect(screen.getByText('viewer.sensor.properties')).toBeTruthy();
    expect(screen.getByText(/812/)).toBeTruthy();
    expect(screen.queryByText(/Relationship/)).toBeNull();
  });

  it('its real-time tab shows magnitudes beyond temperature and humidity', async () => {
    selectedEntityType = 'Device';
    measurements.mockResolvedValueOnce([{ controlledProperty: { value: 'stemDiameterX' }, measurementType: { value: 'stemDiameterX' },
      numValue: { value: 15515, unitCode: '4H' }, dateObserved: { value: new Date().toISOString() } }]);
    render(<CoreContextPanel entityData={base} />);
    expect(await screen.findByText('15515')).toBeTruthy();
    expect(screen.getByText('µm')).toBeTruthy();
    expect(measurements).toHaveBeenCalledWith('urn:ngsi-ld:Device:acme:d1');
    expect(screen.queryByText('viewer.telemetry.tab_historical')).toBeNull();
  });

  it('a gateway is not a sensor', () => {
    selectedEntityType = 'Device';
    render(<CoreContextPanel entityData={{ ...probe, deviceCategory: { type: 'Property', value: 'network' } }} />);
    expect(screen.queryByText('viewer.sensor.properties')).toBeNull();
  });
});

describe('CoreContextPanel battery level', () => {
  it('shows the SDM fraction as a whole percentage', () => {
    selectedEntityType = 'AgriSensor';
    render(<CoreContextPanel entityData={{ ...base, batteryLevel: { type: 'Property', value: 0.82 } }} />);
    expect(screen.getByText('sensors.battery')).toBeTruthy();
    expect(screen.getByText('82')).toBeTruthy();
    expect(screen.queryByText('0.8')).toBeNull();
  });

  it('shows no battery tile when the level is unknown', () => {
    selectedEntityType = 'AgriSensor';
    render(<CoreContextPanel entityData={{ ...base, batteryLevel: { type: 'Property', value: -1 } }} />);
    expect(screen.queryByText('sensors.battery')).toBeNull();
  });
});

describe('CoreContextPanel readings of zero', () => {
  it('shows a temperature of 0 from the first source that has it', () => {
    selectedEntityType = 'AgriSensor';
    render(<CoreContextPanel entityData={{ ...base, airTemperature: { type: 'Property', value: 0 } }} />);
    expect(screen.getByText('weather.temperature')).toBeTruthy();
    expect(screen.getByText('0.0')).toBeTruthy();
  });

  it('does not replace a reading of 0 with a later source', () => {
    selectedEntityType = 'AgriSensor';
    render(<CoreContextPanel entityData={{ ...base, relativeHumidity: { type: 'Property', value: 0 },
      humidity: { type: 'Property', value: 55 } }} />);
    expect(screen.getByText('0.0')).toBeTruthy();
    expect(screen.queryByText('55.0')).toBeNull();
  });
});

describe('CoreContextPanel edit', () => {
  it('opens the entity editor on the selected entity', () => {
    selectedEntityType = 'AgriSensor';
    const opened = vi.fn();
    const listener = (e: Event) => opened((e as CustomEvent).detail);
    window.addEventListener('nkz:open-entity-editor', listener);
    render(<CoreContextPanel entityData={base} />);

    fireEvent.click(screen.getByTitle('viewer.context.edit'));

    expect(opened).toHaveBeenCalledWith({ entityId: 'urn:ngsi-ld:Device:acme:d1', entityType: 'AgriSensor' });
    window.removeEventListener('nkz:open-entity-editor', listener);
  });
});
