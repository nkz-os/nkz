/** Edit mode of the placement dialog (rulings R50, R52): what each row starts with and which rows can be ticked. */
import type { LinkOutput } from '@/services/dataloggersApi';
import {
  DEFAULT_WINDOW_SECONDS, isTickable, normalizeStatistics, WINDOW_SECONDS, type OutputRows, type Parameter,
} from './outputRows';

/**
 * Prefill from what the platform publishes now: an assigned output is ticked with its parameter and statistics;
 * the others start unticked with their proposal (a parameter is offered once, assigned rows first).
 */
export function rowsFromAssigned(outputs: LinkOutput[], parameters: Parameter[]): OutputRows {
  const offered = new Set(parameters.map((p) => p.sdmAttribute));
  const used = new Set(outputs.flatMap((o) => (o.assigned ? [o.assigned.sdmAttribute] : [])));
  const rows: OutputRows = {};
  for (const o of outputs) {
    if (o.assigned) {
      rows[o.outputUid] = {
        ticked: true,
        sdmAttribute: o.assigned.sdmAttribute,
        statistics: normalizeStatistics(o.assigned.statistics),
      };
      continue;
    }
    const attribute = o.proposal && offered.has(o.proposal.sdmAttribute) ? o.proposal.sdmAttribute : '';
    const free = attribute !== '' && !used.has(attribute);
    if (free) used.add(attribute);
    rows[o.outputUid] = {
      ticked: false,
      sdmAttribute: free ? attribute : '',
      statistics: normalizeStatistics(o.proposal?.statistics ?? []),
    };
  }
  return rows;
}

/**
 * A new row follows the place rules. A row that is already published stays editable even when it now has a
 * problem (the installer may want to move or untick it), unless the logger no longer declares it.
 */
export function canTickInEdit(output: LinkOutput): boolean {
  return output.declared && (output.assigned !== null || isTickable(output));
}

/** An output the logger no longer declares cannot be sent: while one is still ticked Save waits. */
export function undeclaredStillTicked(outputs: LinkOutput[], rows: OutputRows): boolean {
  return outputs.some((o) => !o.declared && rows[o.outputUid]?.ticked === true);
}

/** The selector's value for a sensor's saved window; anything the selector cannot show falls back to the default. */
export function windowForEdit(windowSeconds: number | null): { seconds: number; known: boolean } {
  const known = windowSeconds !== null && (WINDOW_SECONDS as readonly number[]).includes(windowSeconds);
  return { seconds: known ? windowSeconds : DEFAULT_WINDOW_SECONDS, known };
}
