import React from 'react';
import { Check, X } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { ActivateModuleHere } from '@/components/modules/ActivateModuleHere';
import { WEATHER_MODULE_ID, useWeatherActivationTexts } from '@/components/modules/WeatherNotActive';
import type { FirstStep, FirstSteps } from './firstSteps';

interface FirstStepsCardProps {
  steps: FirstSteps;
  /** The user may register devices: without it the sensor step has no button. */
  canConnectSensor: boolean;
  /** The user may manage the organisation's users. */
  canInviteTeam: boolean;
  onCreateParcel: () => void;
  onSeeWeather: () => void;
  onConnectSensor: () => void;
  onInviteTeam: () => void;
  onHide: () => void;
}

const PRIMARY =
  'flex flex-shrink-0 items-center justify-center gap-2 rounded-lg bg-nkz-accent-base px-4 py-2 text-sm text-nkz-text-on-accent transition hover:bg-nkz-accent-strong';
const SECONDARY =
  'flex flex-shrink-0 items-center justify-center rounded-lg border border-nkz-border-strong bg-nkz-surface px-4 py-2 text-sm text-nkz-text-primary transition hover:bg-nkz-surface-sunken';

/** Shown on the dashboard while the account is starting: three steps, one to do now. */
export const FirstStepsCard: React.FC<FirstStepsCardProps> = ({
  steps, canConnectSensor, canInviteTeam,
  onCreateParcel, onSeeWeather, onConnectSensor, onInviteTeam, onHide,
}) => {
  const { t } = useI18n();
  const weatherTexts = useWeatherActivationTexts();

  const actions = (step: FirstStep): React.ReactNode => {
    if (step.id === 'parcel' && step.status === 'active') {
      return <Button onClick={onCreateParcel} className={PRIMARY}>{t('dashboard.first_steps.parcel.action')}</Button>;
    }
    if (step.id === 'weather' && step.status !== 'pending') {
      return (
        <Button onClick={onSeeWeather} className={step.status === 'active' ? PRIMARY : SECONDARY}>
          {t('dashboard.first_steps.weather.action')}
        </Button>
      );
    }
    if (step.id === 'sensor' && step.status === 'active' && (canConnectSensor || canInviteTeam)) {
      return (
        <>
          {canConnectSensor && (
            <Button onClick={onConnectSensor} className={PRIMARY}>{t('dashboard.first_steps.sensor.action')}</Button>
          )}
          {canInviteTeam && (
            <Button onClick={onInviteTeam} className={SECONDARY}>{t('dashboard.first_steps.team.action')}</Button>
          )}
        </>
      );
    }
    return null;
  };

  const note = (step: FirstStep): string | null => {
    if (step.id === 'weather' && step.status !== 'done' && steps.weatherHasNoData) {
      return t('dashboard.first_steps.weather.no_data');
    }
    if (step.id === 'sensor' && step.status === 'active' && !canConnectSensor) {
      return t('dashboard.first_steps.sensor.ask_admin');
    }
    return null;
  };

  return (
    <section
      aria-labelledby="first-steps-title"
      className="mb-6 rounded-2xl border border-nkz-border bg-nkz-accent-soft p-6"
    >
      <div className="mb-4 flex items-center justify-between gap-4">
        <h2 id="first-steps-title" className="text-lg font-bold text-nkz-text-primary">
          {t('dashboard.first_steps.title')}
        </h2>
        <div className="flex items-center gap-3">
          <span className="text-sm text-nkz-text-secondary">
            {t('dashboard.first_steps.progress', { done: String(steps.done), total: String(steps.steps.length) })}
          </span>
          <button
            type="button"
            onClick={onHide}
            className="flex items-center gap-1 rounded-md px-2 py-1 text-sm text-nkz-text-secondary transition hover:bg-nkz-surface hover:text-nkz-text-primary"
          >
            <X className="h-4 w-4" aria-hidden="true" />
            {t('dashboard.first_steps.hide')}
          </button>
        </div>
      </div>
      <ol className="flex flex-col gap-3">
        {steps.steps.map((step, index) => {
          const done = step.status === 'done';
          const stepNote = note(step);
          const stepActions = actions(step);
          return (
            <li
              key={step.id}
              data-step={step.id}
              data-status={step.status}
              aria-current={step.status === 'active' ? 'step' : undefined}
              className="flex flex-col gap-3 rounded-xl bg-nkz-surface p-4 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex items-start gap-3">
                <span
                  className={`flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full text-sm font-semibold ${
                    done
                      ? 'bg-nkz-accent-base text-nkz-text-on-accent'
                      : step.status === 'active'
                        ? 'border-2 border-nkz-accent-strong text-nkz-accent-strong'
                        : 'border border-nkz-border-strong text-nkz-text-secondary'
                  }`}
                >
                  {done ? <Check className="h-4 w-4" aria-hidden="true" /> : index + 1}
                </span>
                <div className="pt-1">
                  <p className={`text-sm font-medium ${step.status === 'pending' ? 'text-nkz-text-secondary' : 'text-nkz-text-primary'}`}>
                    {t(`dashboard.first_steps.${step.id}.label`)}
                    {done && <span className="ml-2 font-normal text-nkz-text-secondary">{t('dashboard.first_steps.done')}</span>}
                  </p>
                  {stepNote && <p className="mt-1 text-sm text-nkz-text-secondary">{stepNote}</p>}
                  {step.id === 'weather' && steps.weatherNeedsModule && (
                    <ActivateModuleHere moduleId={WEATHER_MODULE_ID} texts={weatherTexts} className="mt-1" />
                  )}
                </div>
              </div>
              {stepActions && <div className="flex flex-wrap gap-2">{stepActions}</div>}
            </li>
          );
        })}
      </ol>
    </section>
  );
};
