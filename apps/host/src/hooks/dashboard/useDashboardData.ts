import { useState, useEffect, useCallback, useRef } from 'react';
import { useAuth } from '@/context/KeycloakAuthContext';
import api from '@/services/api';
import { logger } from '@/utils/logger';
import { isAccessAnswer } from '@/utils/requestFailure';
import type { Robot, Sensor, Parcel, TenantUsageSummary, AgriculturalMachine, LivestockAnimal, WeatherStation } from '@/types';

export interface ExpirationInfo {
  days_remaining: number | null;
  expires_at: string | null;
  plan: string | null;
}

/** One entry per request the dashboard makes. */
export type DashboardCall =
  | 'robots' | 'sensors' | 'parcels' | 'machines' | 'livestock'
  | 'weatherStations' | 'expiration' | 'usage';

const NONE_FAILED: Record<DashboardCall, boolean> = {
  robots: false, sensors: false, parcels: false, machines: false, livestock: false,
  weatherStations: false, expiration: false, usage: false,
};

export interface DashboardData {
  robots: Robot[];
  sensors: Sensor[];
  parcels: Parcel[];
  machines: AgriculturalMachine[];
  livestock: LivestockAnimal[];
  weatherStations: WeatherStation[];
  isLoading: boolean;
  expirationInfo: ExpirationInfo | null;
  tenantUsage: TenantUsageSummary | null;
  loadData: () => Promise<void>;
  /**
   * Requests whose last attempt failed or timed out (network error, timeout,
   * server error; a 401 or 403 is an answer, not a failure).
   */
  failed: Record<DashboardCall, boolean>;
  /**
   * Requests that have answered at least once. `failed` without `loaded` means
   * there is nothing to show: never a zero or an empty list. `failed` with
   * `loaded` means the data on screen is the last good answer.
   */
  loaded: Record<DashboardCall, boolean>;
  /** Repeats only the failed requests. */
  retryFailed: () => Promise<void>;
}

