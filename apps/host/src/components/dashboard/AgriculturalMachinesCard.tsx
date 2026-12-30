import React from 'react';
import { Tractor, Plus } from 'lucide-react';
import type { AgriculturalMachine } from '@/types';
import { useI18n } from '@/context/I18nContext';
import { Button } from '@nekazari/ui-kit';

interface AgriculturalMachinesCardProps {
  machines: AgriculturalMachine[];
  canManageDevices: boolean;
  onOpenWizard: (entityType: string) => void;
}

export const AgriculturalMachinesCard: React.FC<AgriculturalMachinesCardProps> = ({ machines, canManageDevices, onOpenWizard }) => {
  const { t } = useI18n();
  return (
    <div className="bg-nkz-surface rounded-2xl shadow-lg overflow-hidden">
      <div className="bg-nkz-surface-sunken border-b border-nkz-border px-6 py-4">
        <h2 className="text-xl font-bold text-nkz-text-primary flex items-center gap-2">
          <Tractor className="w-6 h-6" />
          {t('dashboard.machines.title')}
        </h2>
      </div>

      <div className="p-6">
        {machines.length === 0 ? (
          <div className="text-center py-12">
            <Tractor className="w-16 h-16 text-nkz-border mx-auto mb-4" />
            <p className="text-nkz-muted mb-4">{t('dashboard.machines.no_machines')}</p>
            {canManageDevices && (
              <Button
                onClick={() => onOpenWizard('ManufacturingMachine')}
                className="px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition flex items-center gap-2 mx-auto"
              >
                <Plus className="w-4 h-4" />
                {t('dashboard.machines.add_machine')}
              </Button>
            )}
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-4 force-grid">
            {machines.slice(0, 4).map((machine) => (
              <div key={machine.id} className="bg-nkz-surface-sunken rounded-xl p-4 hover:shadow-md transition">
                <div className="flex items-center gap-2 mb-3">
                  <Tractor className="w-5 h-5 text-nkz-accent-strong" />
                  <span className="text-xs font-medium text-nkz-text-secondary truncate">
                    {machine.name?.value || machine.id}
                  </span>
                </div>
                {machine.operationType && (
                  <div className="mb-2">
                    <p className="text-sm font-semibold text-nkz-text-primary">
                      {typeof machine.operationType === 'string' ? machine.operationType : machine.operationType.value}
                    </p>
                    <p className="text-xs text-nkz-muted">{t('dashboard.machines.operation_type')}</p>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
