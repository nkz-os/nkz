import { useTranslation } from 'react-i18next';
import { Select } from '@nekazari/ui-kit';
import { ContextEditor, useFeatureOptions } from '@/components/EntityWizard/steps/ObservationFields';
import { contextForMedium, isMedium, MEDIA } from '@/utils/observationContext';
import { LINK_KEY } from './linkText';
import type { MediumChoice, OutputMedium, ResolvedMedium } from './medium';
import { FIELD_LABEL } from './PlaceDetailsFields';

const KEY = `${LINK_KEY}.place.medium`;
const SAME = 'same';

export interface MediumFieldsProps {
  /** The parameters of the outputs to publish. */
  attributes: string[];
  medium: ResolvedMedium;
  choice: MediumChoice;
  onChange: (choice: MediumChoice) => void;
  /** Parcels of the sensor: a structure or an enclosure is one of theirs. */
  parcelIds: string[];
  disabled: boolean;
}

/** What the sensor measures, and the outputs that measure something else. All of it in view before saving. */
export function MediumFields({ attributes, medium, choice, onChange, parcelIds, disabled }: MediumFieldsProps) {
  const { t } = useTranslation();
  const features = useFeatureOptions(parcelIds);
  const media = MEDIA.map((m) => ({ value: m as string, label: t(`wizard.observation.medium_${m}`) }));
  const setOutput = (attribute: string, value: OutputMedium) =>
    onChange({ ...choice, outputs: { ...choice.outputs, [attribute]: value } });

  return (
    <div className="space-y-3" data-testid="place-medium">
      <div>
        <span className={FIELD_LABEL}>{t(`${KEY}.title`)}</span>
        <div className="w-56" data-testid="medium-sensor">
          <Select
            size="sm"
            aria-label={t(`${KEY}.title`)}
            value={medium.sensor?.medium ?? ''}
            placeholder={t(`${KEY}.placeholder`)}
            disabled={disabled}
            onValueChange={(value) => {
              if (isMedium(value)) onChange({ ...choice, sensor: contextForMedium(value, medium.sensor) });
            }}
            options={media}
          />
        </div>
        <p className="text-xs text-nkz-text-muted mt-1">{t(`${KEY}.hint`)}</p>
      </div>
      {medium.sensor && (
        <ContextEditor
          testPrefix="medium"
          context={medium.sensor}
          features={features}
          onChange={(sensor) => onChange({ ...choice, sensor })}
        />
      )}
      {attributes.length > 1 && attributes.map((attribute) => {
        const own = medium.outputs[attribute];
        return (
          <div key={attribute} className="space-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm text-nkz-text-primary">{attribute}</span>
              <div className="w-56" data-testid={`medium-${attribute}`}>
                <Select
                  size="sm"
                  aria-label={`${attribute}: ${t(`${KEY}.title`)}`}
                  value={own?.medium ?? SAME}
                  disabled={disabled}
                  onValueChange={(value) => {
                    if (value === SAME) setOutput(attribute, SAME);
                    else if (isMedium(value)) setOutput(attribute, contextForMedium(value, own));
                  }}
                  options={[{ value: SAME, label: t('wizard.observation.override_same') }, ...media]}
                />
              </div>
            </div>
            {own && (
              <ContextEditor
                testPrefix={`medium-${attribute}`}
                context={own}
                features={features}
                onChange={(context) => setOutput(attribute, context)}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}
