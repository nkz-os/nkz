import { test, expect } from '@playwright/experimental-ct-react';
import { Select } from '../Select';

const OPTIONS = Array.from({ length: 60 }, (_, i) => ({ value: `opt-${i}`, label: `Option ${i}` }));

test.use({ viewport: { width: 400, height: 400 } });

test('Select — a long list stays inside the viewport and its last option is reachable', async ({ mount, page }) => {
  const picked: string[] = [];
  await mount(
    <Select value="" onValueChange={(v) => picked.push(v)} options={OPTIONS} placeholder="Pick" />,
  );

  await page.getByRole('combobox').click();
  const listbox = page.getByRole('listbox');
  await expect(listbox).toBeVisible();

  const box = await listbox.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.y + box!.height).toBeLessThanOrEqual(400);

  const last = page.getByRole('option', { name: 'Option 59' });
  await last.scrollIntoViewIfNeeded();
  await last.click();
  expect(picked).toEqual(['opt-59']);
});

test('Select — arrows show which way the list can still scroll', async ({ mount, page }) => {
  await mount(<Select value="" onValueChange={() => {}} options={OPTIONS} placeholder="Pick" />);
  await page.getByRole('combobox').click();

  const up = page.locator('[data-direction="up"]');
  const down = page.locator('[data-direction="down"]');
  await expect(down).toBeVisible();
  await expect(up).toHaveCount(0);

  // Touch-like scroll: the focus stays on the first option. The list must stay at the bottom.
  const viewport = page.locator('[data-radix-select-viewport]');
  const bottom = await viewport.evaluate((el) => {
    el.scrollTop = el.scrollHeight;
    return el.scrollHeight - el.clientHeight;
  });
  await expect(up).toBeVisible();
  await expect(down).toHaveCount(0);
  expect(await viewport.evaluate((el) => el.scrollTop)).toBeGreaterThanOrEqual(bottom - 1);
});

test('Select — a short list shows no arrows', async ({ mount, page }) => {
  await mount(<Select value="" onValueChange={() => {}} options={OPTIONS.slice(0, 3)} placeholder="Pick" />);
  await page.getByRole('combobox').click();
  await expect(page.getByRole('listbox')).toBeVisible();
  await expect(page.locator('[data-direction]')).toHaveCount(0);
});

test('Select — inside a fixed overlay with a stacking order, the list opens above it and an option can be picked', async ({ mount, page }) => {
  const picked: string[] = [];
  // Same structure as the datalogger dialogs: a fixed full-screen overlay at z-[110] holding the Select.
  // Radix turns pointer events off outside an open list, which would hide a list painted underneath
  // from any hit test; pointer-events-auto on the overlay keeps the test sensitive to the paint order.
  await mount(
    <div className="pointer-events-auto fixed inset-0 z-[110] flex items-center justify-center bg-black/40">
      <div className="pointer-events-auto w-64 rounded bg-white p-4">
        <Select value="" onValueChange={(v) => picked.push(v)} options={OPTIONS.slice(0, 5)} placeholder="Pick" />
      </div>
    </div>,
  );

  await page.getByRole('combobox').click();
  const option = page.getByRole('option', { name: 'Option 2' });
  await expect(option).toBeVisible();

  // The option must be the topmost element at its own centre, not the dialog panel underneath.
  const topmostIsOption = await option.evaluate((el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return hit !== null && el.contains(hit);
  });
  expect(topmostIsOption).toBe(true);

  await option.click({ timeout: 2_000 });
  expect(picked).toEqual(['opt-2']);
});
