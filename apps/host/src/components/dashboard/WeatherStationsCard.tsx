import React from 'react';
import { Cloud, Plus } from 'lucide-react';
import type { WeatherStation } from '@/types';
import { useI18n } from '@/context/I18nContext';
import { Button } from '@nekazari/ui-kit';

interface WeatherStationsCardProps {
  weatherStations: WeatherStation[];
  canManageDevices: boolean;
  onOpenWizard: (entityType: string) => void;
}

export const WeatherStationsCard: React.FC<WeatherStationsCardProps> = ({ weatherStations, canManageDevices, onOpenWizard }) => {
  const { t } = useI18n();
  return (
    <div className="bg-nkz-surface rounded-2xl shadow-lg overflow-hidden">
      <div className="bg-nkz-surface-sunken border-b border-nkz-border px-6 py-4">
        <h2 className="text-xl font-bold text-nkz-text-primary flex items-center gap-2">
          <Cloud className="w-6 h-6" />
          {t('dashboard.weather.title')}
        </h2>
      </div>

      <div className="p-6">
        {weatherStations.length === 0 ? (
          <div className="text-center py-12">
            <Cloud className="w-16 h-16 text-nkz-border mx-auto mb-4" />
            <p className="text-nkz-muted mb-4">{t('dashboard.weather.no_stations')}</p>
            {canManageDevices && (
              <Button
                onClick={() => onOpenWizard('WeatherObserved')}
                className="px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition flex items-center gap-2 mx-auto"
              >
                <Plus className="w-4 h-4" />
                {t('dashboard.weather.add_station')}
              </Button>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            {weatherStations.slice(0, 4).map((station) => (
              <div key={station.id} className="flex items-center justify-between p-4 bg-nkz-bg-secondary rounded-xl hover:bg-nkz-bg-secondary transition">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 bg-nkz-accent-soft text-nkz-accent-strong rounded-lg flex items-center justify-center">
                    <Cloud className="w-5 h-5" />
                  </div>
                  <div>
                    <h4 className="font-semibold text-nkz-text-primary">
                      {station.name || station.id}
                    </h4>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
