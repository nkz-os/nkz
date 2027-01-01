// =============================================================================
// Weather Widget Component - AEMET Integration
// =============================================================================
// Widget para mostrar información meteorológica de AEMET en el dashboard
// =============================================================================

import React, { useState, useEffect, useCallback, useRef } from 'react';
import { Cloud, Thermometer, Droplets, Wind, MapPin, Search, Loader2, AlertCircle, RefreshCw, Sprout } from 'lucide-react';
import api from '@/services/api';
import { useI18n } from '@/context/I18nContext';
import { useTenantHomeLocation } from '@/hooks/useTenantHomeLocation';
import { logger } from '@/utils/logger';
import { failureMessage, isAccessAnswer } from '@/utils/requestFailure';
import { useWeatherPageReads } from '@/hooks/weatherPageReads';
import { isStale as isOldReading, readLatestObservations, readObservations, readParcelWeather, readWeatherLocations } from '@/services/weatherReads';
import { pageParcel } from '@/components/weather/pageParcel';
import { WeatherReadingNotice } from '@/components/weather/WeatherReadingNotice';
import { NO_READING, type RetryWait, type WeatherReading } from '@/components/weather/weatherReading';
import { Button, Input } from '@nekazari/ui-kit';
import { SHORT_DAY_TIME, WEEKDAY_DAY, formatDate } from '@/utils/dateLocale';

/* eslint-disable @typescript-eslint/no-explicit-any */
interface WeatherData {
  observed_at: string;
  temp_avg?: number;
  temp_min?: number;
  temp_max?: number;
  humidity_avg?: number;
  precip_mm?: number;
  solar_rad_w_m2?: number;
  eto_mm?: number;
  wind_speed_ms?: number;
  wind_direction_deg?: number;
  pressure_hpa?: number;
  gdd_accumulated?: number;
  viento?: {
    direccion: string;
    /** km/h; null when the observation carries no wind speed. */
    velocidad: number | null;
  };
}

/**
 * The current conditions this card is showing, for a second place on the same
 * page that repeats them: one request and one reading, so both always agree.
 */
export interface CurrentConditions {
  state: 'loading' | 'ready' | 'empty' | 'failed';
  /** °C; null when the observation carries no temperature. */
  tempC: number | null;
  /** km/h; null when the observation carries no wind speed. */
  windKmh: number | null;
  /** mm; null when the observation carries no precipitation. */
  precipMm: number | null;
  /** With `failed`: the wait the service asked for before a retry, when it is the service that failed. */
  retryWait?: RetryWait;
}

/** Observations carry wind speed in m/s; the tile shows km/h. Calm (0) is a value, not a gap. */
const windSpeedKmh = (metresPerSecond?: number | null): number | null =>
  metresPerSecond == null ? null : Math.round(metresPerSecond * 3.6);

interface ForecastData {
  fecha: string;
  t_maxima: number;
  t_minima: number;
  estado_cielo?: string;
  precipitacion_proba?: number;
}

interface ParcelOption {
  id: string;
  name: string;
}

interface WeatherWidgetProps {
  municipalityCode?: string;
  municipalityName?: string;
  latitude?: number;
  longitude?: number;
  parcelId?: string;
  onMunicipalitySelect?: (code: string, name: string) => void;
  onParcelSelect?: (parcelId: string, parcelName: string) => void;
  /** Told whenever the conditions shown by the card change. */
  onCurrentChange?: (current: CurrentConditions) => void;
  /** Change it to make the card ask again (a retry pressed elsewhere on the page). */
  reloadSignal?: number;
}

