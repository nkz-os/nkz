/**
 * An open sidebar never takes the whole screen: its width is capped to the
 * screen minus a margin, and where it cannot expand its toggle closes it.
 */
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { SidebarShell, nextSidebarState, shownSidebarWidth } from '../SidebarShell';

const labels = { openLabel: 'Open', expandLabel: 'Expand', closeLabel: 'Close' };

describe('SidebarShell on a narrow screen', () => {
  it('caps the open width to the screen minus the margin', () => {
    expect(shownSidebarWidth(380, 72)).toBe('min(380px, calc(100vw - 72px))');
    const { container } = render(
      <SidebarShell side="left" state="compact" onStateChange={() => {}} labels={labels}>x</SidebarShell>,
    );
    const root = container.firstElementChild as HTMLElement;
    // the DOM may reorder the calc() terms; the cap is what matters
    expect(root.style.width).toMatch(/^min\(380px, .*100vw.*\)$/);
    expect(root.style.width).toContain('72px');
    // min-width wins over width in CSS, so it must carry the same cap
    expect(root.style.minWidth).toBe(root.style.width);
  });

  it('keeps the three-step cycle by default', () => {
    expect(nextSidebarState('closed', true)).toBe('compact');
    expect(nextSidebarState('compact', true)).toBe('expanded');
    expect(nextSidebarState('expanded', true)).toBe('closed');
    const onStateChange = vi.fn();
    render(<SidebarShell side="left" state="compact" onStateChange={onStateChange} labels={labels}>x</SidebarShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Expand' }));
    expect(onStateChange).toHaveBeenCalledWith('expanded');
  });

  it('closes an open panel in one step when it cannot expand', () => {
    expect(nextSidebarState('closed', false)).toBe('compact');
    expect(nextSidebarState('compact', false)).toBe('closed');
    expect(nextSidebarState('expanded', false)).toBe('closed');
    const onStateChange = vi.fn();
    render(
      <SidebarShell side="left" state="compact" expandable={false} onStateChange={onStateChange} labels={labels}>x</SidebarShell>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(onStateChange).toHaveBeenCalledWith('closed');
  });

  it('tells assistive technology whether the panel is open', () => {
    const { rerender } = render(<SidebarShell side="left" state="closed" onStateChange={() => {}} labels={labels}>x</SidebarShell>);
    expect(screen.getByRole('button', { name: 'Open' }).getAttribute('aria-expanded')).toBe('false');
    rerender(<SidebarShell side="left" state="compact" onStateChange={() => {}} labels={labels}>x</SidebarShell>);
    expect(screen.getByRole('button', { name: 'Expand' }).getAttribute('aria-expanded')).toBe('true');
  });

  it('moves the focus to the toggle when the panel is closed from outside with the focus in it', () => {
    const shell = (state: 'compact' | 'closed') => (
      <SidebarShell side="left" state={state} onStateChange={() => {}} labels={labels}><button>inside</button></SidebarShell>
    );
    const { rerender } = render(shell('compact'));
    screen.getByRole('button', { name: 'inside' }).focus();
    rerender(shell('closed'));
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Open' }));
  });

  it('leaves the focus alone when it was not in the panel', () => {
    const outside = document.createElement('button');
    document.body.appendChild(outside);
    const shell = (state: 'compact' | 'closed') => (
      <SidebarShell side="left" state={state} onStateChange={() => {}} labels={labels}><button>inside</button></SidebarShell>
    );
    const { rerender } = render(shell('compact'));
    outside.focus();
    rerender(shell('closed'));
    expect(document.activeElement).toBe(outside);
    outside.remove();
  });
});
