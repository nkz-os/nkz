/**
 * Place a sensor a datalogger declared: platform name, location, parcels, the window and, for each output,
 * the platform parameter it feeds and its statistics. Saving creates the sensor's device.
 *
 * Nothing here asks for or shows a topic, a key or a password. Units are shown as the logger declared them;
 * a unit problem is fixed in the datalogger.
 */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import type { Point } from 'geojson';
import { Button, Input } from '@nekazari/ui-kit';
import { useToastContext } from '@/context/ToastContext';
import { ParentEntitySelector, type ParentEntity } from '@/components/EntityWizard/ParentEntitySelector';
import { PointCoordinateInputs } from '@/components/EntityWizard/PointCoordinateInputs';
import { apiErrorMessage, placeSensor, type LinkSensor } from '@/services/dataloggersApi';
import { deviceLinks } from '@/utils/parcelLinks';
import { LinkAlert } from './link/LinkAlert';
import { LINK_KEY } from './link/linkText';
import { OutputsTable } from './link/OutputsTable';
import {
  buildOutputs, DEFAULT_WINDOW_SECONDS, outputsAreSendable, rowsFromProposals,
  type OutputRow, type OutputRows, type Parameter,
} from './link/outputRows';
import { classifyPlaceFailure } from './link/placeOutcome';
import { WindowSelect } from './link/WindowSelect';

export interface PlaceSensorDialogProps {
  dataloggerId: string;
  sensor: LinkSensor;
  /** The parameters the platform offers for this datalogger (`status.parameters`). */
  parameters: Parameter[];
  onClose: () => void;
  /** The status has changed (or may have): the caller reads it again. Called before `onClose` after a save. */
  onSaved: () => void;
}

const KEY = `${LINK_KEY}.place`;
const NAME_MAX = 200;
const LABEL = 'block text-sm font-medium text-nkz-text-primary mb-1';

export function PlaceSensorDialog({ dataloggerId, sensor, parameters, onClose, onSaved }: PlaceSensorDialogProps) {
  const { t } = useTranslation();
  const toast = useToastContext();
  const [name, setName] = useState(sensor.name);
  const [point, setPoint] = useState<Point | null>(null);
  const [parcels, setParcels] = useState<ParentEntity[]>([]);
  const [windowSeconds, setWindowSeconds] = useState(DEFAULT_WINDOW_SECONDS);
  const [rows, setRows] = useState<OutputRows>(() => rowsFromProposals(sensor.outputs, parameters));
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
  const canSave =
    !busy && nameOk && point !== null && parcels.length > 0 && parameters.length > 0 &&
    outputsAreSendable(sensor.outputs, rows, parameters);

  const onRowChange = (uid: string, patch: Partial<OutputRow>) => {
    setRows((r) => ({ ...r, [uid]: { ...r[uid], ...patch } }));
    setRowProblems(({ [uid]: _cleared, ...rest }) => rest);
  };

  const finish = (toasts: Array<{ level: 'success' | 'info' | 'warning'; text: string }>) => {
    toasts.forEach(({ level, text }) => toast[level](text, level === 'warning' ? 20_000 : undefined));
    onSaved();
    onClose();
  };

  const onSave = async () => {
    if (!canSave || point === null) return;
    setBusy(true);
    setError(null);
    try {
      const answer = await placeSensor(dataloggerId, sensor.sensorUid, {
        name: trimmed,
        location: { lat: point.coordinates[1], lon: point.coordinates[0] },
        controlledAsset: deviceLinks(null, parcels.map((p) => p.id)),
        windowSeconds,
        outputs: buildOutputs(sensor.outputs, rows),
      });
      if (!mounted.current) return;
      finish([
        ...(answer.resumed ? [{ level: 'success' as const, text: t(`${KEY}.toast.resumed`) }] : []),
        ...(answer.needs_rotation ? [{ level: 'warning' as const, text: t(`${KEY}.needs_rotation`) }] : []),
      ]);
    } catch (err) {
      if (!mounted.current) return;
      const failure = classifyPlaceFailure(err, apiErrorMessage(err, ''));
      if (failure.kind === 'close') finish([{ level: failure.toast.level, text: t(failure.toast.key) }]);
      else if (failure.kind === 'row') setRowProblems((p) => ({ ...p, [failure.outputUid]: failure.problem }));
      else setError(failure.detail ? `${t(failure.messageKey)} (${failure.detail})` : t(failure.messageKey));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-black bg-opacity-60 flex items-center justify-center z-[110] p-4">
      <div
        role="dialog"
        aria-label={t(`${KEY}.title`)}
        className="bg-nkz-surface text-nkz-text-primary rounded-2xl shadow-2xl max-w-3xl w-full max-h-[90vh] overflow-y-auto"
      >
        <div className="px-6 py-5 flex justify-between items-start border-b border-nkz-border">
          <div>
            <h2 className="text-xl font-bold text-nkz-text-primary">{t(`${KEY}.title`)}</h2>
            <p className="text-sm text-nkz-text-secondary">{sensor.name}</p>
          </div>
          <Button type="button" variant="ghost" size="sm" onClick={onClose} disabled={busy} title={t('close')} aria-label={t('close')}>
            <X className="w-5 h-5" />
          </Button>
        </div>

        <div className="p-6 space-y-5">
          {sensor.state === 'incomplete' && <LinkAlert tone="warning" testId="place-incomplete">{t(`${KEY}.incomplete_note`)}</LinkAlert>}

          <div>
            <label htmlFor="place-name" className={LABEL}>{t(`${KEY}.name`)}</label>
            <Input id="place-name" type="text" value={name} disabled={busy} onChange={(e: React.ChangeEvent<HTMLInputElement>) => setName(e.target.value)} />
            {trimmed.length > NAME_MAX && <p role="alert" className="text-sm text-nkz-danger-strong mt-1">{t(`${KEY}.name_too_long`, { max: NAME_MAX })}</p>}
          </div>

          <PointCoordinateInputs geometry={point} onChange={setPoint} />

          <div>
            <span className={LABEL}>{t(`${KEY}.parcels`)}</span>
            <ParentEntitySelector
              entityType="AgriParcel"
              multiple
              disabled={busy}
              selectedParentIds={parcels.map((p) => p.id)}
              onSelect={() => undefined}
              onSelectMany={setParcels}
            />
            <p className="text-xs text-nkz-text-muted mt-1">{t('wizard.iot.parcels_hint')}</p>
          </div>

          <div>
            <span className={LABEL}>{t(`${KEY}.window`)}</span>
            <WindowSelect value={windowSeconds} onChange={setWindowSeconds} disabled={busy} />
            <p className="text-xs text-nkz-text-muted mt-1">{t(`${KEY}.window_hint`)}</p>
          </div>

          <div className="space-y-2">
            <span className={LABEL}>{t(`${KEY}.outputs`)}</span>
            {parameters.length === 0 ? (
              <LinkAlert tone="warning" testId="place-no-parameters">{t(`${KEY}.no_parameters`)}</LinkAlert>
            ) : (
              <OutputsTable
                outputs={sensor.outputs}
                parameters={parameters}
                rows={rows}
                onRowChange={onRowChange}
                rowProblems={rowProblems}
                disabled={busy}
              />
            )}
          </div>

          {error && <p role="alert" className="text-sm text-nkz-danger-strong">{error}</p>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" disabled={busy} onClick={onClose}>{t('cancel')}</Button>
            <Button type="button" variant="primary" disabled={!canSave} onClick={() => void onSave()}>
              {sensor.state === 'incomplete' ? t(`${KEY}.finish`) : t(`${KEY}.save`)}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
