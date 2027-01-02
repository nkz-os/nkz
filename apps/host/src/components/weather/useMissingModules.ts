import { useModuleStatus } from '@/hooks/useModuleStatus';
import type { MissingModules } from './agroLights';

/** The modules the agronomic panel lives on, when they are known not to be active. */
export function useMissingModules(): MissingModules {
  return {
    weather: useModuleStatus('weather') === 'missing',
    soil: useModuleStatus('soil') === 'missing',
  };
}
