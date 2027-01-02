import React, { useEffect, useState } from 'react'
import { ChevronDown, ChevronRight, Layers } from 'lucide-react'
import CoreLayerToggles from '@/components/viewer/CoreLayerToggles'
import { useI18n } from '@/context/I18nContext'
import type { SubmenuSide } from './positionFlip'
import { Button } from '@nekazari/ui-kit';

const surfaceBase =
  'bg-nkz-surface border border-nkz-border shadow-lg'

interface CollapsibleGroupProps {
  storageKey: string
  defaultOpen: boolean
  title: string
  children: React.ReactNode
}

const CollapsibleGroup: React.FC<CollapsibleGroupProps> = ({
  storageKey,
  defaultOpen,
  title,
  children,
}) => {
  const [isOpen, setIsOpen] = useState<boolean>(() => {
    try {
      const v = localStorage.getItem(storageKey)
      return v === null ? defaultOpen : v === 'true'
    } catch {
      return defaultOpen
    }
  })
  useEffect(() => {
    try {
      localStorage.setItem(storageKey, String(isOpen))
    } catch {
      /* quota or private mode */
    }
  }, [storageKey, isOpen])
  return (
    <div className="py-1">
      <Button variant="ghost"
        type="button"
        onClick={() => setIsOpen(v => !v)}
        aria-expanded={isOpen}
        aria-label={title}
        className="w-full px-3 py-1 flex items-center justify-between text-nkz-text-muted hover:text-nkz-text-primary"
      >
        <span className="text-xs font-semibold uppercase tracking-wider">{title}</span>
        {isOpen ? (
          <ChevronDown className="w-3.5 h-3.5" />
        ) : (
          <ChevronRight className="w-3.5 h-3.5" />
        )}
      </Button>
      {isOpen && <div className="px-2 pt-1 pb-2 space-y-1">{children}</div>}
    </div>
  )
}

export interface LayersCascadeSubmenuProps {
  isOpen: boolean
  /** `inline`: below its button, inside the menu, where there is no room beside it. */
  side: SubmenuSide | 'inline'
  onMouseEnter: () => void
  onMouseLeave: () => void
}

export const LayersCascadeSubmenu: React.FC<LayersCascadeSubmenuProps> = ({
  isOpen,
  side,
  onMouseEnter,
  onMouseLeave,
}) => {
  const { t } = useI18n()
  const placeClass = side === 'inline'
    ? 'mx-2'
    : `absolute ${side === 'right' ? 'left-full top-0 ml-1' : 'right-full top-0 mr-1'} min-w-[280px] max-w-[340px] max-h-[calc(100vh-6rem)] overflow-y-auto rounded-xl ${surfaceBase}`

  if (side === 'inline' && !isOpen) return null
  return (
    <div
      role="region"
      aria-label={t('viewer.layersTitle')}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className={`${placeClass} transition-opacity duration-200 ${
        isOpen ? 'opacity-100' : 'opacity-0 pointer-events-none'
      }`}
    >
      {!isOpen ? null : (
        <>
          {/* Inline, its button just above already says so. */}
          {side !== 'inline' && (
            <div className="px-3 py-2 border-b border-nkz-border flex items-center gap-2 text-nkz-text-muted">
              <Layers className="w-4 h-4" />
              <span className="text-sm font-medium">{t('viewer.layersTitle')}</span>
            </div>
          )}

          <CollapsibleGroup
            storageKey="nkz.viewer.layersSubmenu.core.open"
            defaultOpen={true}
            title={t('viewer.layersGroupCore')}
          >
            <CoreLayerToggles />
          </CollapsibleGroup>

        </>
      )}
    </div>
  )
}

export default LayersCascadeSubmenu
