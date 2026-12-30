import React from 'react';
import { MapPin, Plus } from 'lucide-react';
import { useI18n } from '@/context/I18nContext';
import { normalizeParcelValue, normalizeNumberValue } from '@/utils/parcelHelpers';
import type { Parcel } from '@/types';
import { Button } from '@nekazari/ui-kit';

interface ParcelsOverviewCardProps {
  parcels: Parcel[];
  onAdd: () => void;
}

export const ParcelsOverviewCard: React.FC<ParcelsOverviewCardProps> = ({ parcels, onAdd }) => {
  const { t } = useI18n();

  return (
    <div className="bg-nkz-surface rounded-2xl shadow-lg overflow-hidden">
      <div className="bg-nkz-surface-sunken border-b border-nkz-border px-6 py-4">
        <h2 className="text-xl font-bold text-nkz-text-primary flex items-center gap-2">
          <MapPin className="w-6 h-6" />
          {t('dashboard.registered_parcels')}
        </h2>
      </div>

      <div className="p-6">
        {parcels.length === 0 ? (
          <div className="text-center py-12">
            <MapPin className="w-16 h-16 text-nkz-border mx-auto mb-4" />
            <p className="text-nkz-muted mb-4">{t('dashboard.no_parcels')}</p>
            <Button onClick={onAdd} className="px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition flex items-center gap-2 mx-auto">
              <Plus className="w-4 h-4" />
              {t('dashboard.add_parcel')}
            </Button>
          </div>
        ) : (
          <div className="space-y-3">
            {parcels.slice(0, 4).map((parcel) => (
              <div
                key={parcel.id}
                className="flex items-center justify-between p-4 bg-nkz-bg-secondary rounded-xl hover:bg-nkz-bg-secondary transition cursor-pointer"
              >
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 bg-nkz-warning-soft text-nkz-warning rounded-lg flex items-center justify-center">
                    <MapPin className="w-5 h-5" />
                  </div>
                  <div>
                    <h4 className="font-semibold text-nkz-text-primary">
                      {normalizeParcelValue(parcel.name) || parcel.id}
                    </h4>
                    <p className="text-sm text-nkz-muted">
                      {normalizeParcelValue(parcel.cropType) || t('dashboard.crop_not_specified')}
                    </p>
                  </div>
                </div>

                {parcel.area && (
                  <div className="text-right">
                    <p className="font-semibold text-nkz-text-primary">
                      {normalizeNumberValue(parcel.area)} ha
                    </p>
                    <p className="text-xs text-nkz-muted">{t('dashboard.area_label', { area: '' }).replace(' ha', '')}</p>
                  </div>
                )}
              </div>
            ))}

            {parcels.length > 4 && (
              <Button variant="ghost" className="w-full py-3 text-nkz-warning-strong hover:bg-nkz-warning-soft rounded-xl transition font-medium">
                {t('common.view_all_parcels')} ({parcels.length})
              </Button>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
