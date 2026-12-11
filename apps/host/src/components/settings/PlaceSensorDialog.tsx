/**
 * Place a sensor a datalogger declared (`mode="place"`): platform name, location, parcels, the window and, for
 * each output, the platform parameter it feeds and its statistics. Saving creates the sensor's device.
 * `mode="edit"` changes the outputs of a sensor already placed: only the window and the outputs, prefilled from
 * what the platform publishes now; saving replaces the assignment.
 *
 * Nothing here asks for or shows a topic, a key or a password. Units are shown as the logger declared them;
 * a unit problem is fixed in the datalogger.
 */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import type { Point } from 'geojson';
import { Button } from '@nekazari/ui-kit';
import { useToastContext } from '@/context/ToastContext';
import type { ParentEntity } from '@/components/EntityWizard/ParentEntitySelector';
import { apiErrorMessage, changeSensorOutputs, placeSensor, type LinkSensor } from '@/services/dataloggersApi';
import { deviceLinks } from '@/utils/parcelLinks';
import { canTickInEdit, rowsFromAssigned, undeclaredStillTicked, windowForEdit } from './link/editRows';
import { LinkAlert } from './link/LinkAlert';
import { LINK_KEY } from './link/linkText';
import { mediumBody, mediumIsComplete, resolveMedium, type MediumChoice } from './link/medium';
import { MediumFields } from './link/MediumFields';
import { SavedMediumNote } from './link/SavedMediumNote';
import { missingForSave } from './link/missingForSave';
import { OutputsTable } from './link/OutputsTable';
import {
  buildOutputs, isTickable, outputsAreSendable, rowsFromProposals,
  type OutputRow, type OutputRows, type Parameter,
} from './link/outputRows';
import { classifyPlaceFailure } from './link/placeOutcome';
import { FIELD_LABEL, NAME_MAX, PlaceDetailsFields } from './link/PlaceDetailsFields';
import { WindowSelect } from './link/WindowSelect';

export interface PlaceSensorDialogProps {
  dataloggerId: string;
  sensor: LinkSensor;
  /** The parameters the platform offers for this datalogger (`status.parameters`). */
  parameters: Parameter[];
  /** `place`: a sensor that is not placed yet. `edit`: the outputs of a placed sensor. */
  mode: 'place' | 'edit';
  onClose: () => void;
  /**
   * The status has changed (or may have): the caller reads it again. Called before `onClose` after a save.
   * `needsRotation`: the platform did not know the logger's MQTT account (a placement only).
   */
  onSaved: (result: { needsRotation: boolean }) => void;
}

const KEY = `${LINK_KEY}.place`;
const EDIT = `${LINK_KEY}.edit`;

