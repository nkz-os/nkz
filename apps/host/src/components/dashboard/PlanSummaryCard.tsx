import React from 'react';
import { CalendarClock, ShieldCheck, Zap, Users, Bot, Gauge, MapPin, RefreshCw } from 'lucide-react';
import type { TenantLimits, TenantUsageStats } from '@/types';
import { ProgressBar } from './ProgressBar';
import { useI18n } from '@/context/I18nContext';
import { intlLocale } from '@/utils/dateLocale';

interface PlanSummaryCardProps {
  planType?: string | null;
  daysRemaining?: number | null;
  expiresAt?: string | null;
  limits?: TenantLimits;
  usage?: TenantUsageStats;
  updatedAt?: string;
}

type TFn = (key: string, opts?: Record<string, unknown>) => string;

const formatPlanName = (t: TFn, planType?: string | null): string => {
  const basic = t('dashboard.plan.basic');
  if (!planType) return basic;
  const normalized = planType.toLowerCase().replace(/[-_]+/g, ' ').trim();
  const planMap: Record<string, string> = {
    'basic': basic,
    'basico': basic,
    'advance': t('dashboard.plan.advanced'),
    'avanzado': t('dashboard.plan.advanced'),
    'advanced': t('dashboard.plan.advanced'),
    'enterprise': t('dashboard.plan.enterprise'),
    'empresarial': t('dashboard.plan.enterprise'),
  };
  if (planMap[normalized]) return planMap[normalized];
  return normalized.charAt(0).toUpperCase() + normalized.slice(1);
};

// The header is a theme surface: neutral states use the theme text tokens, and
// alert states get a chip so their tone stands out from the header.
const ALERT_CHIP = 'rounded bg-nkz-surface px-2 py-0.5 font-semibold';

const formatExpiration = (t: TFn, daysRemaining?: number | null): { label: string; tone: string } => {
  if (typeof daysRemaining !== 'number') {
    return { label: t('dashboard.plan.no_expiration_data'), tone: 'text-nkz-text-secondary' };
  }
  if (daysRemaining <= 0) {
    return { label: t('dashboard.plan.expired'), tone: `${ALERT_CHIP} text-nkz-danger-strong` };
  }
  const key = daysRemaining === 1 ? 'dashboard.plan.expires_one' : 'dashboard.plan.expires_other';
  const label = t(key, { days: daysRemaining });
  const tone = daysRemaining <= 3
    ? `${ALERT_CHIP} text-nkz-danger-strong`
    : daysRemaining <= 7
      ? `${ALERT_CHIP} text-nkz-warning-strong`
      : 'text-nkz-text-primary font-semibold';
  return { label, tone };
};

