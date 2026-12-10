import { useTranslation } from 'react-i18next';
import type { Point } from 'geojson';
import { Input } from '@nekazari/ui-kit';
import { ParentEntitySelector, type ParentEntity } from '@/components/EntityWizard/ParentEntitySelector';
import { PointCoordinateInputs } from '@/components/EntityWizard/PointCoordinateInputs';
import { LINK_KEY } from './linkText';

export const NAME_MAX = 200;
export const FIELD_LABEL = 'block text-sm font-medium text-nkz-text-primary mb-1';
const KEY = `${LINK_KEY}.place`;

export interface PlaceDetailsFieldsProps {
  name: string;
  onName: (name: string) => void;
  point: Point | null;
  onPoint: (point: Point | null) => void;
  onParcels: (parcels: ParentEntity[]) => void;
  parcels: ParentEntity[];
  disabled: boolean;
}

/** What only a first placement asks for: the name on the platform, the location and the parcels. */
export function PlaceDetailsFields({ name, onName, point, onPoint, parcels, onParcels, disabled }: PlaceDetailsFieldsProps) {
  const { t } = useTranslation();
  return (
    <>
      <div>
        <label htmlFor="place-name" className={FIELD_LABEL}>{t(`${KEY}.name`)}</label>
        <Input id="place-name" type="text" value={name} disabled={disabled} onChange={(e: React.ChangeEvent<HTMLInputElement>) => onName(e.target.value)} />
        {name.trim().length > NAME_MAX && <p role="alert" className="text-sm text-nkz-danger-strong mt-1">{t(`${KEY}.name_too_long`, { max: NAME_MAX })}</p>}
      </div>

      <PointCoordinateInputs geometry={point} onChange={onPoint} />

      <div>
        <span className={FIELD_LABEL}>{t(`${KEY}.parcels`)}</span>
        <ParentEntitySelector
          entityType="AgriParcel"
          multiple
          disabled={disabled}
          selectedParentIds={parcels.map((p) => p.id)}
          onSelect={() => undefined}
          onSelectMany={onParcels}
        />
        <p className="text-xs text-nkz-text-muted mt-1">{t('wizard.iot.parcels_hint')}</p>
      </div>
    </>
  );
}