export function useDashboardData(): DashboardData {
  const { user, getToken } = useAuth();

  const [robots, setRobots] = useState<Robot[]>([]);
  const [sensors, setSensors] = useState<Sensor[]>([]);
  const [parcels, setParcels] = useState<Parcel[]>([]);
  const [machines, setMachines] = useState<AgriculturalMachine[]>([]);
  const [livestock, setLivestock] = useState<LivestockAnimal[]>([]);
  const [weatherStations, setWeatherStations] = useState<WeatherStation[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [expirationInfo, setExpirationInfo] = useState<ExpirationInfo | null>(null);
  const [tenantUsage, setTenantUsage] = useState<TenantUsageSummary | null>(null);
  const [failed, setFailed] = useState<Record<DashboardCall, boolean>>(NONE_FAILED);
  const failedRef = useRef(failed);
  failedRef.current = failed;
  const [loaded, setLoaded] = useState<Record<DashboardCall, boolean>>(NONE_FAILED);
  // Requests still pending, by call. The 8 s cap gives up waiting but the
  // request goes on until the client's own timeout: a retry or the next poll
  // reuses it instead of sending a second one to a server that is already slow.
  const inFlight = useRef<Partial<Record<DashboardCall, Promise<unknown>>>>({});

  // Throws on a failed request: null means "no plan window", not "could not ask".
  const loadExpirationInfo = useCallback(async (): Promise<ExpirationInfo | null> => {
    const token = getToken() || '';

    // Tenant-scoped endpoint: the server resolves the tenant from the JWT,
    // so this only ever returns the caller's own plan window (regular
    // users get 403 on the admin listing this used to read).
    const response = await api.get('/api/tenant/plan', {
      headers: {
        'Authorization': `Bearer ${token}`
      }
    });

    const plan = response.data;
    if (plan && plan.days_remaining !== null && plan.days_remaining !== undefined) {
      return {
        days_remaining: Math.floor(plan.days_remaining),
        expires_at: plan.expires_at,
        plan: plan.plan || 'basic'
      };
    }

    return null;
  }, [getToken]);

  const load = useCallback(async (only?: DashboardCall[]) => {
    logger.debug('[Dashboard] Starting load', only ?? 'all');
    setIsLoading(true);
    const startTime = Date.now();

    const withTimeout = <T,>(promise: Promise<T>, timeout: number, name: string): Promise<T> => {
      return Promise.race([
        promise.then(result => {
          logger.debug(`[Dashboard] ${name} loaded in ${Date.now() - startTime}ms`);
          return result;
        }),
        new Promise<T>((_, reject) =>
          setTimeout(() => {
            logger.warn(`[Dashboard] ${name} timed out after ${timeout}ms`);
            reject(new Error(`${name} timeout`));
          }, timeout)
        )
      ]);
    };
    const list = <T,>(set: (value: T[]) => void) => (value: unknown) => set(Array.isArray(value) ? value : []);

    const request = (key: DashboardCall): Promise<unknown> => {
      const pending = inFlight.current[key];
      if (pending) return pending;
      const started: Promise<unknown> = calls[key].run().finally(() => {
        if (inFlight.current[key] === started) delete inFlight.current[key];
      });
      inFlight.current[key] = started;
      return started;
    };

    const calls: Record<DashboardCall, { timeout: number; run: () => Promise<unknown>; apply: (value: any) => void }> = {
      robots: { timeout: 8000, run: () => api.listRobots(), apply: list(setRobots) },
      sensors: { timeout: 8000, run: () => api.listSensors(), apply: list(setSensors) },
      parcels: { timeout: 8000, run: () => api.listParcels(), apply: list(setParcels) },
      machines: { timeout: 8000, run: () => api.listMachines(), apply: list(setMachines) },
      livestock: { timeout: 8000, run: () => api.listLivestock(), apply: list(setLivestock) },
      weatherStations: { timeout: 8000, run: () => api.listWeatherStations(), apply: list(setWeatherStations) },
      expiration: { timeout: 12000, run: () => loadExpirationInfo(), apply: setExpirationInfo },
      usage: {
        timeout: 8000,
        run: () => api.getTenantUsage(),
        apply: (value) => setTenantUsage(value && value.usage ? value : null),
      },
    };

    const keys = only ?? (Object.keys(calls) as DashboardCall[]);
    try {
      const results = await Promise.allSettled(
        keys.map((key) => withTimeout(request(key), calls[key].timeout, key)),
      );
      logger.debug(`[Dashboard] Data loads completed in ${Date.now() - startTime}ms`);

      const outcome: Partial<Record<DashboardCall, boolean>> = {};
      const answered: Partial<Record<DashboardCall, boolean>> = {};
      results.forEach((result, index) => {
        const key = keys[index];
        if (result.status === 'fulfilled') {
          calls[key].apply(result.value);
          outcome[key] = false;
          answered[key] = true;
        } else if (isAccessAnswer(result.reason)) {
          // Not for this role, or a session matter: an answer, with no data in it.
          logger.debug(`[Dashboard] ${key} not available:`, result.reason);
          outcome[key] = false;
        } else {
          // Keep what was shown before: a failure is not an empty answer.
          logger.warn(`[Dashboard] Error loading ${key}:`, result.reason);
          outcome[key] = true;
        }
      });
      setFailed((previous) => ({ ...previous, ...outcome }));
      setLoaded((previous) => ({ ...previous, ...answered }));
    } finally {
      setIsLoading(false);
    }
  }, [loadExpirationInfo]);

  const loadData = useCallback(() => load(), [load]);

  const retryFailed = useCallback(() => {
    const keys = (Object.keys(failedRef.current) as DashboardCall[]).filter((key) => failedRef.current[key]);
    return keys.length > 0 ? load(keys) : Promise.resolve();
  }, [load]);

  useEffect(() => {
    if (user) {
      logger.debug('[Dashboard] User authenticated, loading data');
      loadData();
      // Poll every 120s (was 30s) to reduce API load: 8 calls × 30/hour → 8 calls × 15/hour
      const interval = setInterval(loadData, 120000);
      return () => clearInterval(interval);
    } else {
      logger.debug('[Dashboard] User not authenticated yet, waiting...');
      setIsLoading(false);
    }
  }, [loadData, user]);

  return {
    robots,
    sensors,
    parcels,
    machines,
    livestock,
    weatherStations,
    isLoading,
    expirationInfo,
    tenantUsage,
    loadData,
    failed,
    loaded,
    retryFailed,
  };
}
