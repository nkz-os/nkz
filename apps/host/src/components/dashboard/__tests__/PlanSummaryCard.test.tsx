/** The expiration label sits on the card's coloured header: alert states must carry their own surface. */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));

import { PlanSummaryCard } from '../PlanSummaryCard';

const label = (key: string) => screen.getByText(key);

describe('PlanSummaryCard expiration label', () => {
  it('without expiration data stays light on the header and has no chip', () => {
    render(<PlanSummaryCard />);
    const el = label('dashboard.plan.no_expiration_data');
    expect(el.className).toContain('text-white');
    expect(el.className).not.toContain('bg-nkz-surface');
    expect(el.className).not.toContain('text-nkz-');
  });

  it.each([
    ['expired', 0, 'dashboard.plan.expired', 'text-nkz-danger-strong'],
    ['one day left', 1, 'dashboard.plan.expires_one', 'text-nkz-danger-strong'],
    ['three days left', 3, 'dashboard.plan.expires_other', 'text-nkz-danger-strong'],
    ['seven days left', 7, 'dashboard.plan.expires_other', 'text-nkz-warning-strong'],
  ])('%s: tone on a surface chip', (_name, days, key, tone) => {
    render(<PlanSummaryCard daysRemaining={days} />);
    const el = label(key);
    expect(el.className).toContain(tone);
    expect(el.className).toContain('bg-nkz-surface');
  });

  it('more than a week left: plain white, no chip', () => {
    render(<PlanSummaryCard daysRemaining={30} />);
    const el = label('dashboard.plan.expires_other');
    expect(el.className).toContain('text-white');
    expect(el.className).not.toContain('bg-nkz-surface');
  });

  it('never puts a theme text token straight on the header', () => {
    for (const days of [undefined, 0, 1, 3, 7, 30]) {
      const { container, unmount } = render(<PlanSummaryCard daysRemaining={days} />);
      const header = container.querySelector('.text-white') as HTMLElement;
      for (const el of Array.from(header.querySelectorAll('span'))) {
        const themed = /\btext-nkz-/.test(el.className);
        expect(themed && !el.className.includes('bg-nkz-surface')).toBe(false);
      }
      unmount();
    }
  });
});
