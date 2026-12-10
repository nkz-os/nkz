/**
 * Settings → Dataloggers: the MQTT accounts that sensors publish through.
 *
 * A new password is shown once, in DataloggerCredentialsModal, and dropped from
 * state when that modal closes.
 */
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isValid, parseISO } from 'date-fns';
import { Button } from '@nekazari/ui-kit';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useConfirm } from '@/context/ConfirmContext';
import { useToastContext } from '@/context/ToastContext';
import { BeaconInstructions } from '@/components/settings/BeaconInstructions';
import { DataloggerLinkPanel } from '@/components/settings/DataloggerLinkPanel';
import { PairingCodeModal } from '@/components/settings/PairingCodeModal';
import { PlaceSensorDialog } from '@/components/settings/PlaceSensorDialog';
import { relativeTime } from '@/components/settings/link/relativeTime';
import { DataloggerCredentialsModal } from '@/components/EntityWizard/DataloggerCredentialsModal';
import {
  apiErrorMessage,
  DATALOGGER_INSTALLER_ROLES,
  deleteDatalogger,
  enableDatalogger,
  getDataloggerConfig,
  listDataloggers,
  revokeDatalogger,
  rotateDatalogger,
  type Datalogger,
  type DataloggerBeacon,
  type LinkSensor,
  type LinkStatus,
  type MqttEndpoint,
} from '@/services/dataloggersApi';

interface OneTimeCredentials {
  datalogger: { id: string; name: string };
  credentials: MqttEndpoint;
  hint?: string;
  kind: Datalogger['kind'];
  beacon?: DataloggerBeacon;
}

export { relativeTime };