export function PlaceSensorDialog({ dataloggerId, sensor, parameters, mode, onClose, onSaved }: PlaceSensorDialogProps) {
  const { t } = useTranslation();
  const toast = useToastContext();
  const editing = mode === 'edit';
  const tickable = editing ? canTickInEdit : isTickable;
  const initialWindow = windowForEdit(editing ? sensor.windowSeconds : null);
  const [name, setName] = useState(sensor.name);
  const [point, setPoint] = useState<Point | null>(null);
  const [parcels, setParcels] = useState<ParentEntity[]>([]);
  const [windowSeconds, setWindowSeconds] = useState(initialWindow.seconds);
  const [rows, setRows] = useState<OutputRows>(() =>
    editing ? rowsFromAssigned(sensor.outputs, parameters) : rowsFromProposals(sensor.outputs, parameters),
  );
  const [mediumChoice, setMediumChoice] = useState<MediumChoice>({ outputs: {} });
  const [rowProblems, setRowProblems] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const trimmed = name.trim();
  const nameOk = trimmed.length >= 1 && trimmed.length <= NAME_MAX;
  const outputsOk =
    parameters.length > 0 &&
    outputsAreSendable(sensor.outputs, rows, parameters, tickable) &&
    !(editing && undeclaredStillTicked(sensor.outputs, rows));
  const attributes = buildOutputs(sensor.outputs, rows, tickable).map((o) => o.sdmAttribute).filter(Boolean);
  const medium = resolveMedium(attributes, parameters, mediumChoice);
  const mediumOk = mediumIsComplete(medium);
  const canSave = !busy && outputsOk && (editing || (nameOk && point !== null && parcels.length > 0 && mediumOk));
  const missing = canSave || busy
    ? []
    : missingForSave({
        editing, nameOk, hasPoint: point !== null, hasParcels: parcels.length > 0, mediumOk,
        outputs: sensor.outputs, rows, parameters, tickable,
      });
  const nothingTicked = editing && !Object.values(rows).some((r) => r.ticked);

  const onRowChange = (uid: string, patch: Partial<OutputRow>) => {
    setRows((r) => ({ ...r, [uid]: { ...r[uid], ...patch } }));
    setRowProblems(({ [uid]: _cleared, ...rest }) => rest);
  };

  const finish = (toasts: Array<{ level: 'success' | 'info' | 'warning'; text: string }>, needsRotation = false) => {
    toasts.forEach(({ level, text }) => toast[level](text, level === 'warning' ? 20_000 : undefined));
    onSaved({ needsRotation });
    onClose();
  };

  const send = () => {
    const outputs = buildOutputs(sensor.outputs, rows, tickable);
    if (editing) return changeSensorOutputs(dataloggerId, sensor.sensorUid, { windowSeconds, outputs });
    if (point === null) throw new Error('location missing');
    return placeSensor(dataloggerId, sensor.sensorUid, {
      name: trimmed,
      location: { lat: point.coordinates[1], lon: point.coordinates[0] },
      controlledAsset: deviceLinks(null, parcels.map((p) => p.id)),
      windowSeconds,
      outputs,
      ...mediumBody(medium),
    });
  };

  const onSave = async () => {
    if (!canSave) return;
    setBusy(true);
    setError(null);
    try {
      const answer = (await send()) as { resumed?: boolean; needs_rotation?: boolean };
      if (!mounted.current) return;
      finish(
        [
          // One message per outcome: a resumed placement says only that the earlier attempt was finished.
          answer.resumed
            ? { level: 'success' as const, text: t(`${KEY}.toast.resumed`) }
            : { level: 'success' as const, text: t(editing ? `${EDIT}.toast.saved` : `${KEY}.toast.placed`) },
          ...(answer.needs_rotation ? [{ level: 'warning' as const, text: t(`${KEY}.needs_rotation`) }] : []),
        ],
        answer.needs_rotation === true,
      );
    } catch (err) {
      if (!mounted.current) return;
      const failure = classifyPlaceFailure(err, apiErrorMessage(err, ''), mode);
      if (failure.kind === 'close') finish([{ level: failure.toast.level, text: t(failure.toast.key) }]);
      else if (failure.kind === 'row') setRowProblems((p) => ({ ...p, [failure.outputUid]: failure.problem }));
      else setError(failure.detail ? `${t(failure.messageKey)} (${failure.detail})` : t(failure.messageKey));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  const title = t(editing ? `${EDIT}.title` : `${KEY}.title`);
  return (
    <div className="fixed inset-0 bg-black bg-opacity-60 flex items-center justify-center z-[110] p-4">
      <div
        role="dialog"
        aria-label={title}
        className="bg-nkz-surface text-nkz-text-primary rounded-2xl shadow-2xl max-w-3xl w-full max-h-[90vh] overflow-y-auto"
      >
        <div className="px-6 py-5 flex justify-between items-start border-b border-nkz-border">
          <div>
            <h2 className="text-xl font-bold text-nkz-text-primary">{title}</h2>
            <p className="text-sm text-nkz-text-secondary">{sensor.name}</p>
          </div>
          <Button type="button" variant="ghost" size="sm" onClick={onClose} disabled={busy} title={t('close')} aria-label={t('close')}>
            <X className="w-5 h-5" />
          </Button>
        </div>

        <div className="p-6 space-y-5">
          {editing && <p className="text-sm text-nkz-text-secondary">{t(`${EDIT}.intro`)}</p>}
          {!editing && sensor.state === 'incomplete' && (
            <LinkAlert tone="warning" testId="place-incomplete">{t(`${KEY}.incomplete_note`)}</LinkAlert>
          )}

          {!editing && (
            <PlaceDetailsFields
              name={name}
              onName={setName}
              point={point}
              onPoint={setPoint}
              parcels={parcels}
              onParcels={setParcels}
              disabled={busy}
            />
          )}

          <div>
            <span className={FIELD_LABEL}>{t(`${KEY}.window`)}</span>
            <WindowSelect value={windowSeconds} onChange={setWindowSeconds} disabled={busy} />
            <p className="text-xs text-nkz-text-muted mt-1">{t(`${KEY}.window_hint`)}</p>
            {editing && !initialWindow.known && (
              <p data-testid="edit-window-unknown" className="text-xs text-nkz-warning-strong mt-1">{t(`${EDIT}.window_unknown`)}</p>
            )}
          </div>

          <div className="space-y-2">
            <span className={FIELD_LABEL}>{t(`${KEY}.outputs`)}</span>
            {parameters.length === 0 ? (
              <LinkAlert tone="warning" testId="place-no-parameters">{t(`${KEY}.no_parameters`)}</LinkAlert>
            ) : (
              <OutputsTable
                outputs={sensor.outputs}
                parameters={parameters}
                rows={rows}
                onRowChange={onRowChange}
                rowProblems={rowProblems}
                tickable={tickable}
                disabled={busy}
              />
            )}
            {nothingTicked && <p className="text-sm text-nkz-warning-strong">{t(`${EDIT}.last_output`)}</p>}
          </div>

          {!editing && attributes.length > 0 && (
            <MediumFields
              attributes={attributes}
              medium={medium}
              choice={mediumChoice}
              onChange={setMediumChoice}
              parcelIds={parcels.map((p) => p.id)}
              disabled={busy}
            />
          )}
          {editing && sensor.observation && (
            <SavedMediumNote saved={sensor.observation} attributes={attributes} parameters={parameters} />
          )}

          {error && <p role="alert" className="text-sm text-nkz-danger-strong">{error}</p>}
          {missing.length > 0 && (
            <p data-testid="place-missing" className="text-sm text-nkz-text-secondary">
              {t(`${KEY}.missing`, { items: missing.map((m) => t(`${KEY}.missing_item.${m}`)).join(', ') })}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" disabled={busy} onClick={onClose}>{t('cancel')}</Button>
            <Button type="button" variant="primary" disabled={!canSave} onClick={() => void onSave()}>
              {editing ? t(`${EDIT}.save`) : sensor.state === 'incomplete' ? t(`${KEY}.finish`) : t(`${KEY}.save`)}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
