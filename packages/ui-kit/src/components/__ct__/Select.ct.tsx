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

// The overlay layers that exist in the product, each as a literal class so Tailwind generates it:
// side panels (rail), the entity wizard (z-50), the settings dialogs (z-[110]) and the token modal layer.
// The ui-kit Modal (hard-coded 9998/9999) is not covered here.
const OVERLAYS: { name: string; className: string; zIndex: number }[] = [
  { name: 'rail (30)', className: 'z-nkz-rail', zIndex: 30 },
  { name: 'z-50 (entity wizard)', className: 'z-50', zIndex: 50 },
  { name: 'z-[110] (settings dialogs)', className: 'z-[110]', zIndex: 110 },
  { name: 'modal (1000)', className: 'z-nkz-modal', zIndex: 1000 },
];

for (const overlay of OVERLAYS) {
  test(`Select — inside a fixed overlay at ${overlay.name}, the list opens above it and an option can be picked`, async ({ mount, page }) => {
    const picked: string[] = [];
    // Radix turns pointer events off outside an open list, which would hide a list painted underneath
    // from any hit test; pointer-events-auto on the overlay keeps the test sensitive to the paint order.
    await mount(
      <div
        data-testid="overlay"
        className={`pointer-events-auto fixed inset-0 ${overlay.className} flex items-center justify-center bg-black/40`}
      >
        <div className="pointer-events-auto w-64 rounded bg-white p-4">
          <Select value="" onValueChange={(v) => picked.push(v)} options={OPTIONS.slice(0, 5)} placeholder="Pick" />
        </div>
      </div>,
    );
    // The class must really produce the layer in this page, or the case proves nothing.
    expect(await page.getByTestId('overlay').evaluate((el) => getComputedStyle(el).zIndex)).toBe(String(overlay.zIndex));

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
}

test('Select — the list sits below the toast layer', async ({ mount, page }) => {
  await mount(<Select value="" onValueChange={() => {}} options={OPTIONS.slice(0, 5)} placeholder="Pick" />);
  await page.getByRole('combobox').click();
  await expect(page.getByRole('listbox')).toBeVisible();

  // A toast-layer element covering the whole page, added after the list opened.
  const hitIsToast = await page.evaluate(() => {
    const toast = document.createElement('div');
    toast.id = 'toast-layer';
    toast.style.cssText = 'position:fixed;inset:0;pointer-events:auto;z-index:var(--nkz-z-toast)';
    document.body.appendChild(toast);
    const r = document.querySelector('[role="listbox"]')!.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return hit === toast;
  });
  expect(hitIsToast).toBe(true);
});