export function DataloggersSettings() {
  const { t, i18n } = useTranslation();
  const { hasAnyRole } = useAuth();
  const isInstaller = hasAnyRole(DATALOGGER_INSTALLER_ROLES);
  const confirm = useConfirm();
  const toast = useToastContext();
  const [items, setItems] = useState<Datalogger[] | null>(null);
  // '' = failed with no server text (the generic message is shown).
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [oneTime, setOneTime] = useState<OneTimeCredentials | null>(null);
  // The datalogger whose pairing dialog is open; the code itself lives only in that dialog.
  const [pairing, setPairing] = useState<Datalogger | null>(null);
  // The sensor an installer chose in a datalogger's link panel, with the parameters its status offered:
  // `place` finishes a placement, `edit` changes the outputs of a placed sensor. One dialog at a time.
  const [sensorDialog, setSensorDialog] = useState<{
    mode: 'place' | 'edit';
    dataloggerId: string;
    sensor: LinkSensor;
    parameters: LinkStatus['parameters'];
  } | null>(null);
  // Dataloggers whose MQTT account the platform could not find while placing a sensor: the notice stays in the
  // row until it is dismissed or the pairing dialog is opened for that datalogger (component state only).
  const [needsRotation, setNeedsRotation] = useState<Record<string, true>>({});
  const clearRotation = (id: string) => setNeedsRotation(({ [id]: _cleared, ...rest }) => rest);
  // Bumped per datalogger after a dialog saved: its panel reads the status again at once.
  const [linkReload, setLinkReload] = useState<Record<string, number>>({});
  // Relative times are re-read every minute while the page is open.
  const [, setTick] = useState(0);
  // Beacon instructions opened in a row: loading, the beacon (null = not ready), or the error text.
  type Panel = { state: 'loading' } | { state: 'ready'; beacon: DataloggerBeacon | null } | { state: 'error'; message: string };
  const [panels, setPanels] = useState<Record<string, Panel>>({});

  const reload = useCallback(async () => {
    try {
      setItems(await listDataloggers());
      setLoadError(null);
    } catch (err) {
      setItems([]);
      setLoadError(apiErrorMessage(err, ''));
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    const timer = setInterval(() => setTick((n) => n + 1), 60_000);
    return () => clearInterval(timer);
  }, []);

  const onToggleBeacon = async (d: Datalogger) => {
    if (panels[d.id]) {
      setPanels(({ [d.id]: _closed, ...rest }) => rest);
      return;
    }
    setPanels((p) => ({ ...p, [d.id]: { state: 'loading' } }));
    try {
      const config = await getDataloggerConfig(d.id);
      setPanels((p) => (p[d.id] ? { ...p, [d.id]: { state: 'ready', beacon: config.beacon ?? null } } : p));
    } catch (err) {
      const message = apiErrorMessage(err, t('dataloggers.beacon.load_failed'));
      setPanels((p) => (p[d.id] ? { ...p, [d.id]: { state: 'error', message } } : p));
    }
  };

  const run = async (id: string, action: () => Promise<void>, failure: string) => {
    setBusyId(id);
    try {
      await action();
    } catch (err) {
      toast.error(apiErrorMessage(err, failure));
    } finally {
      setBusyId(null);
    }
  };

  const onRotate = async (d: Datalogger) => {
    const ok = await confirm({
      title: t('dataloggers.rotate.title'),
      message: t('dataloggers.rotate.confirm', { name: d.name }),
      confirmLabel: t('dataloggers.rotate.action'),
      cancelLabel: t('cancel'),
      tone: 'danger',
    });
    if (!ok) return;
    await run(d.id, async () => {
      const { password } = await rotateDatalogger(d.id);
      let config;
      try {
        config = await getDataloggerConfig(d.id);
      } catch {
        // The password exists only now: show it even without host and port.
        setOneTime({
          datalogger: { id: d.id, name: d.name },
          credentials: { configured: true, username: d.username, password },
          kind: d.kind,
          hint: t('dataloggers.rotate.config_failed'),
        });
        return;
      }
      // Host and port come from /config (it never carries the password).
      setOneTime({
        datalogger: { id: d.id, name: d.name },
        kind: d.kind,
        beacon: config.beacon,
        credentials: config.mqtt.configured === false
          ? { configured: false, reason: config.mqtt.reason, username: d.username }
          : { ...config.mqtt, password },
      });
    }, t('dataloggers.errors.rotate_failed'));
  };

  const onToggle = (d: Datalogger) =>
    run(d.id, async () => {
      if (d.status === 'active') await revokeDatalogger(d.id);
      else await enableDatalogger(d.id);
      await reload();
    }, t('dataloggers.errors.status_failed'));

  const onDelete = async (d: Datalogger) => {
    const ok = await confirm({
      title: t('dataloggers.delete.title'),
      message: t('dataloggers.delete.confirm', { name: d.name }),
      confirmLabel: t('dataloggers.delete.action'),
      cancelLabel: t('cancel'),
      tone: 'danger',
    });
    if (!ok) return;
    await run(d.id, async () => {
      await deleteDatalogger(d.id);
      await reload();
    }, t('dataloggers.errors.delete_failed'));
  };

  // Never received (or a date that cannot be read) is the same line.
  // A time ahead of ours (clock skew) is «just now».
  const lastSeen = (iso: string | null) => {
    const when = iso ? parseISO(iso) : null;
    if (!iso || !when || !isValid(when)) return t('dataloggers.gateway.not_received');
    const ago = when.getTime() > Date.now()
      ? t('dataloggers.gateway.just_now')
      : relativeTime(iso, i18n?.language);
    return <time dateTime={iso}>{t('dataloggers.gateway.last_seen', { time: ago })}</time>;
  };

  return (
    <div className="bg-nkz-surface rounded-lg shadow-sm border border-nkz-border p-6">
      <h2 className="text-lg font-semibold text-nkz-text-primary mb-1">{t('dataloggers.title')}</h2>
      <p className="text-sm text-nkz-text-secondary mb-4">{t('dataloggers.description')}</p>

      {loadError !== null && (
        <p className="text-sm text-nkz-danger-strong mb-3">{loadError || t('dataloggers.errors.load_failed')}</p>
      )}
      {items === null && <p className="text-sm text-nkz-text-muted">{t('loading')}</p>}
      {items !== null && items.length === 0 && loadError === null && (
        <p className="text-sm text-nkz-text-muted">{t('dataloggers.empty')}</p>
      )}

      <ul className="space-y-3">
        {(items ?? []).map((d) => {
          const hasDevices = d.devices.length > 0;
          const busy = busyId === d.id;
          return (
            <li key={d.id} className="border border-nkz-border rounded-lg p-4 space-y-2" data-testid={`datalogger-${d.id}`}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-nkz-text-primary">{d.name}</span>
                <span className="text-xs px-2 py-0.5 rounded-full bg-nkz-surface-sunken text-nkz-text-secondary">
                  {t(`dataloggers.kind.${d.kind}`)}
                </span>
                <span
                  className={`text-xs px-2 py-0.5 rounded-full ${
                    d.status === 'active'
                      ? 'bg-nkz-success-soft text-nkz-success-strong'
                      : 'bg-nkz-danger-soft text-nkz-danger-strong'
                  }`}
                >
                  {t(`dataloggers.status.${d.status}`)}
                </span>
                <span className="text-xs text-nkz-text-muted">
                  {t('dataloggers.device_count', { count: d.devices.length })}
                </span>
              </div>
              {hasDevices && (
                <p className="text-sm text-nkz-text-secondary font-mono break-all">
                  {d.devices.map((dev) => dev.externalId).join(', ')}
                </p>
              )}
              {d.gateway && (
                <p className="text-xs text-nkz-text-muted" data-testid={`datalogger-gateway-${d.id}`}>
                  {lastSeen(d.gateway.lastSeen)}
                </p>
              )}
              {d.kind === 'generic_mqtt' && d.gateway && d.gateway.lastSeen === null && (
                <div className="space-y-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    data-testid="beacon-toggle"
                    onClick={() => void onToggleBeacon(d)}
                  >
                    {panels[d.id] ? t('dataloggers.beacon.hide') : t('dataloggers.beacon.show')}
                  </Button>
                  {panels[d.id]?.state === 'loading' && <p className="text-xs text-nkz-text-muted">{t('loading')}</p>}
                  {panels[d.id]?.state === 'error' && (
                    <p className="text-sm text-nkz-danger-strong">{(panels[d.id] as { message: string }).message}</p>
                  )}
                  {panels[d.id]?.state === 'ready' && (
                    <BeaconInstructions beacon={(panels[d.id] as { beacon: DataloggerBeacon | null }).beacon} />
                  )}
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                <Button type="button" variant="secondary" size="sm" disabled={busy} onClick={() => void onRotate(d)}>
                  {t('dataloggers.rotate.action')}
                </Button>
                {isInstaller && d.kind === 'datak' && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={busy}
                    onClick={() => {
                      clearRotation(d.id);
                      setPairing(d);
                    }}
                  >
                    {t('dataloggers.link.pair.action')}
                  </Button>
                )}
                <Button type="button" variant="secondary" size="sm" disabled={busy} onClick={() => void onToggle(d)}>
                  {d.status === 'active' ? t('dataloggers.revoke') : t('dataloggers.enable')}
                </Button>
                <Button
                  type="button"
                  variant="danger"
                  size="sm"
                  disabled={busy || hasDevices}
                  title={hasDevices ? t('dataloggers.delete.blocked') : undefined}
                  onClick={() => void onDelete(d)}
                >
                  {t('dataloggers.delete.action')}
                </Button>
              </div>
              {needsRotation[d.id] && (
                <div className="flex flex-wrap items-center gap-2 text-sm text-nkz-warning-strong" data-testid={`needs-rotation-${d.id}`}>
                  <span>{t('dataloggers.link.place.needs_rotation')}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    data-testid={`needs-rotation-dismiss-${d.id}`}
                    onClick={() => clearRotation(d.id)}
                  >
                    {t('close')}
                  </Button>
                </div>
              )}
              {isInstaller && d.kind === 'datak' && (
                <DataloggerLinkPanel
                  dataloggerId={d.id}
                  reloadToken={linkReload[d.id] ?? 0}
                  onPlace={(sensor, parameters) => setSensorDialog({ mode: 'place', dataloggerId: d.id, sensor, parameters })}
                  onEdit={(sensor, parameters) => setSensorDialog({ mode: 'edit', dataloggerId: d.id, sensor, parameters })}
                  onChanged={() => void reload()}
                />
              )}
            </li>
          );
        })}
      </ul>

      {sensorDialog && (
        <PlaceSensorDialog
          key={`${sensorDialog.mode}/${sensorDialog.dataloggerId}/${sensorDialog.sensor.sensorUid}`}
          mode={sensorDialog.mode}
          dataloggerId={sensorDialog.dataloggerId}
          sensor={sensorDialog.sensor}
          parameters={sensorDialog.parameters}
          onClose={() => setSensorDialog(null)}
          onSaved={({ needsRotation: rotate }) => {
            const id = sensorDialog.dataloggerId;
            setLinkReload((m) => ({ ...m, [id]: (m[id] ?? 0) + 1 }));
            if (rotate) setNeedsRotation((m) => ({ ...m, [id]: true }));
            // The row's devices and the pairing dialog's defaults depend on the list.
            void reload();
          }}
        />
      )}

      {pairing && <PairingCodeModal datalogger={pairing} onClose={() => setPairing(null)} />}

      {oneTime && (
        <DataloggerCredentialsModal
          isOpen
          onClose={() => setOneTime(null)}
          datalogger={oneTime.datalogger}
          credentials={oneTime.credentials}
          hint={oneTime.hint}
          kind={oneTime.kind}
          beacon={oneTime.beacon}
        />
      )}
    </div>
  );
}
