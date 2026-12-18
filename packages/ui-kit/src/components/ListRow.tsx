/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

import React from 'react';
import { cn } from '../utils/cn';

export interface ListRowProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  /** Fixed-width slot before the content (icon, avatar). */
  leading?: React.ReactNode;
  /** Fixed-width slot after the content (badge, chevron). */
  trailing?: React.ReactNode;
  /**
   * Paints the chosen state and sets `aria-pressed`. When the row is an item
   * picked from a list rather than a toggle, pass the right ARIA state
   * yourself (for example `aria-pressed={undefined}` plus `aria-current`).
   */
  selected?: boolean;
}

/**
 * A full-width clickable row whose height follows its content.
 *
 * Use it wherever a whole line of a list, a search result or a collapsible
 * header is the click target. `Button` has a fixed height and centres its
 * content, so multi-line content inside it overlaps the neighbouring rows.
 *
 * Keyboard is the native button one (Tab, Enter, Space). It is not a listbox:
 * no arrow-key navigation.
 */
export function ListRow({
  leading,
  trailing,
  selected,
  className,
  children,
  type = 'button',
  ...props
}: ListRowProps) {
  return (
    <button
      type={type}
      aria-pressed={selected}
      className={cn(
        'flex w-full items-center gap-nkz-inline text-left',
        'min-h-[max(2.25rem,var(--nkz-control-min-h,0px))] px-nkz-stack py-nkz-inline',
        'text-nkz-sm text-nkz-text-primary',
        'transition-colors duration-nkz-fast hover:bg-nkz-surface-sunken',
        'focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-nkz-accent-base',
        'disabled:opacity-50 disabled:cursor-not-allowed',
        selected && 'bg-nkz-accent-soft',
        className
      )}
      {...props}
    >
      {leading !== undefined && <span className="flex shrink-0 items-center">{leading}</span>}
      <span className="min-w-0 flex-1">{children}</span>
      {trailing !== undefined && <span className="flex shrink-0 items-center">{trailing}</span>}
    </button>
  );
}
