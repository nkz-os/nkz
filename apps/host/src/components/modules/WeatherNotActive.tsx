import React from 'react';
import { Layout } from '@/components/Layout';
import { useI18n } from '@/context/I18nContext';
import { useModuleStatus } from '@/hooks/useModuleStatus';
import { ActivateModuleHere, type ActivateModuleTexts } from './ActivateModuleHere';

export const WEATHER_MODULE_ID = 'weather';
export const WEATHER_PATH = '/weather';

export function useWeatherActivationTexts(): ActivateModuleTexts {
  const { t } = useI18n();
  return {
    intro: t('activate_module.weather.intro'),
    action: t('activate_module.weather.action'),
    askAdmin: t('activate_module.weather.ask_admin'),
    done: t('activate_module.weather.done'),
  };
}

/** The weather address in an organisation without the module: a way in, not a 404. */
export const WeatherNotActive: React.FC = () => {
  const { t } = useI18n();
  const texts = useWeatherActivationTexts();
  const missing = useModuleStatus(WEATHER_MODULE_ID) === 'missing';
  return (
    <Layout>
      <section className="mx-auto max-w-xl rounded-2xl border border-nkz-border bg-nkz-surface p-6">
        <h1 className="mb-3 text-xl font-bold text-nkz-text-primary">
          {t(missing ? 'activate_module.weather.title' : 'activate_module.weather.name')}
        </h1>
        <ActivateModuleHere moduleId={WEATHER_MODULE_ID} texts={texts} />
      </section>
    </Layout>
  );
};
