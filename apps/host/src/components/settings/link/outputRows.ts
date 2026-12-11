/**
 * What an installer chooses for each declared output of a sensor, and the rules that make a choice
 * sendable. Pure functions: the dialog and its outputs table only render and edit these rows.
 */
import type { LinkOutput } from '@/services/dataloggersApi';

/** One per output: published or not, the parameter it feeds, and its per-window statistics. */
export interface OutputRow {
  ticked: boolean;
  /** '' = none chosen. */
  sdmAttribute: string;
  /** At most one of mean, last, sum; no repeats. Order: base first, then min, max, stddev. */
  statistics: string[];
}

export type OutputRows = Record<string, OutputRow>;
/** `unit`: the unit text of record (what the logger must be configured with); older servers omit it. */
/** `defaultMedium`: the medium it is usually measured in, only a proposal; null = ask. */
export type Parameter = { sdmAttribute: string; unitCode: string | null; unit?: string | null; defaultMedium?: string | null };

/** Windows an installer can choose, in seconds; every one divides a day. */
export const WINDOW_SECONDS = [60, 120, 300, 600, 900, 1800, 3600] as const;
export const DEFAULT_WINDOW_SECONDS = 60;
/** At most one of these per output (the server refuses two). */
export const BASE_STATISTICS = ['mean', 'last', 'sum'] as const;
/** Independent extras. */
export const EXTRA_STATISTICS = ['min', 'max', 'stddev'] as const;
/** More outputs than this: the ones that cannot be placed collapse behind a button. */
export const COLLAPSE_AFTER = 8;

export function baseOf(statistics: string[]): string {
  return statistics.find((s) => (BASE_STATISTICS as readonly string[]).includes(s)) ?? 'none';
}

/** The base choice and the extras, in canonical order; a second base statistic is dropped. */
export function withStatistics(base: string, extras: string[]): string[] {
  return [...(base === 'none' ? [] : [base]), ...EXTRA_STATISTICS.filter((s) => extras.includes(s))];
}

export function normalizeStatistics(statistics: string[]): string[] {
  return withStatistics(baseOf(statistics), statistics);
}

/** Parameters used by ticked rows other than `exceptUid`. */
export function parametersInUse(rows: OutputRows, exceptUid?: string): Set<string> {
  const used = new Set<string>();
  for (const [uid, row] of Object.entries(rows)) {
    if (uid !== exceptUid && row.ticked && row.sdmAttribute) used.add(row.sdmAttribute);
  }
  return used;
}

/** An output can be published only when the platform sees no problem with it (a proposal alone never decides). */
export function isTickable(output: LinkOutput): boolean {
  return output.problem === null && !output.duplicateName && output.declared;
}

/** Prefill from the platform's proposals. A proposal ticks its row only when there is no problem; a parameter is offered once. */
export function rowsFromProposals(outputs: LinkOutput[], parameters: Parameter[]): OutputRows {
  const offered = new Set(parameters.map((p) => p.sdmAttribute));
  const used = new Set<string>();
  const rows: OutputRows = {};
  for (const o of outputs) {
    const attribute = o.proposal && offered.has(o.proposal.sdmAttribute) ? o.proposal.sdmAttribute : '';
    const free = attribute !== '' && !used.has(attribute);
    const ticked = free && isTickable(o);
    if (ticked) used.add(attribute);
    rows[o.outputUid] = {
      ticked,
      sdmAttribute: free ? attribute : '',
      statistics: normalizeStatistics(o.proposal?.statistics ?? []),
    };
  }
  return rows;
}

/** A ticked row needs a parameter the platform offers and at least one statistic. */
export function rowIsComplete(row: OutputRow, parameters: Parameter[]): boolean {
  return parameters.some((p) => p.sdmAttribute === row.sdmAttribute) && row.statistics.length > 0;
}

/** The body's `outputs`: exactly the ticked rows of publishable outputs, in the order the logger declared them. */
export function buildOutputs(outputs: LinkOutput[], rows: OutputRows, tickable: (o: LinkOutput) => boolean = isTickable) {
  return outputs.flatMap((o) => {
    const row = rows[o.outputUid];
    return row?.ticked && tickable(o)
      ? [{ outputUid: o.outputUid, sdmAttribute: row.sdmAttribute, statistics: row.statistics }]
      : [];
  });
}

/** True when at least one output is ticked and every ticked row is complete with a parameter of its own. */
export function outputsAreSendable(
  outputs: LinkOutput[],
  rows: OutputRows,
  parameters: Parameter[],
  tickable: (o: LinkOutput) => boolean = isTickable,
): boolean {
  const ticked = outputs.filter((o) => rows[o.outputUid]?.ticked && tickable(o));
  if (ticked.length === 0) return false;
  const seen = new Set<string>();
  for (const o of ticked) {
    const row = rows[o.outputUid];
    if (!rowIsComplete(row, parameters) || seen.has(row.sdmAttribute)) return false;
    seen.add(row.sdmAttribute);
  }
  return true;
}
