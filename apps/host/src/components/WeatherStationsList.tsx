// =============================================================================
// Weather Stations List — self-contained component for the weather page.
// Fetches WeatherObserved entities from Orion-LD and shows latest readings.
// =============================================================================

import React, { useState, useEffect } from 'react';
import { Cloud, Thermometer, Droplets, Wind, Loader2 } from 'lucide-react';
import api from '@/services/api';
import { logger } from '@/utils/logger';
import { useI18n } from '@/context/I18nContext';
import { failureReason, type FailureReason } from '@/utils/requestFailure';
import { decimalText } from '@/utils/format';
import { SHORT_DAY_TIME, formatDate } from '@/utils/dateLocale';

interface WeatherStationReading {
  id: string;
  name: string;
  computed: boolean;
  temperature?: number;
  humidity?: number;
  windSpeed?: number;
  lastObserved?: string;
}

export const WeatherStationsList: React.FC = () => {
  const { t, language } = useI18n();
  const [stations, setStations] = useState<WeatherStationReading[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<FailureReason | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const stationsData = await api.getWeatherStations();

        // A station without a reading is still a station: it shows a dash, never a made-up value.
        const results: WeatherStationReading[] = stationsData.map((ws) => ({
          id: ws.id || '',
          name: ws.name || ws.id?.split(':')?.pop() || '',
          computed: ws.computed === true,
          temperature: ws.readings?.temperature,
          humidity: ws.readings?.humidity,
          windSpeed: ws.readings?.windSpeed,
          lastObserved: ws.readings?.observedAt,
        }));

        if (!cancelled) setStations(results);
      } catch (err: any) {
        logger.warn('Error loading weather stations:', err);
        if (!cancelled) setError(failureReason(err));
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    return () => { cancelled = true; };
  }, []);

  if (loading) {
    return (
      <div className="bg-nkz-surface rounded-2xl shadow-lg p-6 text-center">
        <Loader2 className="w-6 h-6 animate-spin text-sky-600 mx-auto" />
        <p className="text-sm text-nkz-muted mt-2">{t('dashboard.weather.loading_stations')}</p>
      </div>
    );
  }

  if (error || stations.length === 0) {
    return null; // silent — the page still works without stations
  }

  return (
    <div className="bg-nkz-surface rounded-2xl shadow-lg overflow-hidden">
      <div className="bg-gradient-to-r from-sky-500 to-sky-600 px-6 py-4">
        <h2 className="text-lg font-bold text-white flex items-center gap-2">
          <Cloud className="w-5 h-5" />
          {t('dashboard.weather.title')}
        </h2>
        <p className="text-xs text-sky-100 mt-1">
          {t('dashboard.weather.stations_registered', { count: stations.length })}
        </p>
      </div>
      <div className="p-4">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {stations.map((s) => (
            <div
              key={s.id}
              className="bg-nkz-bg-secondary rounded-xl p-4 border border-nkz-border hover:border-nkz-info transition"
            >
              <p className="text-sm font-semibold text-nkz-text-primary truncate mb-3">
                {s.name}
              </p>
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="text-nkz-muted flex items-center gap-1">
                    <Thermometer className="w-3.5 h-3.5 text-nkz-text-secondary" />
                    {t(s.computed ? 'weather.temperature_day_mean' : 'weather.temperature')}
                  </span>
                  <span className="font-medium text-nkz-text-primary">{s.temperature === undefined ? '—' : `${decimalText(s.temperature, language)}°C`}</span>
                </div>
                <div className="flex items-center justify-between text-xs">
                  <span className="text-nkz-muted flex items-center gap-1">
                    <Droplets className="w-3.5 h-3.5 text-nkz-text-secondary" />
                    {t(s.computed ? 'weather.humidity_day_mean' : 'weather.humidity')}
                  </span>
                  <span className="font-medium text-nkz-text-primary">{s.humidity === undefined ? '—' : `${s.humidity.toFixed(0)}%`}</span>
                </div>
                <div className="flex items-center justify-between text-xs">
                  <span className="text-nkz-muted flex items-center gap-1">
                    <Wind className="w-3.5 h-3.5 text-nkz-muted" />
                    {t(s.computed ? 'weather.wind_forecast_23h' : 'weather.wind')}
                  </span>
                  <span className="font-medium text-nkz-text-primary">{s.windSpeed === undefined ? '—' : `${decimalText(s.windSpeed * 3.6, language)} km/h`}</span>
                </div>
              </div>
              {s.lastObserved && (
                <p className="text-xs text-nkz-muted mt-2">
                  {formatDate(s.lastObserved, language, SHORT_DAY_TIME)}
                </p>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
