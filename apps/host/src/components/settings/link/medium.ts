/**
 * The medium a sensor measures (air, soil, plant...). The platform proposes it from the parameters chosen;
 * the installer sees it and can change it, and nothing is saved until it is complete. Pure functions.
 */
import { contextErrors, isMedium, type Medium, type ObservationContext } from '@/utils/observationContext';
import type { Parameter } from './outputRows';

/** `same`: the output measures the sensor's medium although the platform proposed another. */
export type OutputMedium = ObservationContext | 'same';

/** Only what the installer chose; everything else is proposed. */
export interface MediumChoice {
  sensor?: ObservationContext;
  outputs: Record<string, OutputMedium>;
}

export interface ResolvedMedium {
  /** Undefined: there is nothing to propose and the installer has to choose. */
  sensor?: ObservationContext;
  /** By parameter: only the outputs that measure another medium than the sensor's. */
  outputs: Record<string, ObservationContext>;
}

/** What the installer chose, completed with what the platform proposes for the chosen parameters. */
export function resolveMedium(attributes: string[], parameters: Parameter[], choice: MediumChoice): ResolvedMedium {
  const usual = new Map<string, Medium>();
  for (const { sdmAttribute, defaultMedium } of parameters) {
    if (isMedium(defaultMedium)) usual.set(sdmAttribute, defaultMedium);
  }
  const known = attributes.flatMap((a) => usual.get(a) ?? []);
  const main = known[0];
  // One parameter the platform knows nothing about is enough to ask instead of proposing.
  const proposed = main !== undefined && known.length === attributes.length ? { medium: main } : undefined;
  const outputs: Record<string, ObservationContext> = {};
  for (const attribute of attributes) {
    const chosen = choice.outputs[attribute];
    const medium = usual.get(attribute);
    if (chosen === 'same') continue;
    if (chosen) outputs[attribute] = chosen;
    else if (medium && medium !== main) outputs[attribute] = { medium };
  }
  return { sensor: choice.sensor ?? proposed, outputs };
}

export function mediumIsComplete({ sensor, outputs }: ResolvedMedium): boolean {
  return [sensor, ...Object.values(outputs)].every((context) => contextErrors(context).length === 0);
}

/** The body fields of a placement. */
export function mediumBody({ sensor, outputs }: ResolvedMedium) {
  return {
    observationContext: { ...sensor },
    channelOverrides: Object.fromEntries(
      Object.entries(outputs).map(([attribute, context]) => [attribute, { observationContext: { ...context } }]),
    ),
  };
}

const AIR: readonly string[] = ['ambientAir', 'ambientAirUnderStructure', 'enclosedAir'];
const kind = (medium: string) => (AIR.includes(medium) ? 'air' : medium);

/** A placed sensor's saved medium, as the status gives it. */
export interface SavedObservation {
  observationContext: Record<string, unknown>;
  channelOverrides: Record<string, { observationContext?: Record<string, unknown> }>;
}

export function savedMedium(saved: SavedObservation, attribute?: string): Medium | null {
  const own = attribute === undefined ? undefined : saved.channelOverrides[attribute]?.observationContext?.medium;
  const medium = own ?? saved.observationContext.medium;
  return isMedium(medium) ? medium : null;
}

/** Chosen parameters that are usually measured in another medium than the one saved for them. */
export function unusualMedia(saved: SavedObservation, attributes: string[], parameters: Parameter[]): string[] {
  return attributes.filter((attribute) => {
    const usual = parameters.find((p) => p.sdmAttribute === attribute)?.defaultMedium;
    const medium = savedMedium(saved, attribute);
    return isMedium(usual) && medium !== null && kind(usual) !== kind(medium);
  });
}
