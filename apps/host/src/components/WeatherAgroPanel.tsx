// =============================================================================
// Weather Agro Panel Component - Triple Panel Agronomic Dashboard
// =============================================================================
// Widget para mostrar información agronómica crítica: Pulverización, Tempero, Riego
// =============================================================================

import React, { useState, useEffect, useRef } from 'react';
import { 
/* eslint-disable @typescript-eslint/no-explicit-any */
  Cloud, 
  Database,
  Droplets, 
  Wind, 
  Thermometer, 
  Sprout, 
  AlertCircle, 
  CheckCircle2, 
  XCircle,
  Loader2,
  RefreshCw,
  MapPin,
  Search
} from 'lucide-react';
import api, { type AgroStatusResponse } from '@/services/api';
import { useWeatherPageReads } from '@/hooks/weatherPageReads';
import { isStale as isOldReading, readLatestObservations, readObservations, readParcelWeather } from '@/services/weatherReads';
import { RetryAfterButton } from '@/components/weather/RetryAfterButton';
import { SHORT_DAY_TIME, formatDate } from '@/utils/dateLocale';
import { WeatherReadingNotice } from '@/components/weather/WeatherReadingNotice';
import { NO_READING, type RetryWait, type WeatherReading } from '@/components/weather/weatherReading';
import { useI18n } from '@/context/I18nContext';
import { useTenantHomeLocation } from '@/hooks/useTenantHomeLocation';
import { logger } from '@/utils/logger';
import { failureMessage, isAccessAnswer } from '@/utils/requestFailure';
import { Button, Input, ListRow } from '@nekazari/ui-kit';

interface WeatherObservation {
  observed_at: string;
  temp_avg?: number;
  humidity_avg?: number;
  wind_speed_ms?: number;
  wind_direction_deg?: number;
  precip_mm?: number;
  eto_mm?: number;
  delta_t?: number;
  pressure_hpa?: number;
  soil_moisture_0_10cm?: number;
  metadata?: {
    weather_code?: string;
    precipitation_probability?: number;
  };
}

interface WeatherAgroPanelProps {
  municipalityCode?: string;
  municipalityName?: string;
  parcelId?: string; // Optional: if provided, use parcel-specific data
  onMunicipalitySelect?: (code: string, name: string) => void;
}

type SprayingCondition = 'optimal' | 'caution' | 'not_suitable' | 'unknown';
type WorkabilityCondition = 'optimal' | 'too_wet' | 'too_dry' | 'caution' | 'unknown';
type IrrigationCondition = 'satisfied' | 'alert' | 'deficit' | 'unknown';

