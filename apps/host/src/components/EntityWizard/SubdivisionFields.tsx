import { useWizard } from './WizardContext';
import { ParentEntitySelector } from './ParentEntitySelector';
import type { GeoAssetFormData } from './types';
import { Input } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

/* eslint-disable @typescript-eslint/no-explicit-any */
/** "Create as a subdivision of another element" and the choice of that parent. */
export function SubdivisionFields() {
  const { entityType, formData, updateFormData } = useWizard();
  const { t } = useI18n();
  if (!formData || formData.macroCategory !== 'assets') return null;
  const data = formData as GeoAssetFormData;

  return (
    <div>
      <div className="flex items-center gap-2 mb-3">
        <Input
          type="checkbox"
          id="isSubdivision"
          checked={data.isSubdivision}
          onChange={(e: any) => updateFormData({
            isSubdivision: e.target.checked,
            parentEntity: e.target.checked ? data.parentEntity : null,
          })}
          className="w-4 h-4 accent-green-600"
        />
        <label htmlFor="isSubdivision" className="text-sm font-medium text-nkz-text-primary">
          {t('wizard.asset.create_as_subdivision')}
        </label>
      </div>

      {data.isSubdivision && (
        <ParentEntitySelector
          selectedParentId={data.parentEntity?.id}
          onSelect={parent => updateFormData({ parentEntity: parent })}
          entityType={entityType ?? undefined}
        />
      )}
    </div>
  );
}
