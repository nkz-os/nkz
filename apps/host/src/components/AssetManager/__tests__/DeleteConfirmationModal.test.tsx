/** The deletion dialog: its confirmation word and every text follow the user's language. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import en from '../../../../public/locales/en/common.json';
import es from '../../../../public/locales/es/common.json';

let strings: Record<string, unknown> = en;
const lookup = (key: string): unknown =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], strings);
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({
    t: (key: string, params: Record<string, unknown> = {}) =>
      String(lookup(key) ?? key).replace(/\{\{(\w+)\}\}/g, (_m, name) => String(params[name])),
  }),
}));

import { DeleteConfirmationModal } from '../DeleteConfirmationModal';
import type { UnifiedAsset } from '@/types/assets';

const entity = { id: 'urn:ngsi-ld:Device:acme:d1', name: 'Probe', type: 'Device' } as unknown as UnifiedAsset;
const open = (onConfirm = vi.fn(async () => undefined)) => {
  render(<DeleteConfirmationModal isOpen entities={[entity]} onConfirm={onConfirm} onCancel={vi.fn()} />);
  return onConfirm;
};
const deleteButton = () => {
  const buttons = screen.getAllByRole('button');
  return buttons[buttons.length - 1] as HTMLButtonElement;
};

describe('DeleteConfirmationModal', () => {
  it('asks for the confirmation word of the language in use', () => {
    strings = en;
    const onConfirm = open();
    expect(screen.getByText('Confirm deletion')).toBeTruthy();
    expect(screen.getByText('You are about to delete 1 entities:')).toBeTruthy();
    const input = screen.getByPlaceholderText('DELETE');

    fireEvent.change(input, { target: { value: 'ELIMINAR' } });
    expect(deleteButton().disabled).toBe(true);

    fireEvent.change(input, { target: { value: 'DELETE' } });
    expect(deleteButton().disabled).toBe(false);
    fireEvent.click(deleteButton());
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('keeps the Spanish word in Spanish', () => {
    strings = es;
    open();
    expect(screen.getByText('Confirmar eliminación')).toBeTruthy();
    const input = screen.getByPlaceholderText('ELIMINAR');
    fireEvent.change(input, { target: { value: 'DELETE' } });
    expect(deleteButton().disabled).toBe(true);
    fireEvent.change(input, { target: { value: 'ELIMINAR' } });
    expect(deleteButton().disabled).toBe(false);
  });
});
