/** What still blocks Save in the placement dialog (final-review M5), as codes of `place.missing_item.*`. */
import type { LinkOutput } from '@/services/dataloggersApi';
import { undeclaredStillTicked } from './editRows';
import { hasBase, type OutputRows, type Parameter } from './outputRows';

export type MissingItem =
  | 'name'
  | 'location'
  | 'parcel'
  | 'medium'
  | 'output'
  | 'output_incomplete'
  | 'parameter_gone'
  | 'duplicate_parameter'
  | 'undeclared';

export interface MissingInput {
  editing: boolean;
  nameOk: boolean;
  hasPoint: boolean;
  hasParcels: boolean;
  mediumOk: boolean;
  outputs: LinkOutput[];
  rows: OutputRows;
  parameters: Parameter[];
  tickable: (o: LinkOutput) => boolean;
}

export function missingForSave(input: MissingInput): MissingItem[] {
  const { editing, outputs, rows, parameters, tickable } = input;
  const missing = new Set<MissingItem>();
  if (!editing) {
    if (!input.nameOk) missing.add('name');
    if (!input.hasPoint) missing.add('location');
    if (!input.hasParcels) missing.add('parcel');
    if (!input.mediumOk) missing.add('medium');
  }
  const ticked = outputs.filter((o) => rows[o.outputUid]?.ticked && tickable(o));
  if (ticked.length === 0) missing.add('output');
  const offered = new Set(parameters.map((p) => p.sdmAttribute));
  const used = new Set<string>();
  for (const o of ticked) {
    const row = rows[o.outputUid];
    if (row.sdmAttribute === '' || !hasBase(row.statistics)) missing.add('output_incomplete');
    else if (!offered.has(row.sdmAttribute)) missing.add('parameter_gone');
    else if (used.has(row.sdmAttribute)) missing.add('duplicate_parameter');
    used.add(row.sdmAttribute);
  }
  if (editing && undeclaredStillTicked(outputs, rows)) missing.add('undeclared');
  return [...missing];
}
