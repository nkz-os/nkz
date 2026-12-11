import { useCallback, useEffect, useRef, useState } from 'react';
import api from '@/services/api';
import { deviceReadings, DeviceReading } from '@/utils/deviceMeasurement';

const REFRESH_MS = 60_000;

/** Current readings of a sensor, read again every minute. A failed refresh keeps the last ones. */
export function useDeviceReadings(deviceId: string) {
  const [state, setState] = useState<{ id: string; readings: DeviceReading[] | null; failed: boolean; now: number }>(
    { id: deviceId, readings: null, failed: false, now: Date.now() });
  const run = useRef(0);

  const refresh = useCallback(async () => {
    const mine = ++run.current;
    let readings: DeviceReading[] | null = null;
    try {
      readings = deviceReadings(await api.getDeviceMeasurements(deviceId));
    } catch { /* told through `failed` */ }
    if (mine !== run.current) return; // another sensor, or a later refresh
    setState((s) => ({
      id: deviceId,
      readings: readings ?? (s.id === deviceId ? s.readings : null),
      failed: readings === null,
      now: Date.now(),
    }));
  }, [deviceId]);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), REFRESH_MS);
    return () => { clearInterval(timer); run.current += 1; }; // drops the answer in flight
  }, [refresh]);

  const current = state.id === deviceId;
  return { readings: current ? state.readings : null, failed: current && state.failed, now: state.now, refresh };
}
