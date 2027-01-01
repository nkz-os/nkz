/**
 * The link of a datalogger with the platform, inside its row of Settings →
 * Dataloggers: what the logger declared, which sensors are new or connected,
 * whether it applied the platform's routing, and the actions an installer has.
 *
 * The panel owns its data (polls every 15 s) and is mounted only for installers.
 * It renders nothing while the logger was never paired. Placing a sensor and
 * changing its outputs are dialogs of the parent: the panel only calls
 * `onPlace` and `onEdit`.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isValid, parseISO } from 'date-fns';
import { Button } from '@nekazari/ui-kit';
import { useConfirm } from '@/context/ConfirmContext';
import { useToastContext } from '@/context/ToastContext';
import {
  activateLink,
  apiErrorBody,
  apiErrorMessage,
  changeSensorOutputs,
  getLinkStatus,
  stopOutput,
  unpairDatalogger,
  type LinkSensor,
  type LinkStatus,
} from '@/services/dataloggersApi';
import { adoptAllSensors, adoptSensor } from '@/services/dataloggersAdoptApi';
import { adoptable, adoptIsPending, adoptAllMessage, adoptAllSummary, adoptDoneMessage, adoptFailureKind, adoptFailureMessage } from './link/adopt';
import { LinkAlert } from './link/LinkAlert';
import { DECLARATION_REASONS, enumKey, LINK_KEY } from './link/linkText';
import { relativeTime } from './link/relativeTime';
import { RoutingLine } from './link/RoutingLine';
import { SensorRow } from './link/SensorRow';

export interface DataloggerLinkPanelProps {
  dataloggerId: string;
  /** Open the dialog that places (or finishes placing) a sensor, with the parameters this status offers. */
  onPlace: (sensor: LinkSensor, parameters: LinkStatus['parameters']) => void;
  /** Open the dialog that changes the outputs of a connected sensor, with the parameters this status offers. */
  onEdit: (sensor: LinkSensor, parameters: LinkStatus['parameters']) => void;
  /** A dialog of the parent changed something: when this number changes the status is read again at once. */
  reloadToken?: number;
  /** An action of the panel changed the datalogger itself (an unpair): the parent reads its list again. */
  onChanged?: () => void;
}

const POLL_MS = 15_000;
/** Lists longer than this show their first rows and a «show all» button. */
const COLLAPSED_ROWS = 10;

