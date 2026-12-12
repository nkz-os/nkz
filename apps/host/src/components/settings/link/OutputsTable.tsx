import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Checkbox, Select } from '@nekazari/ui-kit';
import type { LinkOutput } from '@/services/dataloggersApi';
import { ASSIGNED_PROBLEMS, enumKey, LINK_KEY, PLACE_PROBLEMS } from './linkText';
import {
  COLLAPSE_AFTER, hasBase, isTickable, parametersInUse, withParameter, type OutputRow, type OutputRows, type Parameter,
} from './outputRows';
import { StatisticsControl } from './StatisticsControl';
import { unitMismatchText } from './unitMismatch';

export interface OutputsTableProps {
  outputs: LinkOutput[];
  /** The only parameters an output can feed. */
  parameters: Parameter[];
  rows: OutputRows;
  onRowChange: (outputUid: string, patch: Partial<OutputRow>) => void;
  /** Server-reported problem codes by output (a 422 `output_invalid`). */
  rowProblems: Record<string, string>;
  /** Which outputs can be ticked from scratch (default: the place rules; edit mode also keeps published ones). */
  tickable?: (output: LinkOutput) => boolean;
  disabled?: boolean;
}


/** One row per declared output: publish, declared unit, parameter and statistics. */
export function OutputsTable({
  outputs, parameters, rows, onRowChange, rowProblems, tickable: canTick = isTickable, disabled,
}: OutputsTableProps) {
  const { t } = useTranslation();
  const [showAll, setShowAll] = useState(false);
  // An output with no proposal that cannot be ticked is never published; with more than COLLAPSE_AFTER outputs
  // those fold away (a published output always stays visible).
  const isFoldable = (o: LinkOutput) => !canTick(o) && o.proposal === null && o.assigned === null;
  const folded = outputs.length > COLLAPSE_AFTER ? outputs.filter(isFoldable) : [];
  const shown = showAll ? outputs : outputs.filter((o) => !folded.includes(o));

  return (
    <div className="space-y-2" data-testid="place-outputs">
      {shown.map((o) => {
        const row = rows[o.outputUid];
        const tickable = canTick(o);
        const reason = o.problem ?? (o.duplicateName ? 'duplicate_name' : o.declared ? null : 'undeclared');
        const serverProblem = rowProblems[o.outputUid];
        const used = parametersInUse(rows, o.outputUid);
        const frozen = disabled || !row.ticked || !tickable;
        const unitProblem = reason === 'unit_unknown' || reason === 'unit_mismatch';
        // The parameter a status-derived mismatch is about (computed by the server against the proposal or the assignment).
        // A refusal of a save is about the parameter chosen on the row, passed explicitly below.
        const mismatchParameter = o.proposal?.sdmAttribute ?? o.assigned?.sdmAttribute ?? row.sdmAttribute;
        const problemText = (
          family: 'place.problem' | 'assigned_problem',
          code: string,
          known: readonly string[],
          parameter: string = mismatchParameter,
        ) => {
          if (code === 'unit_mismatch') {
            const { key, params } = unitMismatchText(family, parameter, o.unit, parameters);
            return t(key, params);
          }
          return t(enumKey(family, code, known));
        };
        return (
          <div
            key={o.outputUid}
            data-testid={`output-row-${o.outputUid}`}
            className="border border-nkz-border rounded-lg px-3 py-2 space-y-2"
          >
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <Checkbox
                id={`publish-${o.outputUid}`}
                checked={row.ticked}
                disabled={disabled || (!tickable && !row.ticked)}
                onChange={(on) =>
                  onRowChange(o.outputUid, { ticked: on, ...(on && used.has(row.sdmAttribute) ? { sdmAttribute: '' } : {}) })
                }
                label={o.name}
              />
              <span className="text-xs text-nkz-text-muted">{o.unit ?? t(`${LINK_KEY}.place.unit_none`)}</span>
            </div>
            {reason && (
              <p className="text-sm text-nkz-warning-strong">
                {problemText('place.problem', reason, PLACE_PROBLEMS)}
                {reason === 'unit_unknown' && ` ${t(`${LINK_KEY}.place.fix_in_datalogger`)}`}
              </p>
            )}
            {o.assignedProblem && (
              <p className="text-sm text-nkz-warning-strong">
                {problemText('assigned_problem', o.assignedProblem, ASSIGNED_PROBLEMS)}
              </p>
            )}
            {(unitProblem || o.assignedProblem !== null) && o.assigned !== null && row.ticked && (
              <p className="text-sm text-nkz-warning-strong">{t(`${LINK_KEY}.edit.fix_before_save`)}</p>
            )}
            {!o.declared && row.ticked && (
              <p className="text-sm text-nkz-warning-strong">{t(`${LINK_KEY}.edit.undeclared_untick`)}</p>
            )}
            {row.ticked && o.assigned !== null && row.sdmAttribute !== '' && !parameters.some((p) => p.sdmAttribute === row.sdmAttribute) && (
              <p className="text-sm text-nkz-warning-strong">{t(`${LINK_KEY}.edit.parameter_gone`)}</p>
            )}
            {serverProblem && (
              <p role="alert" className="text-sm text-nkz-danger-strong">
                {problemText('place.problem', serverProblem, PLACE_PROBLEMS, row.sdmAttribute || mismatchParameter)}
              </p>
            )}
            {(tickable || row.sdmAttribute !== '') && (
              <div className="flex flex-wrap items-center gap-3">
                <div data-testid={`param-${o.outputUid}`} className="w-56">
                  <Select
                    size="sm"
                    value={row.sdmAttribute}
                    placeholder={t(`${LINK_KEY}.place.parameter_placeholder`)}
                    disabled={frozen}
                    onValueChange={(value) => onRowChange(o.outputUid, withParameter(o, row, parameters, value))}
                    options={parameters.map((p) => ({
                      value: p.sdmAttribute,
                      label: p.sdmAttribute,
                      disabled: used.has(p.sdmAttribute),
                    }))}
                  />
                </div>
                <StatisticsControl
                  idPrefix={`stat-${o.outputUid}`}
                  statistics={row.statistics}
                  disabled={frozen}
                  onChange={(statistics) => onRowChange(o.outputUid, { statistics })}
                />
                {row.ticked && !hasBase(row.statistics) && (
                  <span className="text-xs text-nkz-danger-strong">{t(`${LINK_KEY}.place.stats_needed`)}</span>
                )}
              </div>
            )}
          </div>
        );
      })}
      {folded.length > 0 && (
        <Button type="button" variant="ghost" size="sm" onClick={() => setShowAll((v) => !v)}>
          {showAll ? t(`${LINK_KEY}.place.fewer`) : t(`${LINK_KEY}.place.more`, { count: folded.length })}
        </Button>
      )}
    </div>
  );
}
