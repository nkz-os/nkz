import React from 'react';
import { useI18n } from '@/context/I18nContext';
import { getNGSIValue, type NGSIProperty } from '@/types/ngsi-ld';
import { Model3DUploader } from '@/components/EntityWizard/Model3DUploader';
import { useEntityEditor } from '../EntityEditorContext';
import { AttributeField } from '../AttributeField';
import { getSchemasForType } from '../attributeSchemas';
import { rotationOf } from '@/utils/modelRotation';

/** The model, its scale and its rotation are edited together, as the wizard does. */
const MODEL_KEYS = ['ref3DModel', 'modelScale', 'modelRotation'];

export const VisualSection: React.FC = () => {
  const { t } = useI18n();
  const { formState, setField, entityType } = useEntityEditor();
  const schemas = getSchemasForType(entityType).filter(s => s.section === 'visual');
  if (schemas.length === 0) return null;

  const hasModel = schemas.some(s => s.key === 'ref3DModel');
  const value = (key: string): unknown => {
    const attr: unknown = formState.attributes[key];
    if (attr === undefined || attr === null) return undefined;
    return typeof attr === 'object' ? getNGSIValue(attr) ?? undefined : attr;
  };
  const modelUrl = value('ref3DModel');
  const scale = value('modelScale');
  const setProperty = (key: string, v: NGSIProperty['value']) => setField(key, { type: 'Property', value: v });

  return (
    <details className="border border-nkz-border rounded-lg">
      <summary className="px-4 py-3 bg-nkz-bg-secondary cursor-pointer text-sm font-semibold text-nkz-text-secondary hover:bg-nkz-bg-secondary rounded-lg">
        {t('editor.section.visual') || 'Visualización'}
      </summary>
      <div className="p-4 grid grid-cols-1 md:grid-cols-2 gap-4">
        {schemas.filter(s => !hasModel || !MODEL_KEYS.includes(s.key)).map(schema => (
          <AttributeField
            key={schema.key}
            schema={schema}
            value={formState.attributes[schema.key]}
            onChange={attr => setField(schema.key, attr)}
          />
        ))}
        {hasModel && (
          <div className="md:col-span-2">
            <Model3DUploader
              currentModelUrl={typeof modelUrl === 'string' && modelUrl ? modelUrl : undefined}
              modelScale={typeof scale === 'number' && Number.isFinite(scale) ? scale : 1}
              modelRotation={rotationOf(value('modelRotation'))}
              onUpload={url => {
                setProperty('ref3DModel', url);
                if (scale === undefined) setProperty('modelScale', 1);
                if (value('modelRotation') === undefined) setProperty('modelRotation', [0, 0, 0]);
              }}
              onScaleChange={s => setProperty('modelScale', s)}
              onRotationChange={r => setProperty('modelRotation', r)}
              onRemove={() => MODEL_KEYS.forEach(k => setField(k, undefined))}
            />
          </div>
        )}
      </div>
    </details>
  );
};
