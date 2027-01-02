import { expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

const viewer = vi.hoisted(() => ({ mapMode: 'VIEW', resetMapMode: vi.fn() }));
vi.mock('@/context/ViewerContext', () => ({ useViewer: () => viewer }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k }) }));

import { ModulePickBar } from '../ModulePickBar';

it('offers a way out only while a module holds the map', () => {
  const { rerender } = render(<ModulePickBar />);
  for (const mode of ['VIEW', 'DRAW_GEOMETRY', 'PICK_LOCATION']) {
    viewer.mapMode = mode;
    rerender(<ModulePickBar />);
    expect(screen.queryByRole('button')).toBeNull();
  }
  viewer.mapMode = 'MODULE_PICK';
  rerender(<ModulePickBar />);
  fireEvent.click(screen.getByRole('button', { name: 'cancel' }));
  expect(viewer.resetMapMode).toHaveBeenCalledTimes(1);
});
