/**
 * PairingCodeModal — creates the one-time pairing code of a datalogger.
 *
 * SECURITY: the code is a secret shown once. It lives only in this component's
 * state: never in a store, context, URL, storage, log line or toast. Closing the
 * modal (the caller unmounts it) or the countdown reaching zero drops it.
 */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Check, Copy, X } from 'lucide-react';
import { Button, Checkbox } from '@nekazari/ui-kit';
import { getConfig } from '@/config/environment';
import {
  apiErrorBody,
  apiErrorMessage,
  createPairingCode,
  type Datalogger,
  type PairingCode,
} from '@/services/dataloggersApi';

export interface PairingCodeModalProps {
  datalogger: Datalogger;
  onClose: () => void;
}

const KEY = 'dataloggers.link.pair';

/** m:ss, never negative. */
function formatRemaining(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}

export function PairingCodeModal({ datalogger, onClose }: PairingCodeModalProps) {
  const { t } = useTranslation();
  const [issuePassword, setIssuePassword] = useState(datalogger.devices.length === 0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pairing, setPairing] = useState<PairingCode | null>(null);
  const [forced, setForced] = useState(false);
  const [expired, setExpired] = useState(false);
  const [remainingMs, setRemainingMs] = useState(0);
  const [copied, setCopied] = useState(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // Countdown from the server's expiry; at zero the code is dropped from state.
  const expiresAt = pairing?.expiresAt;
  useEffect(() => {
    if (expiresAt === undefined) return undefined;
    const end = Date.parse(expiresAt);
    const tick = () => {
      // An expiry that cannot be read counts as expired: no code is shown without a known end.
      const left = Number.isNaN(end) ? 0 : end - Date.now();
      if (left <= 0) {
        setPairing(null);
        setExpired(true);
        return true;
      }
      setRemainingMs(left);
      return false;
    };
    if (tick()) return undefined;
    const timer = setInterval(() => {
      if (tick()) clearInterval(timer);
    }, 1000);
    return () => clearInterval(timer);
  }, [expiresAt]);

  const errorText = (err: unknown): string => {
    const { status, error: code, step } = apiErrorBody(err);
    if (code === 'Datalogger is revoked') return t(`${KEY}.error.revoked`);
    if (step === 'tenant_suspended') return t(`${KEY}.error.suspended`);
    if (status === 403) return t(`${KEY}.error.forbidden`);
    if (status === 404) return t(`${KEY}.error.not_found`);
    const detail = apiErrorMessage(err, '');
    return detail ? `${t(`${KEY}.error.generic`)} (${detail})` : t(`${KEY}.error.generic`);
  };

  const onCreate = async () => {
    setBusy(true);
    setError(null);
    setExpired(false);
    setCopied(false);
    try {
      const asked = issuePassword;
      const answer = await createPairingCode(datalogger.id, asked);
      if (!mounted.current) return;
      setForced(answer.issueMqttPassword !== asked);
      setPairing(answer);
    } catch (err) {
      if (mounted.current) setError(errorText(err));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  const onCopy = async () => {
    if (!pairing) return;
    try {
      await navigator.clipboard.writeText(pairing.code);
      if (mounted.current) setCopied(true);
    } catch {
      // The code stays on screen to be typed by hand.
      if (mounted.current) setCopied(false);
    }
  };

  const showForm = pairing === null;
  const cutWarning = showForm && datalogger.devices.length > 0 && issuePassword;
  const platformAddress = getConfig().api.baseUrl || window.location.origin;

  return (
    <div className="fixed inset-0 bg-black bg-opacity-60 flex items-center justify-center z-[110] p-4">
      <div
        role="dialog"
        aria-label={t(`${KEY}.title`)}
        className="bg-nkz-surface text-nkz-text-primary rounded-2xl shadow-2xl max-w-xl w-full max-h-[90vh] overflow-y-auto"
      >
        <div className="px-6 py-5 flex justify-between items-start border-b border-nkz-border">
          <div>
            <h2 className="text-xl font-bold text-nkz-text-primary">{t(`${KEY}.title`)}</h2>
            <p className="text-sm text-nkz-text-secondary">{datalogger.name}</p>
          </div>
          <Button type="button" variant="ghost" size="sm" onClick={onClose} disabled={busy} title={t('close')} aria-label={t('close')}>
            <X className="w-5 h-5" />
          </Button>
        </div>

        <div className="p-6 space-y-4">
          {showForm ? (
            <>
              {expired && <p className="text-sm text-nkz-warning-strong">{t(`${KEY}.expired`)}</p>}
              <Checkbox
                id="pairing-issue-password"
                checked={issuePassword}
                onChange={setIssuePassword}
                disabled={busy}
                label={t(`${KEY}.issue_password`)}
              />
              {cutWarning && (
                <div className="flex items-center gap-2 bg-nkz-warning-soft border border-nkz-warning/30 rounded-lg px-4 py-3">
                  <AlertTriangle className="w-5 h-5 text-nkz-warning-strong shrink-0" />
                  <p className="text-sm text-nkz-warning-strong">{t(`${KEY}.cut_warning`)}</p>
                </div>
              )}
              {error && <p className="text-sm text-nkz-danger-strong">{error}</p>}
              <Button type="button" variant="primary" disabled={busy} onClick={() => void onCreate()}>
                {expired ? t(`${KEY}.create_new`) : t(`${KEY}.create`)}
              </Button>
            </>
          ) : (
            <>
              {forced && (
                <div className="flex items-center gap-2 bg-nkz-warning-soft border border-nkz-warning/30 rounded-lg px-4 py-3">
                  <AlertTriangle className="w-5 h-5 text-nkz-warning-strong shrink-0" />
                  <p className="text-sm text-nkz-warning-strong">{t(`${KEY}.password_forced`)}</p>
                </div>
              )}
              <p className="text-sm text-nkz-text-secondary">{t(`${KEY}.instructions`)}</p>
              <div className="space-y-1">
                <p className="text-xs font-medium text-nkz-text-primary">{t(`${KEY}.code_label`)}</p>
                <div className="flex items-center gap-2">
                  <p className="font-mono text-2xl font-bold tracking-widest break-all">{pairing.code}</p>
                  <Button type="button" variant="ghost" onClick={() => void onCopy()} title={t(`${KEY}.copy`)} aria-label={t(`${KEY}.copy`)}>
                    {copied ? <Check className="w-4 h-4 text-nkz-success-strong" /> : <Copy className="w-4 h-4" />}
                  </Button>
                </div>
              </div>
              <div className="space-y-1">
                <p className="text-xs font-medium text-nkz-text-primary">{t(`${KEY}.address_label`)}</p>
                <p className="font-mono text-sm break-all">{platformAddress}</p>
              </div>
              <p className="text-sm text-nkz-text-secondary">
                {t(`${KEY}.expires_in`, { time: formatRemaining(remainingMs) })}
              </p>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