export const WeatherWidget: React.FC<WeatherWidgetProps> = ({
  municipalityCode,
  municipalityName,
  latitude: _latitude,
  longitude: _longitude,
  parcelId,
  onMunicipalitySelect,
  onParcelSelect,
  onCurrentChange,
  reloadSignal = 0,
}) => {
  const { t, language } = useI18n();
  
  // Auto-detect home location from tenant if not provided
  const { location: homeLocation } = useTenantHomeLocation();
  // One request per page and place, shared with the other weather card; `version` changes on a retry or a refresh.
  const { reads, version, chosenParcel } = useWeatherPageReads();
  // What there is instead of a reading: nothing in the service, or a service that could not be asked.
  const [reading, setReading] = useState<WeatherReading>(NO_READING);
  
  const [weatherData, setWeatherData] = useState<WeatherData | null>(null);
  const [forecast, setForecast] = useState<ForecastData[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [downscaling, setDownscaling] = useState<string | null>(null);
  const [alerts, setAlerts] = useState<Array<{
    alert_type: string;
    alert_category: string;
    effective_from: string;
    effective_to: string;
    description: string;
  }>>([]);
  const [selectedMunicipalityName, setSelectedMunicipalityName] = useState<string | null>(
    municipalityName || homeLocation?.name || null
  );

  // Parcel state
  const [parcels, setParcels] = useState<ParcelOption[]>([]);
  // Parcel list request: 'failed' (error or timeout) is not 'loaded' with no parcels.
  const [parcelLoad, setParcelLoad] = useState<'loading' | 'loaded' | 'failed'>('loading');
  const loadingParcels = parcelLoad === 'loading';
  const parcelRequest = useRef(0);
  const [showParcelSearch, setShowParcelSearch] = useState(false);
  const [parcelSearchTerm, setParcelSearchTerm] = useState('');
  
  // Determine which location to use (priority: prop > tenant home location)
  const effectiveMunicipalityCode = municipalityCode || homeLocation?.municipalityCode;
  // The parcel a person chose on this page is the page's: both cards show the same one.
  const { id: effectiveParcelId, name: parcelName } = pageParcel(parcels, chosenParcel, parcelId);

  // Fetch parcels on mount + auto-select first if none selected
  const loadParcels = useCallback(async () => {
    const request = ++parcelRequest.current;
    setParcelLoad('loading');
    try {
      const result = await reads.once('parcels', () => api.listParcels());
      if (request !== parcelRequest.current) return;
      const items: ParcelOption[] = (result || [])
        .filter((e: any) => e?.id)
        .map((e: any) => ({
          id: e.id,
          name: e.name?.value || e.name || e.id?.split(':')?.pop() || 'Parcela',
        }));
      setParcels(items);
      setParcelLoad('loaded');
    } catch (err) {
      logger.warn('[WeatherWidget] Error loading parcels:', err);
      if (request === parcelRequest.current) setParcelLoad(isAccessAnswer(err) ? 'loaded' : 'failed');
    }
  }, [reads]);

  // Again on a retry: what was answered is kept, only what failed is asked again.
  useEffect(() => {
    loadParcels();
    return () => { parcelRequest.current += 1; };
  }, [loadParcels, version]);

  // Auto-select first parcel if none selected and parcels are loaded
  const firstParcel = parcels[0];
  useEffect(() => {
    if (firstParcel && !parcelId && !chosenParcel) onParcelSelect?.(firstParcel.id, firstParcel.name);
  }, [firstParcel, parcelId, chosenParcel, onParcelSelect]);

  useEffect(() => {
    if (!onCurrentChange) return;
    // A parcel list that failed is not "nothing configured": with nothing to show it is a failure.
    const failed = Boolean(error) || reading.kind === 'failed' || (parcelLoad === 'failed' && !weatherData);
    const state = loading || loadingParcels ? 'loading' : failed ? 'failed' : weatherData ? 'ready' : 'empty';
    onCurrentChange({
      state,
      tempC: weatherData?.temp_avg ?? null,
      windKmh: weatherData?.viento?.velocidad ?? null,
      precipMm: weatherData?.precip_mm ?? null,
      ...(reading.kind === 'failed' ? { retryWait: { retryAfter: reading.retryAfter, at: reading.at } } : {}),
    });
  }, [onCurrentChange, loading, loadingParcels, parcelLoad, error, weatherData, reading]);

  // A retry from outside starts again from whatever failed: the parcel list first.
  useEffect(() => {
    if (reloadSignal > 0) reads.retry();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reloadSignal]);

  // Load weather data (parcel priority > municipality)
  useEffect(() => {
    // Another place: its name is already on the card, so the previous reading and its alerts go at once.
    const place = effectiveParcelId || effectiveMunicipalityCode;
    if (place !== shownPlace.current) {
      shownPlace.current = place;
      setWeatherData(null);
      setForecast([]);
      setAlerts([]);
    }
    if (effectiveParcelId) {
      loadWeatherByParcel(effectiveParcelId);
    } else if (loadingParcels || parcels.length > 0) {
      // The parcel list decides first: a request for another place started now
      // could answer after the parcel's and replace its reading.
      return;
    } else if (effectiveMunicipalityCode) {
      loadWeatherByMunicipality(
        effectiveMunicipalityCode,
        municipalityName || homeLocation?.name,
        homeLocation?.municipalityCode
      );
    } else {
      loadWeatherFromPrimaryLocation();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveParcelId, effectiveMunicipalityCode, municipalityCode, homeLocation, version, loadingParcels, parcels.length]);

  // Each load takes a number; only the latest one may write. An answer that
  // arrives after a newer load started (another parcel, a retry) is dropped.
  const weatherRequest = useRef(0);
  const shownPlace = useRef<string | undefined>(undefined);
  const isStale = (request: number) => request !== weatherRequest.current;

  // The service could not be asked: said as such, with nothing asked behind the person's back.
  const showFailed = (wait: RetryWait) => {
    setReading({ kind: 'failed', retryAfter: wait.retryAfter, at: wait.at });
    setWeatherData(null);
    setForecast([]);
  };
  // The service answered and has nothing (or the answer is not for this role).
  const showEmpty = (since: string | null, known = true) => {
    setReading(known ? { kind: 'empty', since } : NO_READING);
    setWeatherData(null);
    setForecast([]);
  };

  const loadWeatherFromPrimaryLocation = async (request = ++weatherRequest.current) => {
    setLoading(true);
    setError(null);
    setReading(NO_READING);

    try {
      // Get tenant weather locations and use primary one
      const configured = await reads.once('locations', readWeatherLocations);
      if (isStale(request)) return;
      if (configured.state === 'failed') { showFailed(configured); return; }
      const places: any[] = configured.state === 'data' ? configured.rows : [];
      const primaryLocation = places.find((loc) => loc.is_primary) || places[0];

      if (primaryLocation) {
        await loadWeatherByMunicipality(primaryLocation.municipality_code, primaryLocation.municipality_name, undefined, request);
      } else {
        // No place configured is not an error: the card invites to choose one.
        showEmpty(null, false);
      }
    } catch (err: any) {
      logger.error('Error loading weather from primary location:', err);
      if (isStale(request)) return;
      setError(failureMessage(t, err, t('weather.error_loading')));
    } finally {
      if (!isStale(request)) setLoading(false);
    }
  };

  const loadWeatherByParcel = async (pid: string, request = ++weatherRequest.current) => {
    setLoading(true);
    setError(null);
    setReading(NO_READING);
    try {
      const [history, forecastRead] = await Promise.all([
        // The same request as the agronomic panel, so it is made once; the first row is the current reading.
        reads.once(`weather:parcel:${pid}:HISTORY:72`, () => readParcelWeather(pid, { source: 'OPEN-METEO', dataType: 'HISTORY', limit: 72 })),
        reads.once(`weather:parcel:${pid}:FORECAST:72`, () => readParcelWeather(pid, { source: 'OPEN-METEO', dataType: 'FORECAST', limit: 72 })),
      ]);
      if (isStale(request)) return;
      // A service that fails is not asked for another place: that would be more load on what is already down.
      if (history.state === 'failed') { showFailed(history); return; }
      if (history.state === 'no_access') { showEmpty(null, false); return; }
      if (history.state === 'empty') {
        // The parcel answered and has nothing: its municipality, when there is one, may have.
        if (effectiveMunicipalityCode) {
          await loadWeatherByMunicipality(
            effectiveMunicipalityCode, municipalityName || homeLocation?.name, homeLocation?.municipalityCode, request,
          );
        } else {
          showEmpty(history.since);
        }
        return;
      }
      const historyRes: any = history.body;
      const forecastRes: any = forecastRead.state === 'data' ? forecastRead.body : null;

      const observations = historyRes?.observations || [];
      const forecastObs = forecastRes?.observations || [];
      setDownscaling(historyRes?.downscaling || null);

      if (observations.length > 0) {
        const latest = observations[0];
        setWeatherData({
          observed_at: latest.observed_at,
          temp_avg: latest.temp_avg,
          temp_min: latest.temp_min,
          temp_max: latest.temp_max,
          humidity_avg: latest.humidity_avg,
          precip_mm: latest.precip_mm,
          pressure_hpa: latest.pressure_hpa,
          viento: {
            direccion: latest.wind_direction_deg ? `${latest.wind_direction_deg}°` : 'N',
            velocidad: windSpeedKmh(latest.wind_speed_ms),
          },
        });
      } else {
        setWeatherData(null);
      }

      // Process forecast
      if (forecastObs.length > 0) {
        const now = new Date();
        const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        const maxDate = new Date(today);
        maxDate.setDate(maxDate.getDate() + 5);

        const dailyData = new Map<string, { temps: number[]; precip: number[] }>();
        forecastObs.forEach((obs: any) => {
          if (!obs.observed_at) return;
          const obsDate = new Date(obs.observed_at);
          if (isNaN(obsDate.getTime())) return;
          const obsDateOnly = new Date(obsDate.getFullYear(), obsDate.getMonth(), obsDate.getDate());
          const dateKey = obsDateOnly.toISOString().split('T')[0];
          const todayTime = today.getTime();
          const obsTime = obsDateOnly.getTime();
          if (obsTime >= todayTime && obsTime <= maxDate.getTime()) {
            if (!dailyData.has(dateKey)) dailyData.set(dateKey, { temps: [], precip: [] });
            const dayData = dailyData.get(dateKey)!;
            if (obs.temp_avg != null) dayData.temps.push(obs.temp_avg);
            if (obs.temp_min != null) dayData.temps.push(obs.temp_min);
            if (obs.temp_max != null) dayData.temps.push(obs.temp_max);
            if (obs.precip_mm != null && obs.precip_mm > 0) dayData.precip.push(obs.precip_mm);
          }
        });

        const forecastTransformed = Array.from(dailyData.entries())
          .map(([dateKey, dayData]) => {
            const dateOnly = new Date(dateKey + 'T00:00:00');
            const temps = dayData.temps.filter(t => t != null);
            const tMax = temps.length > 0 ? Math.max(...temps) : 0;
            const tMin = temps.length > 0 ? Math.min(...temps) : 0;
            const totalPrecip = dayData.precip.reduce((s, p) => s + p, 0);
            return {
              fecha: dateKey,
              fechaDate: new Date(dateOnly.getFullYear(), dateOnly.getMonth(), dateOnly.getDate()),
              t_maxima: tMax,
              t_minima: tMin,
              estado_cielo: totalPrecip > 0 ? 'Lluvia' : 'Despejado',
              precipitacion_proba: totalPrecip > 0 ? Math.min(100, totalPrecip * 10) : 0,
            };
          })
          .filter(item => item.fechaDate.getTime() >= today.getTime())
          .sort((a, b) => new Date(a.fecha).getTime() - new Date(b.fecha).getTime())
          .slice(0, 5);

        setForecast(forecastTransformed);
      } else {
        setForecast([]);
      }

      // Load alerts for parcel's municipality
      if (historyRes?.municipality_code) {
        try {
          const alertData = await reads.once(`weather:alerts:${historyRes.municipality_code}`, () => api.getWeatherAlerts({ municipality_code: historyRes.municipality_code }));
          if (!isStale(request)) setAlerts(alertData.alerts || []);
        } catch {
          if (!isStale(request)) setAlerts([]);
        }
      }
    } catch (err: any) {
      logger.warn('[WeatherWidget] Parcel weather could not be shown:', err);
      if (isStale(request)) return;
      if (!isAccessAnswer(err)) {
        // A failed request is shown as a failure, not as "no data", and no other place is asked for.
        setError(t('weather.error_loading'));
        setWeatherData(null);
        setForecast([]);
      }
    } finally {
      if (!isStale(request)) setLoading(false);
    }
  };

  const handleParcelSelect = (id: string, name: string) => {
    reads.chooseParcel(id);
    setShowParcelSearch(false);
    setParcelSearchTerm('');
    if (onParcelSelect) {
      onParcelSelect(id, name);
    }
  };

  const loadWeatherByMunicipality = async (code?: string, name?: string, _province?: string, request = ++weatherRequest.current) => {
    const targetCode = code || municipalityCode;
    if (!targetCode) return;

    setLoading(true);
    setError(null);
    setReading(NO_READING);

    try {
      // Municipality-based query
      setDownscaling(null);
      const latest = await reads.once(`weather:latest:${targetCode}`, () => readLatestObservations({
        municipalityCode: targetCode, source: 'OPEN-METEO', dataType: 'HISTORY',
      }));
      if (isStale(request)) return;
      if (latest.state === 'failed') { showFailed(latest); return; }
      if (latest.state === 'no_access') { showEmpty(null, false); return; }
      const observations: any[] = latest.state === 'data' ? latest.rows : [];

      // Get forecast data: without it the reading is still shown
      const forecastRead = await reads.once(`weather:obs:${targetCode}:FORECAST:200`, () => readObservations({
        municipalityCode: targetCode, source: 'OPEN-METEO', dataType: 'FORECAST', limit: 200,
      }));
      if (isStale(request)) return;
      const forecastData: { observations?: any[]; count?: number } | null =
        forecastRead.state === 'data' ? { observations: forecastRead.rows, count: forecastRead.rows.length } : null;

      // No data in DB for this municipality — show clean empty state
      if (observations.length === 0 && (!forecastData || forecastData.observations?.length === 0)) {
        logger.debug('[WeatherWidget] No weather data available for municipality', {
          observationsCount: observations.length,
          forecastDataCount: forecastData?.observations?.length || 0
        });
        showEmpty(latest.state === 'empty' ? latest.since : null);
        setLoading(false);
        return;
      }

      // Process data from DB
      if (observations.length > 0) {
        const latest = observations[0];
        if (name) setSelectedMunicipalityName(name);
        // Transform to widget format
        setWeatherData({
          observed_at: latest.observed_at,
          temp_avg: latest.temp_avg,
          temp_min: latest.temp_min,
          temp_max: latest.temp_max,
          humidity_avg: latest.humidity_avg,
          precip_mm: latest.precip_mm,
          pressure_hpa: latest.pressure_hpa,
          viento: {
            direccion: latest.wind_direction_deg ? `${latest.wind_direction_deg}°` : 'N',
            velocidad: windSpeedKmh(latest.wind_speed_ms),
          },
        });
      }

      // Process forecast from DB
      const forecastObservations = forecastData?.observations || [];

      let forecastProcessed = false;
      if (forecastObservations.length > 0) {
        // Transform forecast to widget format
        // Group hourly observations by date and calculate daily min/max
        const nowForDB = new Date();
        const todayForDB = new Date(nowForDB.getFullYear(), nowForDB.getMonth(), nowForDB.getDate());
        const maxDate = new Date(todayForDB);
        maxDate.setDate(maxDate.getDate() + 5);

        const dailyData = new Map<string, {
          temps: number[];
          precip: number[];
          weatherCodes: string[];
        }>();

        forecastObservations.forEach((obs: any) => {
          if (!obs.observed_at) return;
          
          const obsDate = new Date(obs.observed_at);
          if (isNaN(obsDate.getTime())) {
            logger.warn('[WeatherWidget] Invalid date in forecast observation:', obs.observed_at);
            return;
          }
          
          // Get date only (ignore time)
          const obsDateOnly = new Date(obsDate.getFullYear(), obsDate.getMonth(), obsDate.getDate());
          const dateKey = obsDateOnly.toISOString().split('T')[0];
          
          // Only include today and future dates (exclude yesterday)
          // Compare dates properly to avoid timezone issues
          const todayTime = todayForDB.getTime();
          const obsTime = obsDateOnly.getTime();
          if (obsTime >= todayTime && obsTime <= maxDate.getTime()) {
            if (!dailyData.has(dateKey)) {
              dailyData.set(dateKey, { temps: [], precip: [], weatherCodes: [] });
            }
            
            const dayData = dailyData.get(dateKey)!;
            
            // Collect temperatures (use temp_avg if temp_min/max not available)
            if (obs.temp_avg !== null && obs.temp_avg !== undefined) {
              dayData.temps.push(obs.temp_avg);
            }
            if (obs.temp_min !== null && obs.temp_min !== undefined) {
              dayData.temps.push(obs.temp_min);
            }
            if (obs.temp_max !== null && obs.temp_max !== undefined) {
              dayData.temps.push(obs.temp_max);
            }
            
            // Collect precipitation
            if (obs.precip_mm !== null && obs.precip_mm !== undefined && obs.precip_mm > 0) {
              dayData.precip.push(obs.precip_mm);
            }
            
            // Collect weather codes
            if (obs.metadata?.weather_code) {
              dayData.weatherCodes.push(obs.metadata.weather_code);
            }
          }
        });
        
        // Transform to forecast format (calculate min/max from collected temps)
        const nowForDBTransform = new Date();
        const todayForDBTransform = new Date(nowForDBTransform.getFullYear(), nowForDBTransform.getMonth(), nowForDBTransform.getDate());
        const todayTime = todayForDBTransform.getTime();
        
        const forecastTransformed = Array.from(dailyData.entries())
          .map(([dateKey, dayData]) => {
            const dateOnly = new Date(dateKey + 'T00:00:00');
            const temps = dayData.temps.filter(t => t !== null && t !== undefined);
            const t_maxima = temps.length > 0 ? Math.max(...temps) : null;
            const t_minima = temps.length > 0 ? Math.min(...temps) : null;
            const totalPrecip = dayData.precip.reduce((sum, p) => sum + p, 0);
            const hasPrecip = totalPrecip > 0;
            
            return {
              fecha: dateKey,
              fechaDate: new Date(dateOnly.getFullYear(), dateOnly.getMonth(), dateOnly.getDate()),
              t_maxima: t_maxima || 0,
              t_minima: t_minima || 0,
              estado_cielo: hasPrecip ? 'Lluvia' : 'Despejado',
              precipitacion_proba: hasPrecip ? Math.min(100, totalPrecip * 10) : 0,
            };
          })
          .filter(item => item.fechaDate.getTime() >= todayTime) // Exclude yesterday explicitly
          .sort((a, b) => new Date(a.fecha).getTime() - new Date(b.fecha).getTime())
          .slice(0, 5); // Get first 5 days
        
        if (forecastTransformed.length >= 5) {
          setForecast(forecastTransformed);
          forecastProcessed = true;
          logger.debug('[WeatherWidget] Forecast successfully processed from DB:', forecastTransformed.length, 'days');
        } else if (forecastTransformed.length > 0) {
          logger.debug('[WeatherWidget] Forecast from DB has fewer than 5 days (', forecastTransformed.length, ')');
          setForecast(forecastTransformed);
        } else {
          logger.warn(`[WeatherWidget] Forecast empty. Total observations: ${forecastObservations.length}`);
          logger.debug('[WeatherWidget] Daily data keys:', Array.from(dailyData.keys()));
        }
      }

      // Forecast not in DB — keep whatever partial forecast we got, if any
      if (!forecastProcessed && forecast.length === 0) {
        logger.debug('[WeatherWidget] No forecast data available for municipality');
      }

      // Update municipality name if provided
      if (name && onMunicipalitySelect) {
        onMunicipalitySelect(targetCode, name);
      }

      // Load active weather alerts for this municipality
      try {
        const alertData = await reads.once(`weather:alerts:${targetCode}`, () => api.getWeatherAlerts({ municipality_code: targetCode }));
        if (!isStale(request)) setAlerts(alertData.alerts || []);
      } catch (alertErr) {
        logger.warn('Error fetching weather alerts:', alertErr);
        if (!isStale(request)) setAlerts([]);
      }
    } catch (err: any) {
      logger.error('Error loading weather by municipality:', err);
      if (isStale(request)) return;
      const errorMessage = failureMessage(t, err, t('weather.error_loading'));
      setError(errorMessage);
      // Clear data on error
      setWeatherData(null);
      setForecast([]);
    } finally {
      if (!isStale(request)) setLoading(false);
    }
  };

  return (
    <div className="bg-nkz-surface rounded-2xl shadow-lg overflow-hidden">
      {/* Header */}
      <div className="bg-nkz-surface-sunken border-b border-nkz-border px-6 py-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <Cloud className="w-6 h-6 text-nkz-accent-strong" />
            <div>
              <h2 className="text-xl font-bold text-nkz-text-primary">{t('weather.widget_title')}</h2>
              <p className="text-sm text-nkz-text-secondary">
                {parcelName
                  ? parcelName
                  : selectedMunicipalityName || municipalityName || homeLocation?.name || t('weather.widget_subtitle_select')}
                {!parcelName && homeLocation?.municipalityCode ? ` (${homeLocation.municipalityCode})` : ''}
              </p>
            </div>
          </div>
          <div className="flex gap-2">
            <Button
              onClick={() => setShowParcelSearch(!showParcelSearch)}
              className="px-3 py-2 bg-nkz-surface border border-nkz-border hover:bg-nkz-bg-secondary rounded-lg transition text-nkz-text-primary text-sm flex items-center gap-2"
            >
              <Sprout className="w-4 h-4" />
              {effectiveParcelId
                ? t('weather.change_parcel')
                : t('weather.select_parcel')}
            </Button>
            <Button
              // Ask the service again: for both weather cards of the page, once.
              onClick={() => reads.refresh()}
              disabled={loading || reading.kind === 'failed' || (!effectiveParcelId && !effectiveMunicipalityCode)}
              className="px-3 py-2 bg-nkz-surface border border-nkz-border hover:bg-nkz-bg-secondary rounded-lg transition text-nkz-text-primary disabled:opacity-50"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            </Button>
          </div>
        </div>
      </div>

      {/* Parcel Search */}
      {showParcelSearch && (
        <div className="p-4 bg-nkz-bg-secondary border-b">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-5 h-5 text-nkz-muted" />
            <Input
              type="text"
              value={parcelSearchTerm}
              onChange={(e: any) => setParcelSearchTerm(e.target.value)}
              placeholder={t('weather.search_parcel_placeholder')}
              className="w-full pl-10 pr-4 py-2 border border-nkz-border rounded-lg bg-nkz-surface text-nkz-text-primary focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
            />
            {loadingParcels && (
              <Loader2 className="absolute right-3 top-1/2 -translate-y-1/2 w-5 h-5 text-nkz-muted animate-spin" />
            )}
          </div>
          {loadingParcels ? (
            <div className="mt-2 p-4 text-center text-nkz-muted">
              <Loader2 className="w-5 h-5 animate-spin mx-auto mb-2" />
              <p className="text-sm">{t('weather.loading_parcels')}</p>
            </div>
          ) : parcelLoad === 'failed' ? (
            <div role="alert" className="mt-2 p-3 text-sm text-center bg-nkz-danger-soft border border-nkz-danger/30 rounded-lg">
              <p className="text-nkz-danger-strong mb-2">{t('weather.parcels_load_failed')}</p>
              <Button variant="secondary" size="sm" onClick={() => reads.retry()}>{t('retry')}</Button>
            </div>
          ) : parcels.length > 0 ? (
            <div className="mt-2 max-h-64 overflow-y-auto border border-nkz-border rounded-lg bg-nkz-surface shadow-lg">
              {parcels
                .filter(p => !parcelSearchTerm || p.name.toLowerCase().includes(parcelSearchTerm.toLowerCase()))
                .map((parcel) => (
                  <Button
                    key={parcel.id}
                    onClick={() => handleParcelSelect(parcel.id, parcel.name)}
                    className={`w-full px-4 py-2 text-left hover:bg-nkz-success-soft transition flex items-center gap-2 border-b border-nkz-border last:border-b-0 ${
                      effectiveParcelId === parcel.id ? 'bg-nkz-success-soft font-medium' : ''
                    }`}
                  >
                    <MapPin className="w-4 h-4 text-nkz-success flex-shrink-0" />
                    <span className="text-sm text-nkz-text-primary truncate">{parcel.name}</span>
                  </Button>
                ))}
              {parcels.filter(p => !parcelSearchTerm || p.name.toLowerCase().includes(parcelSearchTerm.toLowerCase())).length === 0 && (
                <div className="p-3 text-sm text-nkz-muted text-center">
                  {t('weather.no_parcels_found')}
                </div>
              )}
            </div>
          ) : (
            <div className="mt-2 p-3 text-sm text-nkz-muted text-center bg-nkz-bg-secondary rounded-lg">
              {t('weather.no_parcels')}
            </div>
          )}
        </div>
      )}

      {/* Content */}
      <div className="p-6">
        {error && (
          <div className="mb-4 p-4 bg-nkz-danger-soft border border-nkz-danger/30 rounded-lg flex items-start gap-3">
            <AlertCircle className="w-5 h-5 text-nkz-danger-strong flex-shrink-0 mt-0.5" />
            <div className="flex-1">
              <p className="text-nkz-danger-strong text-sm">{error}</p>
            </div>
          </div>
        )}

        {/* Weather Alerts (MeteoAlarm EU) */}
        {alerts.length > 0 && (
          <div className="mb-4 space-y-2">
            {alerts.map((alert, idx) => {
              const alertColors: Record<string, string> = {
                RED: 'bg-red-600 border-red-700 text-white',
                ORANGE: 'bg-orange-700 border-orange-800 text-white',
                YELLOW: 'bg-nkz-warning-soft border-nkz-warning text-nkz-warning-strong',
              };
              const alertLabels: Record<string, string> = {
                RED: 'Alerta Roja',
                ORANGE: 'Alerta Naranja',
                YELLOW: 'Alerta Amarilla',
              };
              const bg = alertColors[alert.alert_type] || alertColors.YELLOW;
              const label = alertLabels[alert.alert_type] || alert.alert_type;
              return (
                <div
                  key={idx}
                  className={`${bg} px-4 py-3 rounded-lg border flex items-start gap-3`}
                >
                  <AlertCircle className="w-5 h-5 flex-shrink-0 mt-0.5" />
                  <div className="min-w-0">
                    <p className="font-semibold text-sm">
                      {label} — {alert.alert_category || t('weather.alert_category_default')}
                    </p>
                    {alert.description && (
                      <p className="text-xs mt-1 opacity-90 line-clamp-2">
                        {alert.description}
                      </p>
                    )}
                    <p className="text-xs mt-1 opacity-75">
                      {formatDate(alert.effective_from, language, SHORT_DAY_TIME)}
                      {alert.effective_to && ` — ${formatDate(alert.effective_to, language, SHORT_DAY_TIME)}`}
                    </p>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* A failed parcel list keeps its notice while a fallback place is being asked for. */}
        {loading && !weatherData && parcelLoad !== 'failed' ? (
          <div className="text-center py-12">
            <Loader2 className="w-8 h-8 animate-spin text-nkz-info mx-auto mb-4" />
              <p className="text-nkz-text-secondary">{t('weather.loading')}</p>
          </div>
        ) : weatherData ? (
          <>
            {isOldReading(weatherData, Date.now()) && (
              <p role="status" className="mb-4 text-sm font-medium text-nkz-warning-strong">
                {t('weather.reading_from', { date: formatDate(weatherData.observed_at, language, SHORT_DAY_TIME) })}
              </p>
            )}
            {/* Current Weather */}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
              <div className="bg-nkz-surface-sunken rounded-xl p-4">
                <div className="flex items-center gap-2 mb-2">
                  <Thermometer className="w-5 h-5 text-nkz-text-secondary" />
                  <span className="text-xs font-medium text-nkz-text-secondary">{t('weather.temperature')}</span>
                </div>
                <p className="text-2xl font-bold text-nkz-text-primary">{weatherData.temp_avg?.toFixed(1) || 'N/A'}°C</p>
              </div>

              <div className="bg-nkz-surface-sunken rounded-xl p-4">
                <div className="flex items-center gap-2 mb-2">
                  <Droplets className="w-5 h-5 text-nkz-info" />
                  <span className="text-xs font-medium text-nkz-info">{t('weather.humidity')}</span>
                </div>
                <p className="text-2xl font-bold text-nkz-text-primary">{weatherData.humidity_avg?.toFixed(0) || 'N/A'}%</p>
              </div>

              <div className="bg-nkz-surface-sunken rounded-xl p-4">
                <div className="flex items-center gap-2 mb-2">
                  <Wind className="w-5 h-5 text-nkz-text-secondary" />
                  <span className="text-xs font-medium text-nkz-text-secondary">{t('weather.wind')}</span>
                </div>
                <p className="text-2xl font-bold text-nkz-text-primary">{weatherData.viento?.velocidad ?? 'N/A'} km/h</p>
                <p className="text-xs text-nkz-text-secondary mt-1">{weatherData.viento?.direccion || (weatherData.wind_direction_deg ? `${weatherData.wind_direction_deg}°` : 'N/A')}</p>
              </div>

              <div className="bg-nkz-surface-sunken rounded-xl p-4">
                <div className="flex items-center gap-2 mb-2">
                  <Cloud className="w-5 h-5 text-nkz-text-secondary" />
                  <span className="text-xs font-medium text-nkz-text-secondary">{t('weather.pressure')}</span>
                </div>
                <p className="text-2xl font-bold text-nkz-text-primary">{weatherData.pressure_hpa?.toFixed(0) || 'N/A'} hPa</p>
              </div>

              {weatherData.gdd_accumulated != null && (
                <div className="bg-nkz-surface-sunken rounded-xl p-4">
                  <div className="flex items-center gap-2 mb-2">
                    <Thermometer className="w-5 h-5 text-nkz-text-secondary" />
                    <span className="text-xs font-medium text-nkz-text-secondary">{t('weather.gdd')}</span>
                  </div>
                  <p className="text-2xl font-bold text-nkz-text-primary">{weatherData.gdd_accumulated.toFixed(0)}°D</p>
                  <p className="text-xs text-nkz-text-secondary mt-1">{t('weather.gdd_base_10')}</p>
                </div>
              )}

              {weatherData.eto_mm != null && (
                <div className="bg-nkz-surface-sunken rounded-xl p-4">
                  <div className="flex items-center gap-2 mb-2">
                    <Droplets className="w-5 h-5 text-nkz-text-secondary" />
                    <span className="text-xs font-medium text-nkz-text-secondary">{t('weather.et0')}</span>
                  </div>
                  <p className="text-2xl font-bold text-nkz-text-primary">{weatherData.eto_mm.toFixed(1)} mm</p>
                  <p className="text-xs text-nkz-text-secondary mt-1">{t('weather.et0_desc')}</p>
                </div>
              )}
            </div>

            {/* Downscaling indicator */}
            {downscaling === 'applied' && (
              <div className="mb-4 p-3 bg-nkz-success-soft border border-nkz-success/30 rounded-lg flex items-center gap-2">
                <MapPin className="w-4 h-4 text-nkz-success" />
                <p className="text-xs text-nkz-success-strong">
                  {t('weather.downscaling_active')}
                </p>
              </div>
            )}

            {/* Forecast */}
            {forecast.length > 0 ? (
              <div>
                <h3 className="text-sm font-semibold text-nkz-text-secondary mb-3">{t('weather.forecast_5_days')}</h3>
                <div className="grid grid-cols-5 gap-2">
                  {forecast.slice(0, 5).map((day, idx) => (
                    <div key={idx} className="bg-nkz-bg-secondary rounded-lg p-3 text-center">
                      <p className="text-xs text-nkz-text-secondary mb-2">
                        {formatDate(day.fecha, language, WEEKDAY_DAY)}
                      </p>
                      <div className="flex items-center justify-center gap-2 mb-2">
                        <span className="text-lg font-bold text-nkz-text-primary">{day.t_maxima?.toFixed(0) || 'N/A'}°</span>
                        <span className="text-sm text-nkz-muted">{day.t_minima?.toFixed(0) || 'N/A'}°</span>
                      </div>
                      <p className="text-xs text-nkz-text-secondary">{day.estado_cielo || 'Despejado'}</p>
                      {day.precipitacion_proba && day.precipitacion_proba > 0 && (
                        <p className="text-xs text-nkz-info mt-1">💧 {day.precipitacion_proba.toFixed(0)}%</p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div className="mt-4 p-3 bg-nkz-warning-soft border border-nkz-warning/30 rounded-lg">
                <p className="text-xs text-nkz-warning-strong">
                  ⚠️ {t('weather.forecast_unavailable')}
                </p>
              </div>
            )}
          </>
        ) : parcelLoad === 'failed' ? (
          <div role="alert" className="text-center py-12">
            <AlertCircle className="w-16 h-16 text-nkz-danger mx-auto mb-4" />
            <p className="text-nkz-text-secondary mb-4">{t('weather.parcels_load_failed')}</p>
            <Button variant="secondary" onClick={() => reads.retry()}>{t('retry')}</Button>
          </div>
        ) : reading.kind !== 'none' ? (
          <WeatherReadingNotice reading={reading} onRetry={() => reads.retry()} />
        ) : (
          <div className="text-center py-12">
            <Cloud className="w-16 h-16 text-nkz-muted mx-auto mb-4" />
            <p className="text-nkz-text-secondary mb-4">{t('weather.no_data')}</p>
            <Button
              onClick={() => setShowParcelSearch(true)}
              className="px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition"
            >
              {t('weather.select_parcel')}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
};

