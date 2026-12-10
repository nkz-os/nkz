/** What the placement dialog does with a failed Save (rulings R45). Decided on status + error + step, never on message text. */
import { apiErrorBody } from '@/services/dataloggersApi';
import { LINK_KEY } from './linkText';

const PLACE = `${LINK_KEY}.place`;

export type PlaceFailure =
  /** The sensor is placed or the status has moved on: close, refresh, optionally say so. */
  | { kind: 'close'; toast: { level: 'info' | 'warning'; key: string } }
  /** Stay open and show a message (a locale key, followed by the server text when it is the generic one). */
  | { kind: 'stay'; messageKey: string; detail?: string }
  /** Stay open and mark one row. */
  | { kind: 'row'; outputUid: string; problem: string };

export function classifyPlaceFailure(err: unknown, serverText: string): PlaceFailure {
  const { status, error, step, outputUid, problem } = apiErrorBody(err);
  if (status === 409 && error === 'placed_with_earlier_values') {
    return { kind: 'close', toast: { level: 'info', key: `${PLACE}.toast.earlier_values` } };
  }
  if (status === 409 && error === 'sensor_not_placeable') {
    return { kind: 'close', toast: { level: 'info', key: `${PLACE}.toast.not_placeable` } };
  }
  // The placement stands; the panel's stale line offers the retry. Never repeat the placement.
  if (status !== null && status >= 500 && step === 'routing') {
    return { kind: 'close', toast: { level: 'warning', key: `${PLACE}.toast.routing` } };
  }
  if (status === 409 && error === 'placement_in_progress') return { kind: 'stay', messageKey: `${PLACE}.error.in_progress` };
  if (status === 409 && error === 'link_not_active') return { kind: 'stay', messageKey: `${PLACE}.error.link_not_active` };
  if (status === 422 && error === 'output_invalid' && outputUid && problem) return { kind: 'row', outputUid, problem };
  return { kind: 'stay', messageKey: `${PLACE}.error.generic`, detail: serverText || undefined };
}
