import { useModules } from '@/context/ModuleContext';

/** `unavailable`: it could not be told. Never to be shown as "not active". */
export type ModuleStatus = 'loading' | 'installed' | 'missing' | 'unavailable';

/** Whether the user's organisation has a module active, from the list the portal already holds. */
export function useModuleStatus(moduleId: string): ModuleStatus {
  const { modules, modulesReady, modulesUnknown, incompatibleModules } = useModules();
  if (!modulesReady) return 'loading';
  if (modules.some((module) => module.id === moduleId)) return 'installed';
  // Active, but this portal cannot run its version: activating it again would not help.
  if (modulesUnknown || incompatibleModules.has(moduleId)) return 'unavailable';
  return 'missing';
}
