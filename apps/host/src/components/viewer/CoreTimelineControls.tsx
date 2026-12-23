// =============================================================================
// Core Timeline Controls - Bottom-panel "Today" shortcut + photo window selector
// =============================================================================
// Renders a Today button (moves the shared cursor to today) and window buttons
// (7/30/90/All) that drive which field-photo markers are visible via
// ViewerContext. The cursor itself is moved on the time axis.

import React from 'react';
import { useTranslation } from 'react-i18next';
import { useViewer } from '@/context/ViewerContext';
import { snapToUtcDay } from '@nekazari/viewer-kit';
import { Button } from '@nekazari/ui-kit';
import { PHOTO_TAGS, type PhotoTag } from '@/utils/fieldPhotos';

const WINDOWS: { key: string; days: number | null }[] = [
    { key: 'viewer.fieldPhotos.window7', days: 7 },
    { key: 'viewer.fieldPhotos.window30', days: 30 },
    { key: 'viewer.fieldPhotos.window90', days: 90 },
    { key: 'viewer.fieldPhotos.windowAll', days: null },
];

export const CoreTimelineControls: React.FC = () => {
    const { t } = useTranslation();
    const { setCurrentDate, photoWindowDays, setPhotoWindowDays, photoTags, setPhotoTags } = useViewer();

    const toggleTag = (tag: PhotoTag) => {
        const next = new Set<PhotoTag>(photoTags ?? PHOTO_TAGS);
        if (next.has(tag)) next.delete(tag); else next.add(tag);
        // Every tag selected is the same as no filter.
        setPhotoTags(next.size === PHOTO_TAGS.length ? null : next);
    };

    return (
        <div className="flex items-center gap-4 px-4 w-full text-nkz-text-secondary">
            <Button
                type="button"
                onClick={() => setCurrentDate(new Date(snapToUtcDay(Date.now())))}
                className="px-2 py-1 text-xs rounded-lg transition-all bg-nkz-surface-sunken text-nkz-text-muted hover:bg-nkz-border"
            >
                {t('viewer.timeline.today')}
            </Button>

            <div className="flex items-center gap-2">
                <span className="text-xs text-nkz-text-muted">{t('viewer.fieldPhotos.window')}</span>
                {WINDOWS.map(w => (
                    <Button variant="ghost"
                        key={w.key}
                        type="button"
                        aria-pressed={photoWindowDays === w.days}
                        onClick={() => setPhotoWindowDays(w.days)}
                        className={`px-2 py-1 text-xs rounded-lg transition-all ${
                            photoWindowDays === w.days
                                ? 'bg-nkz-info-soft text-nkz-info border border-blue-200 dark:bg-blue-900 dark:text-blue-300 dark:border-blue-700'
                                : 'bg-nkz-surface-sunken text-nkz-text-muted hover:bg-nkz-border'
                        }`}
                    >
                        {t(w.key)}
                    </Button>
                ))}
            </div>

            <div className="flex items-center gap-2 flex-wrap">
                <span className="text-xs text-nkz-text-muted">{t('viewer.fieldPhotos.filterTags')}</span>
                <Button variant="ghost"
                    type="button"
                    aria-pressed={photoTags === null}
                    onClick={() => setPhotoTags(null)}
                    className={`px-2 py-1 text-xs rounded-lg transition-all ${
                            photoTags === null
                                ? 'bg-nkz-info-soft text-nkz-info border border-blue-200 dark:bg-blue-900 dark:text-blue-300 dark:border-blue-700'
                                : 'bg-nkz-surface-sunken text-nkz-text-muted hover:bg-nkz-border'
                        }`}>
                    {t('viewer.fieldPhotos.allTags')}
                </Button>
                {PHOTO_TAGS.map(tag => (
                    <Button variant="ghost"
                        key={tag}
                        type="button"
                        aria-pressed={photoTags === null || photoTags.has(tag)}
                        onClick={() => toggleTag(tag)}
                        className={`px-2 py-1 text-xs rounded-lg transition-all ${
                            photoTags === null || photoTags.has(tag)
                                ? 'bg-nkz-info-soft text-nkz-info border border-blue-200 dark:bg-blue-900 dark:text-blue-300 dark:border-blue-700'
                                : 'bg-nkz-surface-sunken text-nkz-text-muted hover:bg-nkz-border'
                        }`}>
                        {t(`viewer.fieldPhotos.tag.${tag}`)}
                    </Button>
                ))}
            </div>
        </div>
    );
};

export default CoreTimelineControls;
