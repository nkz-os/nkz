import { useTranslation } from 'react-i18next';
import { Button } from '@nekazari/ui-kit';
import type { LinkOutput, LinkSensor, LinkStatus } from '@/services/dataloggersApi';
import { LinkAlert } from './LinkAlert';
import { enumKey, LINK_KEY, REJECTION_REASONS } from './linkText';

export interface RoutingLineProps {
  status: LinkStatus;
  busy: boolean;
  onRetry: () => void;
  onEdit: (sensor: LinkSensor) => void;
  onStop: (outputUid: string, name: string) => void;
}

function findOutput(sensors: LinkSensor[], outputUid: string): { sensor: LinkSensor; output: LinkOutput } | null {
  for (const sensor of sensors) {
    const output = sensor.outputs.find((o) => o.outputUid === outputUid);
    if (output) return { sensor, output };
  }
  return null;
}

/**
 * What the platform's routing is doing, first that applies: stale, nothing built,
 * rejected, applied, pending. A rejection counts only for the current version:
 * `appliedResult` outlives its version.
 */
export function RoutingLine({ status, busy, onRetry, onEdit, onStop }: RoutingLineProps) {
  const { t } = useTranslation();
  const { routing } = status;

  if (status.routingStale) {
    return (
      <LinkAlert tone="warning">
        <p>{t(`${LINK_KEY}.routing.stale`)}</p>
        <Button type="button" variant="secondary" size="sm" disabled={busy} onClick={onRetry}>
          {t(`${LINK_KEY}.retry`)}
        </Button>
      </LinkAlert>
    );
  }
  if (!routing.version) return null;

  const current = routing.appliedVersion === routing.version;
  if (current && routing.appliedResult === 'rejected') {
    const report = routing.report && routing.report.version === routing.version ? routing.report : null;
    return (
      <LinkAlert tone="danger">
        <p className="font-medium">{t(`${LINK_KEY}.rejected.title`)}</p>
        <p>{t(enumKey('rejected', report?.reason, REJECTION_REASONS))}</p>
        {report && report.details.length > 0 && (
          <ul className="space-y-1">
            {report.details.map((detail, index) => {
              const found = detail.outputUid ? findOutput(status.sensors, detail.outputUid) : null;
              const name = detail.name ?? found?.output.name ?? detail.outputUid ?? detail.sensorUid ?? '';
              const assignedSensor = found && found.output.assigned !== null ? found.sensor : null;
              return (
                <li
                  key={`${index}-${detail.outputUid ?? detail.sensorUid ?? 'item'}`}
                  data-testid={`link-rejection-${detail.outputUid ?? index}`}
                  className="flex flex-wrap items-center gap-2"
                >
                  <span className="break-all">{t(`${LINK_KEY}.rejected.item`, { name, problem: detail.problem })}</span>
                  {detail.outputUid && assignedSensor?.outputsEditable && !assignedSensor.adoptPending && (
                    <Button type="button" variant="secondary" size="sm" disabled={busy} onClick={() => onEdit(assignedSensor)}>
                      {t(`${LINK_KEY}.edit.action`)}
                    </Button>
                  )}
                  {detail.outputUid && assignedSensor && !assignedSensor.outputsEditable && (
                    <span>{t(`${LINK_KEY}.rejected.legacy_hint`)}</span>
                  )}
                  {detail.outputUid && !assignedSensor && (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={busy}
                      onClick={() => onStop(detail.outputUid as string, name)}
                    >
                      {t(`${LINK_KEY}.stop.action`)}
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </LinkAlert>
    );
  }
  if (current && routing.appliedResult === 'applied') {
    return <p className="text-sm text-nkz-success-strong">{t(`${LINK_KEY}.routing.applied`)}</p>;
  }
  return <p className="text-sm text-nkz-text-secondary">{t(`${LINK_KEY}.routing.pending`)}</p>;
}