export function DataloggerLinkPanel({ dataloggerId, onPlace, onEdit, reloadToken, onChanged }: DataloggerLinkPanelProps) {
  const { t, i18n } = useTranslation();
  const confirm = useConfirm();
  const toast = useToastContext();
  const [status, setStatus] = useState<LinkStatus | null>(null);
  const [refreshFailed, setRefreshFailed] = useState(false);
  // 403 or 404: this user or logger has no link to show.
  const [gone, setGone] = useState(false);
  const [busy, setBusy] = useState(false);
  // Why a sensor was not converted to its own profile, by sensorUid; cleared on the next attempt.
  const [adoptProblems, setAdoptProblems] = useState<Record<string, string>>({});
  const [expanded, setExpanded] = useState<Record<'new' | 'connected', boolean>>({ new: false, connected: false });
  const mounted = useRef(true);
  const inFlight = useRef(false);
  const reloadAfter = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // `queue`: an action wants fresh data, so a request already in flight is followed by another one.
  // The timer never queues: it skips the tick instead.
  const refresh = useCallback(async (queue: boolean) => {
    if (inFlight.current) {
      if (queue) reloadAfter.current = true;
      return;
    }
    inFlight.current = true;
    try {
      const next = await getLinkStatus(dataloggerId);
      if (!mounted.current) return;
      setStatus(next);
      setRefreshFailed(false);
    } catch (err) {
      if (!mounted.current) return;
      const code = apiErrorBody(err).status;
      if (code === 403 || code === 404) {
        setGone(true);
        setStatus(null);
      } else {
        setRefreshFailed(true);
      }
    } finally {
      inFlight.current = false;
      if (reloadAfter.current && mounted.current) {
        reloadAfter.current = false;
        void refresh(false);
      }
    }
  }, [dataloggerId]);

  useEffect(() => {
    if (gone) return undefined;
    void refresh(false);
    const timer = setInterval(() => void refresh(false), POLL_MS);
    return () => clearInterval(timer);
  }, [refresh, gone]);

  // A dialog saved: read the status now (queued behind a read in flight), not at the next poll.
  const lastToken = useRef(reloadToken);
  useEffect(() => {
    if (lastToken.current === reloadToken) return;
    lastToken.current = reloadToken;
    // A 403/404 removed the panel: there is nothing to read again.
    if (gone) return;
    void refresh(true);
  }, [reloadToken, refresh, gone]);

  const failureText = (err: unknown): string => {
    const { status: code, error, step, outputUid } = apiErrorBody(err);
    if (code === 422 && error === 'output_invalid') {
      const found = outputUid ? status?.sensors.flatMap((s) => s.outputs).find((o) => o.outputUid === outputUid) : undefined;
      return t(`${LINK_KEY}.error.output_invalid`, { name: found?.name ?? outputUid ?? '' });
    }
    if (code === 409 && error === 'not_paired') return t(`${LINK_KEY}.error.not_paired`);
    if (code === 409 && error === 'adopt_pending') return t(`${LINK_KEY}.adopt.error.adopt_pending`);
    if (error === 'output_is_assigned') return t(`${LINK_KEY}.error.output_assigned`);
    if (step === 'routing') return t(`${LINK_KEY}.error.routing`);
    if (step === 'device_update') return t(`${LINK_KEY}.error.device_update`);
    const detail = apiErrorMessage(err, '');
    return detail ? `${t(`${LINK_KEY}.error.generic`)} (${detail})` : t(`${LINK_KEY}.error.generic`);
  };

  // The status is read again after every attempt, failed or not: a failed rebuild can set the stale flag.
  const act = async (action: () => Promise<unknown>, success: string | null) => {
    setBusy(true);
    try {
      await action();
      if (success && mounted.current) toast.success(success);
    } catch (err) {
      if (mounted.current) toast.error(failureText(err));
    } finally {
      if (mounted.current) {
        setBusy(false);
        void refresh(true);
      }
    }
  };

  const ask = (key: string, params?: Record<string, string>) =>
    confirm({
      title: t(`${LINK_KEY}.${key}.title`),
      message: params ? t(`${LINK_KEY}.${key}.confirm`, params) : t(`${LINK_KEY}.${key}.confirm`),
      confirmLabel: t(`${LINK_KEY}.${key}.action`),
      cancelLabel: t('cancel'),
      tone: key === 'activate' ? 'default' : 'danger',
    });

  const onActivate = async () => {
    if (!(await ask('activate'))) return;
    await act(() => activateLink(dataloggerId), t(`${LINK_KEY}.activate.success`));
  };
  const onRetryRouting = () => act(() => activateLink(dataloggerId), t(`${LINK_KEY}.retry_success`));
  const onStop = async (outputUid: string, name: string) => {
    if (!(await ask('stop', { name }))) return;
    await act(() => stopOutput(dataloggerId, outputUid), t(`${LINK_KEY}.stop.success`));
  };
  const onUnpair = async () => {
    if (!(await ask('unpair'))) return;
    await act(async () => {
      await unpairDatalogger(dataloggerId);
      onChanged?.();
    }, t(`${LINK_KEY}.unpair.success`));
  };
  // The body is rebuilt from what the platform shows: its window and every output it publishes.
  const onRetryUpdate = (sensor: LinkSensor) =>
    act(
      () =>
        changeSensorOutputs(dataloggerId, sensor.sensorUid, {
          windowSeconds: sensor.windowSeconds,
          outputs: sensor.outputs.flatMap((o) =>
            o.assigned ? [{ outputUid: o.outputUid, sdmAttribute: o.assigned.sdmAttribute, statistics: o.assigned.statistics }] : [],
          ),
        }),
      t(`${LINK_KEY}.retry_success`),
    );

  // Converting has several good and bad answers, so it does not go through `act`.
  const runAdopt = async (work: () => Promise<void>) => {
    setBusy(true);
    try {
      await work();
    } finally {
      if (mounted.current) {
        setBusy(false);
        void refresh(true);
      }
    }
  };
  // `confirmed`: finishing a conversion already confirmed asks nothing again.
  const onAdopt = async (sensor: LinkSensor, confirmed = false) => {
    if (!confirmed && !(await ask('adopt', { name: sensor.name }))) return;
    await runAdopt(async () => {
      setAdoptProblems(({ [sensor.sensorUid]: _dropped, ...rest }) => rest);
      try {
        const message = adoptDoneMessage(await adoptSensor(dataloggerId, sensor.sensorUid));
        if (mounted.current) toast[message.tone](t(message.key));
      } catch (err) {
        if (!mounted.current) return;
        const failure = apiErrorBody(err);
        const text = t(adoptFailureMessage(failure).key);
        toast.error(text);
        // A changed status is read again and explains itself; anything else stays on the row.
        if (adoptFailureKind(failure) !== 'reload') setAdoptProblems((p) => ({ ...p, [sensor.sensorUid]: text }));
      }
    });
  };
  const onAdoptAll = async (count: number) => {
    const ok = await confirm({
      title: t(`${LINK_KEY}.adopt.all.title`),
      message: t(`${LINK_KEY}.adopt.all.confirm`, { total: count }),
      confirmLabel: t(`${LINK_KEY}.adopt.all.action`),
      cancelLabel: t('cancel'),
      tone: 'danger',
    });
    if (!ok) return;
    await runAdopt(async () => {
      setAdoptProblems({});
      try {
        const summary = adoptAllSummary((await adoptAllSensors(dataloggerId)).sensors);
        if (!mounted.current) return;
        const message = adoptAllMessage(summary);
        toast[message.tone](t(message.key, { adopted: summary.adopted, failed: summary.failed.length, pending: summary.inProgress.length }));
        setAdoptProblems(Object.fromEntries([...summary.failed, ...summary.inProgress].map((f) => [f.sensorUid, t(f.message.key)])));
      } catch (err) {
        if (mounted.current) toast.error(t(adoptFailureMessage(apiErrorBody(err)).key));
      }
    });
  };

  if (gone) return null;
  if (!status) return refreshFailed ? <p className="text-sm text-nkz-warning-strong">{t(`${LINK_KEY}.load_failed`)}</p> : null;
  if (status.routingState === null) return null;

  const canAct = status.paired;
  const declaredOnly = status.routingState === 'declared_only';
  const newSensors = status.sensors.filter((s) => s.state !== 'connected');
  const connected = status.sensors.filter((s) => s.state === 'connected');
  const waiting = status.sensors.filter((s) => s.deviceUpdatePending);
  const toAdopt = canAct ? adoptable(status.sensors, status.routingState) : [];

  const seen = (() => {
    const when = status.lastSeenAt ? parseISO(status.lastSeenAt) : null;
    if (!status.lastSeenAt || !when || !isValid(when)) return t(`${LINK_KEY}.never_seen`);
    const ago = when.getTime() > Date.now() ? t('dataloggers.gateway.just_now') : relativeTime(status.lastSeenAt, i18n?.language);
    return t(`${LINK_KEY}.seen`, { time: ago });
  })();

  const renderList = (list: 'new' | 'connected', sensors: LinkSensor[]) => {
    const all = expanded[list];
    const shown = all ? sensors : sensors.slice(0, COLLAPSED_ROWS);
    return (
      <>
        <ul className={`space-y-2 ${all ? 'max-h-96 overflow-y-auto' : ''}`}>
          {shown.map((s) => (
            <SensorRow
              key={s.sensorUid}
              sensor={s}
              list={list}
              canAct={canAct}
              busy={busy}
              assignedUnavailable={status.assignedUnavailable}
              placeDisabled={declaredOnly}
              onPlace={(sensor) => onPlace(sensor, status.parameters)}
              onEdit={(sensor) => onEdit(sensor, status.parameters)}
              onRetryUpdate={(sensor) => void onRetryUpdate(sensor)}
              onAdopt={toAdopt.includes(s) ? (sensor) => void onAdopt(sensor) : undefined}
              onCompleteAdopt={adoptIsPending(s) ? (sensor) => void onAdopt(sensor, true) : undefined}
              adoptProblem={toAdopt.includes(s) || adoptIsPending(s) ? adoptProblems[s.sensorUid] : undefined}
              parameters={status.parameters}
            />
          ))}
        </ul>
        {sensors.length > COLLAPSED_ROWS && (
          <Button type="button" variant="ghost" size="sm" onClick={() => setExpanded((e) => ({ ...e, [list]: !all }))}>
            {all ? t(`${LINK_KEY}.list.show_less`) : t(`${LINK_KEY}.list.show_all`, { count: sensors.length })}
          </Button>
        )}
      </>
    );
  };

  return (
    <div className="border-t border-nkz-border pt-3 space-y-3" data-testid={`link-panel-${dataloggerId}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`text-xs px-2 py-0.5 rounded-full ${
            canAct ? 'bg-nkz-surface-sunken text-nkz-text-secondary' : 'bg-nkz-warning-soft text-nkz-warning-strong'
          }`}
        >
          {t(canAct ? `${LINK_KEY}.state.${status.routingState}` : `${LINK_KEY}.state.not_paired`)}
        </span>
        <span className="text-xs text-nkz-text-muted">{seen}</span>
        {status.software && (
          <span className="text-xs text-nkz-text-muted">
            {t(`${LINK_KEY}.software`, { name: status.software.name, version: status.software.version })}
          </span>
        )}
      </div>

      {refreshFailed && <p className="text-xs text-nkz-warning-strong">{t(`${LINK_KEY}.refresh_failed`)}</p>}

      {status.declaration.error !== null && (
        <LinkAlert tone="danger">
          <p>{t(enumKey('declaration_rejected', status.declaration.error, DECLARATION_REASONS))}</p>
          <p>{t(`${LINK_KEY}.declaration_fix`)}</p>
        </LinkAlert>
      )}

      {!canAct && <p className="text-sm text-nkz-text-secondary">{t(`${LINK_KEY}.not_paired_note`)}</p>}

      {canAct && declaredOnly && (
        <div className="space-y-2">
          <p className="text-sm text-nkz-text-secondary">{t(`${LINK_KEY}.declared_only_intro`)}</p>
          <Button type="button" variant="primary" size="sm" disabled={busy} onClick={() => void onActivate()}>
            {t(`${LINK_KEY}.activate.action`)}
          </Button>
        </div>
      )}

      {canAct && (
        <RoutingLine
          status={status}
          busy={busy}
          onRetry={() => void onRetryRouting()}
          onEdit={(sensor) => onEdit(sensor, status.parameters)}
          onStop={(uid, name) => void onStop(uid, name)}
        />
      )}

      {canAct && waiting.length > 0 && (
        <p className="text-sm text-nkz-warning-strong">
          {t(`${LINK_KEY}.device_update_blocked`, { names: waiting.map((s) => s.name).join(', ') })}
        </p>
      )}

      {newSensors.length > 0 && (
        <section className="space-y-2">
          <h4 className="text-sm font-medium text-nkz-text-primary">
            {t(`${LINK_KEY}.new_sensors`, { count: newSensors.length })}
          </h4>
          {canAct && declaredOnly && <p className="text-xs text-nkz-text-muted">{t(`${LINK_KEY}.place.needs_activation`)}</p>}
          {renderList('new', newSensors)}
        </section>
      )}

      {connected.length > 0 && (
        <section className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-sm font-medium text-nkz-text-primary">
              {t(`${LINK_KEY}.connected_sensors`, { count: connected.length })}
            </h4>
            {toAdopt.length >= 2 && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="ml-auto"
                disabled={busy}
                onClick={() => void onAdoptAll(toAdopt.length)}
              >
                {t(`${LINK_KEY}.adopt.all.action`)}
              </Button>
            )}
          </div>
          {renderList('connected', connected)}
        </section>
      )}

      {canAct && (
        <Button type="button" variant="danger" size="sm" disabled={busy} onClick={() => void onUnpair()}>
          {t(`${LINK_KEY}.unpair.action`)}
        </Button>
      )}
    </div>
  );
}
