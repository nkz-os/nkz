/**
 * What the placement dialog does with a failed Save: rulings R45 (place), R51 (edit) and R47 (the sensor or the
 * logger moved on, both modes). Decided on status + error + step, never on message text.
 */
import { apiErrorBody } from '@/services/dataloggersApi';
import { LINK_KEY } from './linkText';

const PLACE = `${LINK_KEY}.place`;
const EDIT = `${LINK_KEY}.edit`;

export type PlaceMode = 'place' | 'edit';

export type PlaceFailure =
  /** The sensor is placed or the status has moved on: close, refresh, optionally say so. */
  | { kind: 'close'; toast: { level: 'info' | 'warning'; key: string } }
  /** Stay open and show a message (a locale key, followed by the server text when it is the generic one). */
  | { kind: 'stay'; messageKey: string; detail?: string }
  /** Stay open and mark one row. */
  | { kind: 'row'; outputUid: string; problem: string };

const close = (level: 'info' | 'warning', key: string): PlaceFailure => ({ kind: 'close', toast: { level, key } });

export function classifyPlaceFailure(err: unknown, serverText: string, mode: PlaceMode = 'place'): PlaceFailure {
  const { status, error, step, outputUid, problem } = apiErrorBody(err);

  // The sensor or the logger is no longer what the dialog was opened on (both modes).
  if (status === 404 && error === 'Sensor not found') return close('warning', `${PLACE}.toast.gone`);
  if (status === 404 && error === 'Datalogger not found') return close('warning', `${PLACE}.toast.datalogger_gone`);
  if (status === 409 && step === 'link') return close('warning', `${PLACE}.toast.link_changed`);
  if (status === 409 && error === 'Datalogger is revoked') return close('warning', `${PLACE}.toast.revoked`);

  if (mode === 'place') {
    if (status === 409 && error === 'placed_with_earlier_values') return close('info', `${PLACE}.toast.earlier_values`);
    if (status === 422 && error === 'medium_required') return { kind: 'stay', messageKey: `${PLACE}.error.medium_required` };
    if (status === 409 && error === 'sensor_not_placeable') return close('info', `${PLACE}.toast.not_placeable`);
  } else {
    // The profile is saved; the panel's pending line offers the retry (R34).
    if (status === 502 && step === 'device_update') return close('warning', `${PLACE}.device_update_unconfirmed`);
    if (status === 409 && error === 'sensor_not_connected') return close('info', `${EDIT}.toast.not_connected`);
    if (status === 409 && error === 'instance_profile_missing') return close('info', `${EDIT}.toast.profile_missing`);
    // A conversion to its own profile is half done: nothing was written; the panel offers to complete it.
    if (status === 409 && error === 'adopt_pending') return close('warning', 'dataloggers.link.adopt.error.adopt_pending');
  }
  // The change stands; the panel's stale line offers the retry. Never repeat a placement.
  if (status !== null && status >= 500 && step === 'routing') {
    return close('warning', `${mode === 'edit' ? EDIT : PLACE}.toast.routing`);
  }

  if (status === 409 && error === 'placement_in_progress') return { kind: 'stay', messageKey: `${PLACE}.error.in_progress` };
  if (status === 409 && error === 'link_not_active') return { kind: 'stay', messageKey: `${PLACE}.error.link_not_active` };
  if (status === 422 && error === 'output_invalid' && outputUid && problem) return { kind: 'row', outputUid, problem };
  return { kind: 'stay', messageKey: `${mode === 'edit' ? EDIT : PLACE}.error.generic`, detail: serverText || undefined };
}
