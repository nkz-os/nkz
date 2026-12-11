import { useEffect, useMemo, useState } from 'react';
import api from '@/services/api';
import { useI18n } from '@/context/I18nContext';
import {
  AgeBand, ageBand, ageText, deviceReadings, formatValue, magnitudeName, measurementsByDevice, newestTime,
} from '@/utils/deviceMeasurement';

const REFRESH_MS = 60_000;

/** How the map marks a sensor: the age of its newest reading, and what it measured. */
export interface SensorMark { band: AgeBand; text: string }

/**
 * The marks of the sensors, read again every minute. A sensor has none while nothing is known of it:
 * before the first answer, when that answer fails, and when its type keeps no measurements.
 */
export function useSensorMarks(sensors: { id: string; type: string }[], active: boolean): Map<string, SensorMark> {
  const { t, language } = useI18n();
  const [state, setState] = useState<{ measured: Map<string, unknown[]> | null; now: number }>({ measured: null, now: 0 });
  const wanted = active && sensors.some((s) => s.type === 'Device');

  useEffect(() => {
    if (!wanted) return;
    let live = true;
    const read = async () => {
      let measured: Map<string, unknown[]> | null = null;
      try {
        measured = measurementsByDevice(await api.getDeviceMeasurements());
      } catch { /* the ones already read keep getting older */ }
      if (live) setState((s) => ({ measured: measured ?? s.measured, now: Date.now() }));
    };
    void read();
    const timer = setInterval(() => void read(), REFRESH_MS);
    return () => { live = false; clearInterval(timer); };
  }, [wanted]);

  return useMemo(() => {
    const marks = new Map<string, SensorMark>();
    const { measured, now } = state;
    if (!measured) return marks;
    for (const { id, type } of sensors) {
      if (type !== 'Device') continue;
      const readings = deviceReadings(measured.get(id) ?? []);
      const band = ageBand(newestTime(readings), now);
      // One that is as recent as the colour says.
      const recent = readings.filter((r) => ageBand(r.observedAt, now) === band);
      const r = recent.find((x) => typeof x.value === 'number') ?? recent[0];
      marks.set(id, {
        band,
        text: r
          ? `${magnitudeName(t, r.channel)}: ${formatValue(r.value, language)}${r.unit ? ` ${r.unit}` : ''}\n${ageText(t, r.observedAt, now) ?? t('viewer.telemetry.no_time')}`
          : t('viewer.sensor_age.no_reading'),
      });
    }
    return marks;
  }, [sensors, state, t, language]);
}
