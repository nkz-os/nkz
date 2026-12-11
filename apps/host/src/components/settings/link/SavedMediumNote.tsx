import { useTranslation } from 'react-i18next';
import { LINK_KEY } from './linkText';
import { savedMedium, unusualMedia, type SavedObservation } from './medium';
import type { Parameter } from './outputRows';

const KEY = `${LINK_KEY}.edit.medium`;

export interface SavedMediumNoteProps {
  saved: SavedObservation;
  /** The parameters of the outputs to publish. */
  attributes: string[];
  parameters: Parameter[];
}

/** The medium a placed sensor was saved with: changing its outputs does not change it, so say when it may not fit. */
export function SavedMediumNote({ saved, attributes, parameters }: SavedMediumNoteProps) {
  const { t } = useTranslation();
  const medium = savedMedium(saved);
  const unusual = unusualMedia(saved, attributes, parameters);
  return (
    <div data-testid="edit-medium" className="space-y-1">
      {medium === null ? (
        <p className="text-sm text-nkz-warning-strong">{t(`${KEY}.none`)}</p>
      ) : (
        <p className="text-sm text-nkz-text-secondary">{t(`${KEY}.current`, { medium: t(`wizard.observation.medium_${medium}`) })}</p>
      )}
      {unusual.length > 0 && (
        <p className="text-sm text-nkz-warning-strong">{t(`${KEY}.unusual`, { parameters: unusual.join(', ') })}</p>
      )}
    </div>
  );
}
