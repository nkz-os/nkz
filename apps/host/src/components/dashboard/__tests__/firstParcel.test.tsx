import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { showFirstParcelCard } from '../firstParcel';
import { FirstParcelCard } from '../FirstParcelCard';
import { ParcelsOverviewCard } from '../ParcelsOverviewCard';

vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));

describe('showFirstParcelCard', () => {
  const answeredEmpty = { isLoading: false, loaded: true, failed: false, parcels: 0 };

  it('shows when the list answered and is empty', () => {
    expect(showFirstParcelCard(answeredEmpty)).toBe(true);
  });

  it('never while loading, before an answer, after a failed read or with a parcel', () => {
    expect(showFirstParcelCard({ ...answeredEmpty, isLoading: true })).toBe(false);
    expect(showFirstParcelCard({ ...answeredEmpty, loaded: false })).toBe(false);
    expect(showFirstParcelCard({ ...answeredEmpty, failed: true })).toBe(false);
    expect(showFirstParcelCard({ ...answeredEmpty, parcels: 1 })).toBe(false);
  });
});

describe('first parcel actions', () => {
  it('the card button asks to create a parcel', () => {
    const onCreate = vi.fn();
    render(<FirstParcelCard onCreate={onCreate} />);
    expect(screen.getByRole('heading', { name: 'dashboard.first_parcel.title' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'dashboard.first_parcel.action' }));
    expect(onCreate).toHaveBeenCalledTimes(1);
  });

  it('the empty parcels card button does the same', () => {
    const onAdd = vi.fn();
    render(<ParcelsOverviewCard parcels={[]} onAdd={onAdd} />);
    fireEvent.click(screen.getByRole('button', { name: 'dashboard.add_parcel' }));
    expect(onAdd).toHaveBeenCalledTimes(1);
  });
});
