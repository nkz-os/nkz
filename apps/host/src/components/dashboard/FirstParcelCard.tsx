import React from 'react';
import { MapPin, Plus } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

interface FirstParcelCardProps {
  onCreate: () => void;
}

/** Shown on the dashboard while the account has no parcel: the one thing to do first. */
export const FirstParcelCard: React.FC<FirstParcelCardProps> = ({ onCreate }) => {
  const { t } = useI18n();
  return (
    <section
      aria-labelledby="first-parcel-title"
      className="mb-6 flex flex-col gap-4 rounded-2xl border border-nkz-border bg-nkz-accent-soft p-6 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="flex items-start gap-4">
        <div className="flex h-12 w-12 flex-shrink-0 items-center justify-center rounded-xl bg-nkz-surface text-nkz-accent-strong">
          <MapPin className="h-6 w-6" />
        </div>
        <div>
          <h2 id="first-parcel-title" className="text-lg font-bold text-nkz-text-primary">
            {t('dashboard.first_parcel.title')}
          </h2>
          <p className="mt-1 text-sm text-nkz-text-secondary">{t('dashboard.first_parcel.body')}</p>
        </div>
      </div>
      <Button
        onClick={onCreate}
        className="flex flex-shrink-0 items-center justify-center gap-2 rounded-lg bg-nkz-accent-base px-4 py-2 text-nkz-text-on-accent transition hover:bg-nkz-accent-strong"
      >
        <Plus className="h-4 w-4" />
        {t('dashboard.first_parcel.action')}
      </Button>
    </section>
  );
};
