import React, { useEffect, useRef, useState } from 'react';
import { Button } from '@nekazari/ui-kit';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useI18n } from '@/context/I18nContext';
import { useModules } from '@/context/ModuleContext';
import { useToastContext } from '@/context/ToastContext';
import { useModuleStatus } from '@/hooks/useModuleStatus';
import api from '@/services/api';
import { failureMessage } from '@/utils/requestFailure';
import { logger } from '@/utils/logger';

/** Already translated: each place names the module in its own words. */
export interface ActivateModuleTexts {
  /** What the module gives, in one sentence. */
  intro?: string;
  action: string;
  /** For whoever cannot activate it. */
  askAdmin: string;
  /** Said once it is active. */
  done: string;
}

interface ActivateModuleHereProps {
  moduleId: string;
  texts: ActivateModuleTexts;
  className?: string;
}

const needsAnotherPlan = (error: unknown): boolean =>
  (error as { response?: { data?: { action_required?: unknown } } } | null)
    ?.response?.data?.action_required === 'upgrade_plan';

/**
 * Activates a module for the organisation without leaving the page. Renders
 * nothing while the module list loads or once the module is active: the caller
 * shows its own content then. Only an administrator gets the button, as the
 * server requires.
 */
export const ActivateModuleHere: React.FC<ActivateModuleHereProps> = ({ moduleId, texts, className = '' }) => {
  const { t } = useI18n();
  const toast = useToastContext();
  const { hasAnyRole } = useAuth();
  const { refresh } = useModules();
  const status = useModuleStatus(moduleId);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setFailure(null);
    try {
      await action();
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  const activate = () => run(async () => {
    try {
      await api.post(`/api/modules/${moduleId}/toggle`, { enabled: true });
    } catch (error) {
      logger.error('[ActivateModuleHere] Activation failed:', error);
      if (!mounted.current) return;
      setFailure(needsAnotherPlan(error)
        ? t('activate_module.other_plan')
        : failureMessage(t, error, t('activate_module.failed')));
      return;
    }
    toast.success(texts.done);
    await refresh();
  });

  if (status === 'loading' || status === 'installed') return null;

  const box = `flex flex-col items-start gap-2 text-sm text-nkz-text-secondary ${className}`;

  if (status === 'unavailable') {
    return (
      <div role="status" className={box}>
        <p>{t('activate_module.unavailable')}</p>
        <Button variant="secondary" size="sm" disabled={busy} onClick={() => run(refresh)}>{t('retry')}</Button>
      </div>
    );
  }

  if (!hasAnyRole(['PlatformAdmin', 'TenantAdmin'])) {
    return <div className={box}><p>{texts.askAdmin}</p></div>;
  }

  return (
    <div className={box}>
      {texts.intro && <p>{texts.intro}</p>}
      <Button variant="primary" size="sm" disabled={busy} aria-busy={busy} onClick={activate}>
        {busy ? t('activate_module.activating') : texts.action}
      </Button>
      {failure && <p role="alert" className="text-nkz-danger-strong">{failure}</p>}
    </div>
  );
};