export const PlanSummaryCard: React.FC<PlanSummaryCardProps> = ({
  planType,
  daysRemaining,
  expiresAt,
  limits,
  usage,
  updatedAt,
}) => {
  const { t, language } = useI18n();
  const expiration = formatExpiration(t, daysRemaining);
  const planName = formatPlanName(t, planType ?? limits?.planType ?? undefined);
  const robotsInUse = usage?.robots ?? 0;
  const sensorsInUse = usage?.sensors ?? 0;
  const areaInUse = usage?.areaHectares ?? 0;

  const robotsLimitFrag = limits?.maxRobots ? `de ${limits.maxRobots}` : '';
  const sensorsLimitFrag = limits?.maxSensors ? `de ${limits.maxSensors}` : '';
  const areaLimitFrag = limits?.maxAreaHectares ? `de ${limits.maxAreaHectares} ha` : '';

  return (
    <div className="mb-8 rounded-2xl border border-nkz-border bg-nkz-surface shadow-sm overflow-hidden">
      <div className="bg-nkz-surface-sunken border-b border-nkz-border px-6 py-4 text-nkz-text-primary flex flex-col md:flex-row md:items-center md:justify-between gap-3">
        <div className="flex items-center gap-3">
          <ShieldCheck className="w-6 h-6" />
          <div>
            <h2 className="text-xl font-semibold">{t('dashboard.plan.title')}</h2>
            <p className="text-sm text-nkz-text-secondary">{t('dashboard.plan.description')}</p>
          </div>
        </div>
        <div className="flex items-center gap-4 text-sm">
          <div className="flex items-center gap-2">
            <Zap className="w-4 h-4" />
            <span className="font-medium">{planName}</span>
          </div>
          <div className="flex items-center gap-2">
            <CalendarClock className="w-4 h-4" />
            <span className={expiration.tone}>{expiration.label}</span>
          </div>
          {expiresAt && (
            <span className="hidden md:block text-nkz-text-secondary">({new Date(expiresAt).toLocaleDateString(intlLocale(language))})</span>
          )}
        </div>
      </div>

      <div className="px-6 py-5 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="rounded-xl border border-nkz-border p-4 bg-nkz-bg-secondary">
          <div className="flex items-center justify-between mb-2">
            <div className="text-sm text-nkz-muted">{t('dashboard.plan.users')}</div>
            <Users className="w-4 h-4 text-nkz-muted" />
          </div>
            <div className="text-2xl font-semibold text-nkz-text-primary">
            {limits?.maxUsers ?? '—'}
          </div>
          <p className="text-xs text-nkz-muted">{t('dashboard.plan.users_allowed')}</p>
        </div>

        <div className="rounded-xl border border-nkz-border p-4 bg-nkz-bg-secondary">
          <div className="flex items-center justify-between mb-2">
            <div className="text-sm text-nkz-muted">{t('dashboard.plan.robots')}</div>
            <Bot className="w-4 h-4 text-nkz-muted" />
          </div>
          <div className="text-sm text-nkz-text-secondary mb-2">
            {t('dashboard.plan.in_use_of_limit', { count: robotsInUse, limit: robotsLimitFrag })}
          </div>
          <ProgressBar
            value={robotsInUse}
            max={limits?.maxRobots ?? undefined}
            label={t('dashboard.plan.robots_usage')}
            barClassName="bg-nkz-accent-base"
          />
        </div>

        <div className="rounded-xl border border-nkz-border p-4 bg-nkz-bg-secondary">
          <div className="flex items-center justify-between mb-2">
            <div className="text-sm text-nkz-muted">{t('dashboard.plan.sensors')}</div>
            <Gauge className="w-4 h-4 text-nkz-muted" />
          </div>
          <div className="text-sm text-nkz-text-secondary mb-2">
            {t('dashboard.plan.in_use_of_limit', { count: sensorsInUse, limit: sensorsLimitFrag })}
          </div>
          <ProgressBar
            value={sensorsInUse}
            max={limits?.maxSensors ?? undefined}
            label={t('dashboard.plan.sensors_usage')}
            barClassName="bg-nkz-accent-base"
          />
        </div>

        <div className="rounded-xl border border-nkz-border p-4 bg-nkz-bg-secondary">
          <div className="flex items-center justify-between mb-2">
            <div className="text-sm text-nkz-muted">{t('dashboard.plan.monitored_area')}</div>
            <MapPin className="w-4 h-4 text-nkz-muted" />
          </div>
          <div className="text-sm text-nkz-text-secondary mb-2">
            {t('dashboard.plan.area_in_use', { value: areaInUse.toFixed(2), limit: areaLimitFrag })}
          </div>
          <ProgressBar
            value={areaInUse}
            max={limits?.maxAreaHectares ?? undefined}
            label={t('dashboard.plan.area_coverage')}
            barClassName="bg-nkz-accent-base"
          />
        </div>
      </div>

      <div className="px-6 pb-5 text-xs text-nkz-muted flex items-center justify-between">
        <div className="flex items-center gap-2">
          <RefreshCw className="w-3 h-3" />
          <span>
            {t('dashboard.plan.updated', { time: updatedAt ? new Date(updatedAt).toLocaleString(intlLocale(language)) : t('dashboard.plan.updated_recently') })}
          </span>
        </div>
        <span>{t('dashboard.plan.plan_label', { plan: planName })}</span>
      </div>
    </div>
  );
};

export default PlanSummaryCard;
