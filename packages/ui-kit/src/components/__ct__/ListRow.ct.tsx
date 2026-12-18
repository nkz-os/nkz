import { test, expect } from '@playwright/experimental-ct-react';
import { ListRow } from '../ListRow';

test('ListRow — two-line content grows the row and rows do not overlap', async ({ mount }) => {
  const component = await mount(
    <div style={{ width: 280 }}>
      <ListRow leading={<span data-testid="lead">A</span>}>
        <p>Ane Demo</p>
        <p>ane.demo@example.com</p>
      </ListRow>
      <ListRow>
        <p>A very long name that has to wrap onto a second line in a narrow list</p>
        <p>long.name@example.com</p>
      </ListRow>
      <ListRow>One line</ListRow>
    </div>,
    { hooksConfig: { profile: 'page' } },
  );
  const rows = component.locator('button');
  const boxes = [];
  for (let i = 0; i < 3; i++) boxes.push((await rows.nth(i).boundingBox())!);
  // Each row ends where the next begins: no overlap.
  expect(boxes[0].y + boxes[0].height).toBeLessThanOrEqual(boxes[1].y + 0.5);
  expect(boxes[1].y + boxes[1].height).toBeLessThanOrEqual(boxes[2].y + 0.5);
  // Content stays inside its own row.
  for (let i = 0; i < 2; i++) {
    const row = boxes[i];
    for (const p of await rows.nth(i).locator('p').all()) {
      const b = (await p.boundingBox())!;
      expect(b.y).toBeGreaterThanOrEqual(row.y - 0.5);
      expect(b.y + b.height).toBeLessThanOrEqual(row.y + row.height + 0.5);
    }
  }
  expect(boxes[1].height).toBeGreaterThan(boxes[2].height);
  expect(boxes[2].height).toBeGreaterThanOrEqual(36);
  // Left aligned: content starts next to the leading slot, not centred.
  const lead = (await component.getByTestId('lead').boundingBox())!;
  const first = (await rows.nth(0).locator('p').first().boundingBox())!;
  expect(first.x - (lead.x + lead.width)).toBeLessThan(16);
  expect(boxes[0].width).toBe(280);
});

test('ListRow — follows the control height variable, selected and keyboard', async ({ mount }) => {
  let clicks = 0;
  const component = await mount(
    <div style={{ width: 280, ['--nkz-control-min-h' as string]: '48px' }}>
      <ListRow selected onClick={() => { clicks += 1; }}>One line</ListRow>
      <ListRow disabled>Off</ListRow>
    </div>,
    { hooksConfig: { profile: 'page' } },
  );
  const row = component.locator('button').first();
  expect((await row.boundingBox())!.height).toBe(48);
  await expect(row).toHaveAttribute('aria-pressed', 'true');
  await expect(row).toHaveAttribute('type', 'button');
  await row.focus();
  await row.press('Enter');
  await row.press('Space');
  expect(clicks).toBe(2);
  await expect(component.locator('button').nth(1)).toBeDisabled();
});
