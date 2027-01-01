import { STEP_CONFIGS } from './types';
import type { MacroCategory, StepConfig } from './types';

/**
 * The steps of the wizard for one type.
 * - The datalogger step belongs to Device only; other sensor types keep their flow.
 * - A parcel is drawn as its outline, so it has no icon or 3D model to choose.
 * - A parcel is pointed at before it is described: its outline comes before its data.
 */
export function stepsFor(macroCategory: MacroCategory, entityType: string | null): StepConfig[] {
  const steps = STEP_CONFIGS[macroCategory].filter((step) => {
    if (step.id === 'datalogger') return entityType === 'Device';
    if (step.id === 'visualization') return entityType !== 'AgriParcel';
    return true;
  });
  if (entityType !== 'AgriParcel') return steps;
  const data = steps.findIndex((step) => step.id === 'geo-config');
  const outline = steps.findIndex((step) => step.id === 'geometry');
  if (data === -1 || outline === -1 || outline < data) return steps;
  const reordered = [...steps];
  [reordered[data], reordered[outline]] = [reordered[outline], reordered[data]];
  return reordered;
}
