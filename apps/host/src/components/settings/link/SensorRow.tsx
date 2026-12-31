import { useTranslation } from 'react-i18next';
import { Button } from '@nekazari/ui-kit';
import type { LinkSensor } from '@/services/dataloggersApi';
import { relativeTime } from './relativeTime';
import { ASSIGNED_PROBLEMS, enumKey, LINK_KEY } from './linkText';
import type { Parameter } from './outputRows';
import { unitMismatchText } from './unitMismatch';

export interface SensorRowProps {
  sensor: LinkSensor;
  /** `new`: not connected yet; `connected`: has a device. */
  list: 'new' | 'connected';
  /** False while the logger is not paired: the row is read-only. */
  canAct: boolean;
  busy: boolean;
  /** The broker could not describe the legacy sensors: their published count is unknown. */
  assignedUnavailable: boolean;
  /** Place is shown but cannot be used (the platform does not configure the logger yet). */
  placeDisabled: boolean;
  onPlace: (sensor: LinkSensor) => void;
  onEdit: (sensor: LinkSensor) => void;
  onRetryUpdate: (sensor: LinkSensor) => void;
  /** Set when the sensor can be given a profile of its own (it still uses a shared one). */
  onAdopt?: (sensor: LinkSensor) => void;
  /** Set when a conversion of this sensor is half done: finishes it. */
  onCompleteAdopt?: (sensor: LinkSensor) => void;
  /** Why the last conversion of this sensor did not happen; shown until the next attempt. */
  adoptProblem?: string;
  /** The parameters the status offers: the unit a mismatch expects is read from them. */
  parameters?: Parameter[];
}

const BADGE = 'text-xs px-2 py-0.5 rounded-full';
const NEUTRAL = `${BADGE} bg-nkz-surface-sunken text-nkz-text-secondary`;
const WARNING = `${BADGE} bg-nkz-warning-soft text-nkz-warning-strong`;

/** One sensor of the link: name, counts, badges and the actions its state allows. */
export function SensorRow({
  sensor, list, canAct, busy, assignedUnavailable, placeDisabled, onPlace, onEdit, onRetryUpdate, onAdopt, onCompleteAdopt, adoptProblem, parameters = [],
}: SensorRowProps) {
  const { t, i18n } = useTranslation();
  const published = sensor.outputs.filter((o) => o.assigned !== null).length;
  const countUnknown = assignedUnavailable && !sensor.outputsEditable;
  const problems = sensor.outputs.filter((o) => o.assignedProblem !== null);

  // The retry resends every assigned output: one the logger no longer declares makes the server refuse it.
  const unrepeatable = sensor.outputs.some((o) => o.assigned !== null && !o.declared);
  const problemText = (o: LinkSensor['outputs'][number]): string => {
    if (o.assignedProblem === 'unit_mismatch') {
      const { key, params } = unitMismatchText('assigned_problem', o.assigned?.sdmAttribute ?? '', o.unit, parameters);
      return t(key, params);
    }
    return t(enumKey('assigned_problem', o.assignedProblem, ASSIGNED_PROBLEMS));
  };

  return (
    <li data-testid={`link-sensor-${sensor.sensorUid}`} className="border border-nkz-border rounded-lg px-3 py-2 space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-nkz-text-primary">{sensor.name}</span>
        <span className="text-xs text-nkz-text-muted">
          {list === 'new'
            ? t(`${LINK_KEY}.output_count`, { count: sensor.outputs.length })
            : countUnknown
              ? t(`${LINK_KEY}.assigned_unknown`)
              : t(`${LINK_KEY}.published_count`, { count: published })}
        </span>
        {sensor.readOnly && <span className={NEUTRAL}>{t(`${LINK_KEY}.badge.read_only`)}</span>}
        {!sensor.declared && <span className={WARNING}>{t(`${LINK_KEY}.badge.not_declared`)}</span>}
        {!sensor.active && <span className={WARNING}>{t(`${LINK_KEY}.badge.disabled`)}</span>}
        {sensor.resumedAt && (
          <span className={NEUTRAL}>
            {t(`${LINK_KEY}.badge.resumed`, { time: relativeTime(sensor.resumedAt, i18n?.language) ?? sensor.resumedAt })}
          </span>
        )}
        {canAct && (
          <span className="ml-auto flex gap-2">
            {list === 'new' && sensor.declared && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={busy || placeDisabled}
                onClick={() => onPlace(sensor)}
              >
                {sensor.state === 'incomplete' ? t(`${LINK_KEY}.place.finish`) : t(`${LINK_KEY}.place.action`)}
              </Button>
            )}
            {list === 'connected' && sensor.outputsEditable && !sensor.adoptPending && (
              <Button type="button" variant="secondary" size="sm" disabled={busy} onClick={() => onEdit(sensor)}>
                {t(`${LINK_KEY}.edit.action`)}
              </Button>
            )}
            {list === 'connected' && onAdopt && (
              <Button type="button" variant="secondary" size="sm" disabled={busy} onClick={() => onAdopt(sensor)}>
                {t(`${LINK_KEY}.adopt.action`)}
              </Button>
            )}
          </span>
        )}
      </div>
      {list === 'new' && !sensor.declared && (
        <p className="text-sm text-nkz-text-secondary">{t(`${LINK_KEY}.sensor.undeclared_unplaced_hint`)}</p>
      )}
      {problems.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {problems.map((o) => (
            <span key={o.outputUid} className={WARNING}>
              {t(`${LINK_KEY}.assigned_problem.item`, {
                name: o.name,
                problem: problemText(o),
              })}
            </span>
          ))}
        </div>
      )}
      {adoptProblem && <p role="alert" className="text-sm text-nkz-warning-strong">{adoptProblem}</p>}
      {sensor.adoptPending && (
        <div className="flex flex-wrap items-center gap-2 text-sm text-nkz-warning-strong">
          <span>{t(`${LINK_KEY}.adopt.pending_note`)}</span>
          {canAct && onCompleteAdopt && (
            <Button type="button" variant="secondary" size="sm" disabled={busy} onClick={() => onCompleteAdopt(sensor)}>
              {t(`${LINK_KEY}.adopt.complete`)}
            </Button>
          )}
        </div>
      )}
      {/* A half-done conversion is not an outputs change: resending the outputs would break it. */}
      {sensor.deviceUpdatePending && !sensor.adoptPending && (
        <div className="flex flex-wrap items-center gap-2 text-sm text-nkz-warning-strong">
          <span>{t(`${LINK_KEY}.device_update_pending`)}</span>
          {sensor.outputsEditable ? (
            unrepeatable ? (
              <span>{t(`${LINK_KEY}.device_update_cannot_repeat`)}</span>
            ) : (
              canAct && (
                <Button type="button" variant="secondary" size="sm" disabled={busy} onClick={() => onRetryUpdate(sensor)}>
                  {t(`${LINK_KEY}.retry`)}
                </Button>
              )
            )
          ) : (
            <span>{t(`${LINK_KEY}.device_update_pending_legacy`)}</span>
          )}
        </div>
      )}
    </li>
  );
}
