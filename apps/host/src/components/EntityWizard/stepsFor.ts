import { STEP_CONFIGS } from './types';
import type { MacroCategory, StepConfig } from './types';

/**
 * The steps of the wizard for one type.
 * - The datalogger step belongs to Device only; other sensor types keep their flow.
 * - A parcel is drawn as its outline, so it has no icon or 3D model to choose.
 */
export function stepsFor(macroCategory: MacroCategory, entityType: string | null): StepConfig[] {
  return STEP_CONFIGS[macroCategory].filter((step) => {
    if (step.id === 'datalogger') return entityType === 'Device';
    if (step.id === 'visualization') return entityType !== 'AgriParcel';
    return true;
  });
}