export const WeatherAgroPanel: React.FC<WeatherAgroPanelProps> = ({
  municipalityCode,
  municipalityName,
  parcelId,
  onMunicipalitySelect,
}) => {
  const { t, language } = useI18n();

  const { location: homeLocation, retryWait: homeRetryWait } = useTenantHomeLocation();
  // One request per page and place, shared with the weather card; `version` changes on a retry or a refresh.
  const { reads, version, chosenParcel } = useWeatherPageReads();
  // What there is instead of a reading: nothing in the service, or a service that could not be asked.
  const [reading, setReading] = useState<WeatherReading>(NO_READING);
  // Each load takes a number; only the latest one may write.
  const weatherRequest = useRef(0);
  // The current reading is there and its history could not be asked.
  const [historyWait, setHistoryWait] = useState<RetryWait | null>(null);
  // Remembered per organisation and person: another one on this browser does not get this place.
  const savedMunicipalityKey = `weatherAgroPanel_municipality:${reads.owner}`;
  
  // Load saved municipality from localStorage on mount
  const getSavedMunicipality = (): { code?: string; name?: string } => {
    try {
      const saved = localStorage.getItem(savedMunicipalityKey);
      if (saved) {
        return JSON.parse(saved);
      }
    } catch (e) {
      logger.warn('Error loading saved municipality:', e);
    }
    return {};
  };
  
  const savedMunicipality = getSavedMunicipality();
  
  // Priority: prop > saved > tenant municipality
  const [selectedMunicipalityCode, setSelectedMunicipalityCode] = useState<string | undefined>(
    municipalityCode || savedMunicipality.code || homeLocation?.municipalityCode
  );
  const [selectedMunicipalityName, setSelectedMunicipalityName] = useState<string | undefined>(
    municipalityName || savedMunicipality.name || homeLocation?.name
  );

  // Parcel state — preferred over municipality for per-parcel virtual weather stations
  const [parcels, setParcels] = useState<Array<{ id: string; name: string }>>([]);
  const [selectedParcelId, setSelectedParcelId] = useState<string | undefined>(parcelId);
  const [selectedParcelName, setSelectedParcelName] = useState<string>('');
  const [showParcelSearch, setShowParcelSearch] = useState(false);

  // Parcel list request: 'failed' (error or timeout) is not 'loaded' with no parcels.
  const [parcelLoad, setParcelLoad] = useState<'loading' | 'loaded' | 'failed'>('loading');

  // Load tenant parcels on mount — auto-select first as fallback
  const loadParcels = async () => {
    setParcelLoad('loading');
    try {
      const result = await reads.once('parcels', () => api.listParcels());
      if (result && result.length > 0) {
        const list = result.map((p: any) => ({
          id: p.id || p.parcelId || '',
          name: p.name?.value || p.name || p.parcelName || 'Sin nombre',
        }));
        setParcels(list);
        if (!parcelId && !selectedParcelId && list.length > 0) {
          setSelectedParcelId(list[0].id);
          setSelectedParcelName(list[0].name);
        }
      }
      setParcelLoad('loaded');
    } catch (err) {
      logger.warn('[WeatherAgroPanel] Error loading parcels:', err);
      setParcelLoad(isAccessAnswer(err) ? 'loaded' : 'failed');
    }
  };
  // Again on a retry: what was answered is kept, only what failed is asked again.
  useEffect(() => {
    loadParcels();
  }, [version]); // eslint-disable-line react-hooks/exhaustive-deps

  // The parcel a person chose on this page is the page's: both cards show the same one.
  useEffect(() => {
    if (!parcelId && chosenParcel && chosenParcel !== selectedParcelId) {
      setSelectedParcelId(chosenParcel);
      setSelectedParcelName(parcels.find((p) => p.id === chosenParcel)?.name ?? '');
    }
  }, [chosenParcel, parcelId, parcels]); // eslint-disable-line react-hooks/exhaustive-deps

  const [currentWeather, setCurrentWeather] = useState<WeatherObservation | null>(null);
  const [historicalWeather, setHistoricalWeather] = useState<WeatherObservation[]>([]);
  const [agroStatus, setAgroStatus] = useState<AgroStatusResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showMunicipalitySearch, setShowMunicipalitySearch] = useState(false);
  const [searchingMunicipalities, setSearchingMunicipalities] = useState(false);
  const [searchTerm, setSearchTerm] = useState('');
  const [municipalities, setMunicipalities] = useState<Array<{ code: string; name: string; province?: string; fullName?: string }>>([]);
  
  // Save municipality to localStorage when it changes
  useEffect(() => {
    if (selectedMunicipalityCode && selectedMunicipalityName) {
      try {
        localStorage.setItem(savedMunicipalityKey, JSON.stringify({
          code: selectedMunicipalityCode,
          name: selectedMunicipalityName,
        }));
      } catch (e) {
        logger.warn('Error saving municipality to localStorage:', e);
      }
    }
  }, [savedMunicipalityKey, selectedMunicipalityCode, selectedMunicipalityName]);
  
  // Update internal state when props or tenant municipality change
  useEffect(() => {
    if (municipalityCode) {
      setSelectedMunicipalityCode(municipalityCode);
    } else if (homeLocation && !selectedMunicipalityCode) {
      // Auto-set from tenant home location if no prop provided
      setSelectedMunicipalityCode(homeLocation.municipalityCode || '');
    }
    
    if (municipalityName) {
      setSelectedMunicipalityName(municipalityName);
    } else if (homeLocation && !selectedMunicipalityName) {
      // Auto-set from tenant home location if no prop provided
      setSelectedMunicipalityName(homeLocation.name || undefined);
    }
  }, [municipalityCode, municipalityName, homeLocation]);

  // Load weather data
  useEffect(() => {
    const effectiveParcelId = selectedParcelId || parcelId;
    // The parcel list decides first: a request for the municipality started now would be
    // thrown away when the first parcel is picked, and could answer after it.
    if (!effectiveParcelId && (parcelLoad === 'loading' || parcels.length > 0)) return;
    if (selectedMunicipalityCode || effectiveParcelId) {
      loadWeatherData();
    }
  }, [selectedMunicipalityCode, selectedParcelId, parcelId, parcelLoad, parcels.length, version]); // eslint-disable-line react-hooks/exhaustive-deps

  // Load agro-status when a parcel is selected
  useEffect(() => {
    const effectiveParcelId = selectedParcelId || parcelId;
    if (effectiveParcelId) {
      loadAgroStatus();
    } else {
      setAgroStatus(null);
    }
  }, [selectedParcelId, parcelId, version]); // eslint-disable-line react-hooks/exhaustive-deps

  const loadAgroStatus = async () => {
    const effectiveParcelId = selectedParcelId || parcelId;
    if (!effectiveParcelId) return;
    try {
      const resp = await reads.once(`weather:agro-status:${effectiveParcelId}`, () => api.getParcelAgroStatus(effectiveParcelId));
      setAgroStatus(resp);
    } catch (err) {
      logger.warn('Agro-status API failed, falling back to local calculation:', err);
      setAgroStatus(null);
    }
  };

  // Map backend semaphore value to UI color
  const semaphoreColor = (value: string): string => {
    switch (value) {
      case 'optimal': case 'satisfied': return 'green';
      case 'caution': case 'alert': return 'yellow';
      case 'not_suitable': case 'too_wet': case 'too_dry': case 'deficit': return 'red';
      default: return 'gray';
    }
  };

  const semaphoreLabel = (type: string, value: string): string => {
    const labels: Record<string, Record<string, string>> = {
      spraying: {
        optimal: t('weather.agro_panel.conditions.spraying_optimal'),
        caution: t('weather.agro_panel.conditions.spraying_caution'),
        not_suitable: t('weather.agro_panel.conditions.spraying_not_suitable'),
        unknown: t('weather.agro_panel.conditions.unknown'),
      },
      workability: {
        optimal: t('weather.agro_panel.conditions.workability_optimal'),
        too_wet: t('weather.agro_panel.conditions.workability_too_wet'),
        too_dry: t('weather.agro_panel.conditions.workability_too_dry'),
        caution: t('weather.agro_panel.conditions.workability_caution'),
        unknown: t('weather.agro_panel.conditions.unknown'),
      },
      irrigation: {
        satisfied: t('weather.agro_panel.conditions.irrigation_satisfied'),
        alert: t('weather.agro_panel.conditions.irrigation_alert'),
        deficit: t('weather.agro_panel.conditions.irrigation_deficit'),
        unknown: t('weather.agro_panel.conditions.unknown'),
      },
    };
    return labels[type]?.[value] || t('weather.agro_panel.conditions.unknown');
  };

  const loadWeatherData = async () => {
    const effectiveParcelId = selectedParcelId || parcelId;
    const codeToUse = selectedMunicipalityCode || municipalityCode;
    if (!codeToUse && !effectiveParcelId) return;

    const request = ++weatherRequest.current;
    const stale = () => request !== weatherRequest.current;
    setLoading(true);
    setError(null);
    setReading(NO_READING);
    setHistoryWait(null);

    const showFailed = (wait: RetryWait) => {
      setReading({ kind: 'failed', retryAfter: wait.retryAfter, at: wait.at });
      setCurrentWeather(null);
      setHistoricalWeather([]);
    };

    try {
      const useParcelApi = !!(effectiveParcelId && effectiveParcelId.length > 0);
      let latest: any[] = [];
      let historicalObs: any[] = [];
      let since: string | null = null;
      let answered = false;

      // When a parcel is selected, use the corrected parcel weather API
      if (useParcelApi) {
        const parcelWeather = await reads.once(`weather:parcel:${effectiveParcelId}:HISTORY:72`, () => readParcelWeather(effectiveParcelId!, {
          source: 'OPEN-METEO', dataType: 'HISTORY', limit: 72,
        }));
        if (stale()) return;
        // A service that fails is not asked for another place: that would be more load on what is already down.
        if (parcelWeather.state === 'failed') { showFailed(parcelWeather); return; }
        if (parcelWeather.state === 'data') {
          latest = [parcelWeather.rows[0]];
          historicalObs = parcelWeather.rows;
        } else if (parcelWeather.state === 'empty') {
          answered = true;
          since = parcelWeather.since;
        }
      }

      // Fallback: the municipality, only when the parcel answered with nothing and there is one.
      // Never without a municipality: that would be the weather of somewhere else.
      if (latest.length === 0 && codeToUse) {
        const latestRead = await reads.once(`weather:latest:${codeToUse}`, () => readLatestObservations({
          municipalityCode: codeToUse, source: 'OPEN-METEO', dataType: 'HISTORY',
        }));
        if (stale()) return;
        if (latestRead.state === 'failed') { showFailed(latestRead); return; }
        if (latestRead.state === 'data') latest = latestRead.rows;
        if (latestRead.state === 'empty') { answered = true; since = latestRead.since ?? since; }
      }

      if (historicalObs.length === 0 && codeToUse) {
        const threeDaysAgo = new Date();
        threeDaysAgo.setDate(threeDaysAgo.getDate() - 3);
        const startDate = threeDaysAgo.toISOString().split('T')[0];
        const historical = await reads.once(`weather:obs:${codeToUse}:HISTORY:${startDate}:100`, () => readObservations({
          municipalityCode: codeToUse, source: 'OPEN-METEO', dataType: 'HISTORY', startDate, limit: 100,
        }));
        if (stale()) return;
        if (historical.state === 'failed') {
          // The current reading is good: it stays, and only the history is said to be missing.
          if (latest.length === 0) { showFailed(historical); return; }
          setHistoryWait({ retryAfter: historical.retryAfter, at: historical.at });
        }
        if (historical.state === 'data') historicalObs = historical.rows;
      }

      // No data available — show clean empty state
      if (latest.length === 0 && historicalObs.length === 0) {
        logger.debug('[WeatherAgroPanel] No weather data available', {
          latestCount: latest.length,
          historicalCount: historicalObs.length,
        });
        setCurrentWeather(null);
        setHistoricalWeather([]);
        // "Nothing" is said only of a service that answered so; an answer that is not for this role says nothing.
        if (answered) setReading({ kind: 'empty', since });
      } else {
        // Use DB data
        if (latest.length > 0) {
          setCurrentWeather(latest[0]);
        }
        setHistoricalWeather(historicalObs);
      }
    } catch (err: any) {
      logger.error('Error loading weather data:', err);
      if (stale()) return;
      const errorMessage = failureMessage(t, err, t('weather.error_loading'));
      setError(errorMessage);
      // Clear data on error
      setCurrentWeather(null);
      setHistoricalWeather([]);
    } finally {
      if (!stale()) setLoading(false);
    }
  };

  const searchMunicipalities = async (term: string) => {
    if (term.length < 2) {
      setMunicipalities([]);
      return;
    }

    setSearchingMunicipalities(true);
    try {
      logger.debug('[WeatherAgroPanel] Searching municipalities with term:', term);
      const response = await api.searchMunicipalities(term);
      logger.debug('[WeatherAgroPanel] Search response:', response);
      const filtered = (response.municipalities || []).map((mun: any) => ({
        code: mun.ine_code || mun.code,
        name: mun.name,
        province: mun.province,
        fullName: mun.province ? `${mun.name} (${mun.province})` : mun.name,
      }));
      logger.debug('[WeatherAgroPanel] Filtered municipalities:', filtered);
      setMunicipalities(filtered);
    } catch (err: any) {
      logger.error('[WeatherAgroPanel] Error searching municipalities:', err);
      logger.error('[WeatherAgroPanel] Error details:', {
        message: err.message,
        response: err.response?.data,
        status: err.response?.status,
      });
      setMunicipalities([]);
      // Show error to user
      setError(failureMessage(t, err, t('weather.agro_panel.search_error')));
    } finally {
      setSearchingMunicipalities(false);
    }
  };

  useEffect(() => {
    if (searchTerm) {
      const timeout = setTimeout(() => searchMunicipalities(searchTerm), 300);
      return () => clearTimeout(timeout);
    } else {
      setMunicipalities([]);
    }
  }, [searchTerm]);

  // Calculate spraying condition
  const getSprayingCondition = (): { condition: SprayingCondition; message: string; color: string } => {
    if (!currentWeather) {
      return { condition: 'unknown', message: t('weather.agro_panel.conditions.unknown'), color: 'gray' };
    }

    const windKmh = currentWeather.wind_speed_ms ? currentWeather.wind_speed_ms * 3.6 : 0;
    const deltaT = currentWeather.delta_t || 0;
    const precipProb = currentWeather.metadata?.precipitation_probability || 0;

    // 🟢 Verde (Óptimo): Viento < 15km/h AND Delta T entre 2 y 8
    if (windKmh < 15 && deltaT >= 2 && deltaT <= 8) {
      return {
        condition: 'optimal',
        message: t('weather.agro_panel.conditions.spraying_optimal'),
        color: 'green',
      };
    }

    // 🔴 Rojo (No tratar): Viento > 20km/h OR Delta T > 10 OR Probabilidad Lluvia > 50%
    if (windKmh > 20 || deltaT > 10 || precipProb > 50) {
      return {
        condition: 'not_suitable',
        message: t('weather.agro_panel.conditions.spraying_not_suitable'),
        color: 'red',
      };
    }

    // 🟡 Amarillo (Precaución): Viento 15-20km/h OR Delta T entre 8 y 10 (o < 2)
    if ((windKmh >= 15 && windKmh <= 20) || (deltaT >= 8 && deltaT <= 10) || deltaT < 2) {
      return {
        condition: 'caution',
        message: t('weather.agro_panel.conditions.spraying_caution'),
        color: 'yellow',
      };
    }

    return { condition: 'unknown', message: t('weather.agro_panel.conditions.evaluating'), color: 'gray' };
  };


  // Calculate irrigation condition (water balance)
  const getIrrigationCondition = (): { condition: IrrigationCondition; message: string; color: string; balance: number } => {
    if (historicalWeather.length === 0) {
      return {
        condition: 'unknown',
        message: t('weather.agro_panel.conditions.unknown'),
        color: 'gray',
        balance: 0,
      };
    }

    // Calculate accumulated precipitation and ET₀ for last 3 days
    const last3Days = historicalWeather
      .filter(obs => {
        const obsDate = new Date(obs.observed_at);
        const threeDaysAgo = new Date();
        threeDaysAgo.setDate(threeDaysAgo.getDate() - 3);
        return obsDate >= threeDaysAgo;
      })
      .slice(-72); // Last 72 hours (3 days * 24 hours)

    const totalPrecip = last3Days.reduce((sum, obs) => sum + (obs.precip_mm || 0), 0);
    const totalET0 = last3Days.reduce((sum, obs) => sum + (obs.eto_mm || 0), 0);
    const balance = totalPrecip - totalET0;

    // 🟢 Verde (Satisfecho): Balance > 0
    if (balance > 0) {
      return {
        condition: 'satisfied',
        message: t('weather.agro_panel.conditions.irrigation_satisfied'),
        color: 'green',
        balance: Math.round(balance * 10) / 10,
      };
    }

    // 🔴 Rojo (Déficit Hídrico): Balance < -5mm
    if (balance < -5) {
      return {
        condition: 'deficit',
        message: t('weather.agro_panel.conditions.irrigation_deficit'),
        color: 'red',
        balance: Math.round(balance * 10) / 10,
      };
    }

    // 🟡 Amarillo (Alerta): Balance entre 0 y -5mm
    return {
      condition: 'alert',
      message: t('weather.agro_panel.conditions.irrigation_alert'),
      color: 'yellow',
      balance: Math.round(balance * 10) / 10,
    };
  };

  // Use backend semaphores when available (parcel selected + API success), fall back to local
  const backendSemaphores = agroStatus?.semaphores;
  const spraying = backendSemaphores
    ? { condition: backendSemaphores.spraying as SprayingCondition, message: semaphoreLabel('spraying', backendSemaphores.spraying), color: semaphoreColor(backendSemaphores.spraying) }
    : getSprayingCondition();
  // Tempero is only judged by the backend, against the soil module's limits for
  // this parcel; without it there is nothing honest to show.
  const workability: { condition: WorkabilityCondition; message: string; color: string; soilMoisture: number | null } = backendSemaphores
    ? { condition: backendSemaphores.workability as WorkabilityCondition, message: semaphoreLabel('workability', backendSemaphores.workability), color: semaphoreColor(backendSemaphores.workability), soilMoisture: agroStatus?.metrics?.moisture ?? null }
    : { condition: 'unknown', message: t('weather.agro_panel.conditions.unknown'), color: 'gray', soilMoisture: null };
  const workabilitySource = agroStatus?.metrics?.workability_source ?? null;
  const irrigation = backendSemaphores
    ? { condition: backendSemaphores.irrigation as IrrigationCondition, message: semaphoreLabel('irrigation', backendSemaphores.irrigation), color: semaphoreColor(backendSemaphores.irrigation), balance: agroStatus?.metrics?.water_balance ?? 0 }
    : getIrrigationCondition();

  const getStatusIcon = (color: string) => {
    switch (color) {
      case 'green':
        return <CheckCircle2 className="w-6 h-6 text-nkz-success" />;
      case 'yellow':
        return <AlertCircle className="w-6 h-6 text-nkz-warning" />;
      case 'red':
        return <XCircle className="w-6 h-6 text-nkz-danger-strong" />;
      default:
        return <AlertCircle className="w-6 h-6 text-nkz-muted" />;
    }
  };

  const getStatusBgColor = (color: string) => {
    switch (color) {
      case 'green':
        return 'bg-nkz-success-soft border-nkz-success/30';
      case 'yellow':
        return 'bg-nkz-warning-soft border-nkz-warning/30';
      case 'red':
        return 'bg-nkz-danger-soft border-nkz-danger/30';
      default:
        return 'bg-nkz-bg-secondary border-nkz-border';
    }
  };

  // With nowhere to look, a list of places that could not be asked is a failure, not "choose one".
  const nowhere = !selectedMunicipalityCode && !selectedParcelId && !parcelId;
  const shownReading: WeatherReading = reading.kind === 'none' && nowhere && homeRetryWait
    ? { kind: 'failed', ...homeRetryWait } : reading;

  return (
    <div className="bg-nkz-surface rounded-2xl shadow-lg overflow-hidden">
      {/* Header */}
      <div className="bg-nkz-surface-sunken border-b border-nkz-border px-6 py-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <Sprout className="w-6 h-6 text-nkz-accent-strong" />
            <div>
              <h2 className="text-xl font-bold text-nkz-text-primary">{t('weather.agro_panel.title')}</h2>
              <p className="text-sm text-nkz-text-secondary">
                {selectedParcelName || selectedMunicipalityName || municipalityName || t('weather.agro_panel.select_municipality')}
              </p>
            </div>
          </div>
          <div className="flex gap-2">
            {/* Parcel selector */}
            <div className="relative">
              <Button
                onClick={() => setShowParcelSearch(!showParcelSearch)}
                className="px-3 py-2 bg-nkz-surface border border-nkz-border hover:bg-nkz-bg-secondary rounded-lg transition text-nkz-text-primary text-sm flex items-center gap-2"
              >
                <MapPin className="w-4 h-4" />
                {selectedParcelName ? selectedParcelName.substring(0, 20) : t('weather.agro_panel.select_parcel')}
              </Button>
              {showParcelSearch && parcelLoad === 'failed' && (
                <div role="alert" className="absolute right-0 mt-1 w-64 p-3 text-sm text-center bg-nkz-surface rounded-lg shadow-lg z-50 border border-nkz-border">
                  <p className="text-nkz-danger-strong mb-2">{t('weather.parcels_load_failed')}</p>
                  <Button variant="secondary" size="sm" onClick={() => reads.retry()}>{t('retry')}</Button>
                </div>
              )}
              {showParcelSearch && parcels.length > 0 && (
                <div className="absolute right-0 mt-1 w-64 max-h-64 overflow-y-auto bg-nkz-surface rounded-lg shadow-lg z-50 border border-nkz-border">
                  {parcels.map((p) => (
                    <Button
                      key={p.id}
                      onClick={() => {
                        setSelectedParcelId(p.id);
                        setSelectedParcelName(p.name);
                        reads.chooseParcel(p.id);
                        setShowParcelSearch(false);
                      }}
                      className={`w-full px-4 py-2 text-left text-sm hover:bg-nkz-success-soft transition flex items-center gap-2 border-b border-nkz-border last:border-b-0 ${
                        p.id === selectedParcelId ? 'bg-nkz-success-soft' : ''
                      }`}
                    >
                      <MapPin className="w-3 h-3 text-nkz-success flex-shrink-0" />
                      <span className="truncate">{p.name}</span>
                    </Button>
                  ))}
                </div>
              )}
            </div>
            {/* Municipality search toggle */}
            <Button
              onClick={() => setShowMunicipalitySearch(!showMunicipalitySearch)}
              className="px-3 py-2 bg-nkz-surface border border-nkz-border hover:bg-nkz-bg-secondary rounded-lg transition text-nkz-text-primary text-sm flex items-center gap-2"
              title={t('weather.agro_panel.search')}
            >
              <Search className="w-4 h-4" />
            </Button>
            <Button
              onClick={() => reads.refresh()}
              disabled={loading || shownReading.kind === 'failed' || (!selectedMunicipalityCode && !selectedParcelId)}
              className="px-3 py-2 bg-nkz-surface border border-nkz-border hover:bg-nkz-bg-secondary rounded-lg transition text-nkz-text-primary disabled:opacity-50"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            </Button>
          </div>
        </div>
      </div>

      {/* Municipality Search */}
      {showMunicipalitySearch && (
        <div className="p-4 bg-nkz-bg-secondary border-b">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-5 h-5 text-nkz-muted" />
            <Input
              type="text"
              value={searchTerm}
              onChange={(e: any) => setSearchTerm(e.target.value)}
              placeholder={t('weather.agro_panel.search_municipality_placeholder')}
              className="w-full pl-10 pr-4 py-2 border border-nkz-border rounded-lg bg-nkz-surface text-nkz-text-primary focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
            />
            {searchingMunicipalities && (
              <Loader2 className="absolute right-3 top-1/2 -translate-y-1/2 w-5 h-5 text-nkz-muted animate-spin" />
            )}
          </div>
          {municipalities.length > 0 ? (
            <div className="mt-2 max-h-64 overflow-y-auto border border-nkz-border rounded-lg bg-nkz-surface shadow-lg">
              {municipalities.map((municipality) => (
                <ListRow
                  key={municipality.code}
                  onClick={() => {
                    const code = municipality.code;
                    const name = municipality.name;
                    
                    // Update internal state
                    setSelectedMunicipalityCode(code);
                    setSelectedMunicipalityName(name);
                    
                    if (onMunicipalitySelect) {
                      onMunicipalitySelect(code, name);
                    }
                    
                    setShowMunicipalitySearch(false);
                    setSearchTerm('');
                    setMunicipalities([]);
                    
                    // Clear old data - loadWeatherData will be triggered by useEffect
                    setCurrentWeather(null);
                    setHistoricalWeather([]);
                  }}
                  className="px-4 py-2 hover:bg-nkz-success-soft border-b border-nkz-border last:border-b-0"
                  leading={<MapPin className="w-4 h-4 text-nkz-success" />}
                >
                  <span className="text-sm font-medium text-nkz-text-primary">
                    {municipality.fullName || municipality.name}
                  </span>
                </ListRow>
              ))}
            </div>
          ) : searchTerm.length >= 2 ? (
            <div className="mt-2 p-4 text-center text-nkz-muted">
              <p className="text-sm">{t('weather.agro_panel.no_municipalities_found')}</p>
            </div>
          ) : null}
        </div>
      )}

      {/* Content */}
      <div className="p-6">
        {error && (
          <div className="mb-4 p-4 bg-nkz-danger-soft border border-nkz-danger/30 rounded-lg flex items-start gap-3">
            <AlertCircle className="w-5 h-5 text-nkz-danger-strong flex-shrink-0 mt-0.5" />
            <div className="flex-1">
              <p className="text-nkz-danger-strong text-sm font-medium">{t('weather.agro_panel.error')}</p>
              <p className="text-nkz-danger-strong text-sm">{error}</p>
            </div>
          </div>
        )}

        {loading && !currentWeather ? (
          <div className="text-center py-12">
            <Loader2 className="w-8 h-8 animate-spin text-nkz-success mx-auto mb-4" />
            <p className="text-nkz-text-secondary">{t('weather.agro_panel.loading_agro_data')}</p>
          </div>
        ) : currentWeather ? (
          <>
          {isOldReading(currentWeather, Date.now()) && (
            <p role="status" className="mb-4 text-sm font-medium text-nkz-warning-strong">
              {t('weather.reading_from', { date: formatDate(currentWeather.observed_at, language, SHORT_DAY_TIME) })}
            </p>
          )}
          {historyWait && (
            <div role="status" className="mb-4 flex flex-wrap items-center gap-3 text-sm text-nkz-text-secondary">
              <span>{t('weather.history_unavailable')}</span>
              <RetryAfterButton size="sm" wait={historyWait} onRetry={() => reads.retry()} />
            </div>
          )}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {/* Panel A: Pulverización */}
            <div className={`rounded-xl p-5 border-2 ${getStatusBgColor(spraying.color)}`}>
              <div className="flex items-center justify-between mb-3">
                <div className="flex items-center gap-2">
                  <Wind className="w-5 h-5 text-nkz-text-secondary" />
                  <h3 className="font-semibold text-nkz-text-primary">{t('weather.agro_panel.spraying')}</h3>
                </div>
                {getStatusIcon(spraying.color)}
              </div>
              <p className="text-sm text-nkz-text-secondary mb-3">{spraying.message}</p>
              <div className="space-y-2 text-xs">
                <div className="flex justify-between">
                  <span className="text-nkz-text-secondary">{t('weather.agro_panel.wind')}</span>
                  <span className="font-medium text-nkz-text-primary">
                    {currentWeather.wind_speed_ms 
                      ? `${Math.round(currentWeather.wind_speed_ms * 3.6)} km/h`
                      : 'N/A'}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-nkz-text-secondary">{t('weather.agro_panel.delta_t')}</span>
                  <span className="font-medium text-nkz-text-primary">
                    {currentWeather.delta_t !== undefined 
                      ? `${currentWeather.delta_t.toFixed(1)}°C`
                      : 'N/A'}
                  </span>
                </div>
                {currentWeather.metadata?.precipitation_probability !== undefined && (
                  <div className="flex justify-between">
                    <span className="text-nkz-text-secondary">{t('weather.agro_panel.rain_prob')}</span>
                    <span className="font-medium text-nkz-text-primary">
                      {currentWeather.metadata.precipitation_probability}%
                    </span>
                  </div>
                )}
              </div>
            </div>

            {/* Panel B: Tempero */}
            <div className={`rounded-xl p-5 border-2 ${getStatusBgColor(workability.color)}`}>
              <div className="flex items-center justify-between mb-3">
                <div className="flex items-center gap-2">
                  <Droplets className="w-5 h-5 text-nkz-text-secondary" />
                  <h3 className="font-semibold text-nkz-text-primary">{t('weather.agro_panel.workability')}</h3>
                </div>
                {getStatusIcon(workability.color)}
              </div>
              <p className="text-sm text-nkz-text-secondary mb-3">{workability.message}</p>
              <div className="space-y-2 text-xs">
                <div className="flex justify-between">
                  <span className="text-nkz-text-secondary">{t('weather.agro_panel.soil_moisture')}</span>
                  <span className="font-medium text-nkz-text-primary">
                    {workability.soilMoisture !== null
                      ? `${workability.soilMoisture.toFixed(1)}%`
                      : 'N/A'}
                  </span>
                </div>
                {workabilitySource && (
                  <div className="flex items-center gap-1 mt-2" title={workabilitySource === 'regional_estimate' ? t('weather.agro_panel.regional_estimate_hint') : undefined}>
                    {workabilitySource === 'iot_sensor' ? (
                      <>
                        <CheckCircle2 className="w-3 h-3 text-nkz-success" />
                        <span className="text-xs text-nkz-text-secondary">{t('weather.agro_panel.real_sensor_data')}</span>
                      </>
                    ) : (
                      <>
                        <Cloud className="w-3 h-3 text-nkz-info" />
                        <span className="text-xs text-nkz-text-secondary">{t('weather.agro_panel.regional_estimate')}</span>
                      </>
                    )}
                  </div>
                )}
                {agroStatus?.soil?.texture_applied && agroStatus.soil.texture_class && (
                  <div className="flex items-center gap-1 mt-1">
                    <Database className="w-3 h-3 text-nkz-warning" />
                    <span className="text-xs text-nkz-muted">
                      {agroStatus.soil.texture_class}
                      {agroStatus.soil.source && ` · ${agroStatus.soil.source}`}
                    </span>
                  </div>
                )}
              </div>
            </div>

            {/* Panel C: Riego */}
            <div className={`rounded-xl p-5 border-2 ${getStatusBgColor(irrigation.color)}`}>
              <div className="flex items-center justify-between mb-3">
                <div className="flex items-center gap-2">
                  <Thermometer className="w-5 h-5 text-nkz-text-secondary" />
                  <h3 className="font-semibold text-nkz-text-primary">{t('weather.agro_panel.irrigation')}</h3>
                </div>
                {getStatusIcon(irrigation.color)}
              </div>
              <p className="text-sm text-nkz-text-secondary mb-3">{irrigation.message}</p>
              <div className="space-y-2 text-xs">
                <div className="flex justify-between">
                  <span className="text-nkz-text-secondary">{t('weather.agro_panel.balance_3_days')}</span>
                  <span className={`font-medium ${irrigation.balance < 0 ? 'text-nkz-danger-strong' : 'text-nkz-success-strong'}`}>
                    {irrigation.balance > 0 ? '+' : ''}{irrigation.balance.toFixed(1)} mm
                  </span>
                </div>
                <div className="text-xs text-nkz-muted mt-2">
                  {t('weather.agro_panel.precip_eto_accumulated')}
                </div>
              </div>
            </div>
          </div>
          </>
        ) : parcelLoad === 'failed' ? (
          <div role="alert" className="text-center py-12">
            <AlertCircle className="w-16 h-16 text-nkz-danger mx-auto mb-4" />
            <p className="text-nkz-text-secondary mb-4">{t('weather.parcels_load_failed')}</p>
            <Button variant="secondary" onClick={() => reads.retry()}>{t('retry')}</Button>
          </div>
        ) : shownReading.kind !== 'none' ? (
          <WeatherReadingNotice reading={shownReading} onRetry={() => reads.retry()} />
        ) : (
          <div className="text-center py-12">
            <Sprout className="w-16 h-16 text-nkz-muted mx-auto mb-4" />
            <p className="text-nkz-text-secondary mb-4">{t('weather.agro_panel.no_data_available')}</p>
            <Button
              onClick={() => setShowMunicipalitySearch(true)}
              className="px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition"
            >
              {t('weather.agro_panel.select_municipality_button')}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
};

