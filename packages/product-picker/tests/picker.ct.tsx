import { expect, test, type MountResult } from '@playwright/experimental-ct-react';
import { Harness, type HarnessProps } from './Harness';

type Page = ReturnType<MountResult['page']>;

const name = (page: Page) => page.getByRole('combobox', { name: 'Producto' });
const number = (page: Page) => page.getByLabel(/Nº de registro/);
const value = async (page: Page) => JSON.parse(await page.getByTestId('value').innerText());
const ready = (page: Page) => expect(page.getByTestId('status')).toHaveText('ready');

test('choosing with the keyboard fixes name and number, and the button empties both', async ({ mount, page }) => {
  await mount(<Harness />);
  await ready(page);
  await name(page).pressSequentially('cobre nordox 75');
  await expect(page.getByRole('option')).toHaveCount(1);
  await expect(name(page)).toHaveAttribute('aria-expanded', 'true');
  await page.keyboard.press('ArrowDown');
  const active = await name(page).getAttribute('aria-activedescendant');
  await expect(page.locator(`[id="${active}"]`)).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('Enter');
  expect(await value(page)).toEqual({ name: 'COBRE NORDOX 75 WG', number: '22560' });
  await expect(name(page)).toHaveCount(0);
  const change = page.getByRole('button', { name: /Cambiar producto/ });
  await expect(change).toBeFocused();
  await change.click();
  expect(await value(page)).toEqual({ name: '', number: '' });
  await expect(name(page)).toBeFocused();
});

test('the options appear by themselves when the catalogue arrives after the last key', async ({ mount, page }) => {
  await mount(<Harness delay={1200} />);
  await name(page).pressSequentially('arges');
  await expect(page.getByText('Cargando el catálogo')).toBeVisible();
  await expect(page.getByText('Ningún producto coincide')).toHaveCount(0);
  await expect(page.getByRole('option', { name: /ARGES/ })).toBeVisible();
});

test('Enter without a row marked chooses nothing, and a name a letter away is never taken', async ({ mount, page }) => {
  await mount(<Harness />);
  await ready(page);
  await name(page).pressSequentially('argoz');
  await expect(page.getByRole('group', { name: /Parecidos/ })).toBeVisible();
  await page.keyboard.press('Enter');
  expect(await value(page)).toEqual({ name: 'argoz', number: '' });
  await expect(page.getByText(/Falta el nº de registro/)).toBeVisible();
});

test('a press on a row chooses it', async ({ mount, page, isMobile }) => {
  await mount(<Harness />);
  await ready(page);
  await (isMobile ? name(page).tap() : name(page).click());
  await name(page).pressSequentially('nordox');
  const row = page.getByRole('option', { name: /22560/ });
  expect((await row.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await (isMobile ? row.tap() : row.click());
  expect(await value(page)).toEqual({ name: 'COBRE NORDOX 75 WG', number: '22560' });
  const change = (await page.getByRole('button', { name: /Cambiar producto/ }).boundingBox())!;
  expect(Math.min(change.width, change.height)).toBeGreaterThanOrEqual(44);
});

test('the number first and the name after: saved together', async ({ mount, page }) => {
  await mount(<Harness />);
  await ready(page);
  await number(page).pressSequentially('98765');
  await name(page).pressSequentially('Semilla importada');
  await page.getByRole('button', { name: 'Guardar' }).click();
  await expect(page.getByTestId('saved')).toHaveText(JSON.stringify({ name: 'Semilla importada', number: '98765' }));
  await expect(page.getByText(/no consta en el catálogo del MAPA/)).toBeVisible();
});

test('a name edited after its number is never saved with it, and undo brings it back', async ({ mount, page }) => {
  await mount(<Harness initial={{ name: 'Producto uno', number: '98765' }} />);
  await ready(page);
  await name(page).fill('Producto dos');
  await page.getByRole('button', { name: 'Guardar' }).click();
  await expect(page.getByTestId('saved')).toHaveText(JSON.stringify({ name: 'Producto dos', number: '' }));
  await page.getByRole('button', { name: 'Deshacer' }).click();
  expect(await value(page)).toEqual({ name: 'Producto dos', number: '98765' });
});

test('the first tap on Save with the list open saves what is written', async ({ mount, page, isMobile }) => {
  test.skip(!isMobile, 'with a finger');
  await mount(<Harness />);
  await ready(page);
  await name(page).tap();
  await name(page).pressSequentially('cobre');
  await expect(page.getByRole('option').first()).toBeVisible();
  await page.getByRole('button', { name: 'Guardar' }).tap();
  await expect(page.getByTestId('saved')).toHaveText(JSON.stringify({ name: 'cobre', number: '' }));
  await expect(page.getByRole('option')).toHaveCount(0);
  await expect(page.getByText(/Falta el nº de registro/)).toBeVisible();
});

test('a number of another product is said, and its product is one press away', async ({ mount, page }) => {
  await mount(<Harness initial={{ name: 'Argos', number: 'ES-00849' }} />);
  await ready(page);
  await expect(page.getByText('El número ES-00849 es de 0302445.')).toBeVisible();
  await page.getByRole('button', { name: 'Usar 0302445' }).click();
  expect(await value(page)).toEqual({ name: '0302445', number: 'ES-00849' });
});

test('a number typed short is saved as the register writes it', async ({ mount, page }) => {
  await mount(<Harness />);
  await ready(page);
  await name(page).fill('algo');
  await number(page).fill('849');
  await page.getByRole('button', { name: 'Guardar' }).click();
  await expect(page.getByTestId('saved')).toContainText('"number":"ES-00849"');
});

test('a failed load is not «no results»: it says so, typing goes on and trying again recovers', async ({ mount, page }) => {
  await mount(<Harness failures={1} />);
  await expect(page.getByText(/No se ha podido cargar el catálogo/)).toBeVisible();
  await name(page).pressSequentially('arges');
  await expect(page.getByText('Ningún producto coincide')).toHaveCount(0);
  await page.getByRole('button', { name: 'Reintentar' }).click();
  await ready(page);
  await name(page).click();
  await expect(page.getByRole('option', { name: /ARGES/ })).toBeVisible();
});

test('the copy kept by the browser serves without the server, and says its day', async ({ mount, page }) => {
  const first = await mount(<Harness />);
  await ready(page);
  await page.waitForTimeout(300);
  await first.unmount();
  await mount(<Harness failures={9} />);
  await expect(page.getByText(/se usa la copia del/)).toBeVisible();
  await name(page).fill('arges');
  await expect(page.getByRole('option', { name: /ARGES/ })).toBeVisible();
});

test('the list is whole inside a dialog that cuts, and Escape closes only the list', async ({ mount, page }) => {
  await mount(<Harness dialog />);
  await ready(page);
  await name(page).pressSequentially('cobre');
  await expect(page.getByRole('option')).toHaveCount(20);
  for (let i = 0; i < 17; i += 1) await page.keyboard.press('ArrowDown');
  const active = page.locator('[role=option][aria-selected=true]');
  await expect(active).toBeInViewport({ ratio: 0.9 });
  await page.keyboard.press('Escape');
  await expect(page.getByRole('option')).toHaveCount(0);
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByText('dialog closed')).toBeVisible();
});

test('used and crop groups come in order, and a retired one says its sale limit', async ({ mount, page }) => {
  await mount(<Harness crop="c" coverage={{ autorizados: ['21082'], dudosos: ['ES-00170'] }} used={[{ name: 'ActiSeal IT', number: 'ES-00611' }]} />);
  await ready(page);
  await name(page).pressSequentially('actiseal i');
  await expect(page.getByRole('group').first()).toHaveAccessibleName('Ya usados');
  await expect(page.getByRole('option').first()).toContainText('sin uso en este cultivo');
  await expect(page.getByRole('group', { name: 'Autorizados para el cultivo' }).getByRole('option')).toContainText('21082');
  await name(page).fill('25558');
  await expect(page.getByRole('option')).toContainText(/Cancelado · venta hasta .*2027/);
});

// What arrives while the list is open orders it again: the second product of «cobre nordox» becomes the first.
const arrive = async (page: Page) => {
  await page.evaluate(() => { window.dispatchEvent(new Event('arrive')); });
  await expect(page.getByRole('option').first()).toContainText('22560');
};
const LATE: { what: string; props: HarnessProps }[] = [
  { what: 'the products of the crop', props: { late: 'coverage', crop: 'c', coverage: { autorizados: ['22560'], dudosos: [] } } },
  { what: 'the used products', props: { late: 'used', used: [{ name: 'COBRE NORDOX 75 WG', number: '22560' }] } },
];

for (const { what, props } of LATE) {
  test(`${what} arriving late: Enter takes the product marked, wherever it is now`, async ({ mount, page }) => {
    await mount(<Harness {...props} />);
    await ready(page);
    await name(page).pressSequentially('cobre nordox');
    await page.keyboard.press('ArrowDown');
    const marked = page.locator('[role=option][aria-selected=true]');
    await expect(marked).toContainText('ES-01053');
    await arrive(page);
    await expect(marked).toContainText('ES-01053');
    await page.keyboard.press('Enter');
    expect(await value(page)).toEqual({ name: 'COBRE NORDOX 50', number: 'ES-01053' });
  });

  test(`${what} arriving during a press: never the product that takes its place`, async ({ mount, page, isMobile }) => {
    await mount(<Harness {...props} />);
    await ready(page);
    await name(page).pressSequentially('cobre nordox');
    const before = (await page.getByRole('option', { name: /ES-01053/ }).boundingBox())!;
    const [x, y] = [before.x + 30, before.y + before.height / 2];
    // The place pressed must now hold the other product: otherwise this test proves nothing.
    const arriveUnderThePress = async () => {
      await arrive(page);
      const now = (await page.getByRole('option', { name: /22560/ }).boundingBox())!;
      expect(now.y < y && y < now.y + now.height).toBe(true);
    };
    if (isMobile) {
      const cdp = await page.context().newCDPSession(page);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
      await arriveUnderThePress();
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    } else {
      await page.mouse.move(x, y);
      await page.mouse.down();
      await arriveUnderThePress();
      await page.mouse.up();
    }
    await page.waitForTimeout(400);
    expect(await value(page)).toEqual({ name: 'cobre nordox', number: '' });
    // And the next press, with the list still, works.
    const row = page.getByRole('option', { name: /ES-01053/ });
    await (isMobile ? row.tap() : row.click());
    expect(await value(page)).toEqual({ name: 'COBRE NORDOX 50', number: 'ES-01053' });
  });
}

test('a new catalogue without the product marked: the mark goes and Enter chooses nothing', async ({ mount, page }) => {
  await mount(<Harness late="catalogue" gone="ES-01053" />);
  await ready(page);
  await name(page).pressSequentially('cobre nordox');
  await page.keyboard.press('ArrowDown');
  await expect(page.locator('[role=option][aria-selected=true]')).toContainText('ES-01053');
  await arrive(page);
  await expect(page.locator('[role=option][aria-selected=true]')).toHaveCount(0);
  await page.keyboard.press('Enter');
  expect(await value(page)).toEqual({ name: 'cobre nordox', number: '' });
});

test('a press released outside the list does not spoil the next click without a press', async ({ mount, page, isMobile }) => {
  test.skip(isMobile, 'a mouse gesture');
  await mount(<Harness />);
  await ready(page);
  await name(page).pressSequentially('cobre nordox');
  const row = (await page.getByRole('option', { name: /ES-01053/ }).boundingBox())!;
  await page.mouse.move(row.x + 30, row.y + row.height / 2);
  await page.mouse.down();
  await page.mouse.move(row.x + 30, 2);
  await page.mouse.up();
  expect(await value(page)).toEqual({ name: 'cobre nordox', number: '' });
  await page.waitForTimeout(700);
  // As a screen reader does it: a click and no pointer.
  await page.getByRole('option', { name: /22560/ }).evaluate((el: HTMLElement) => el.click());
  expect(await value(page)).toEqual({ name: 'COBRE NORDOX 75 WG', number: '22560' });
});

test('the form emptied from outside empties the field', async ({ mount, page }) => {
  await mount(<Harness initial={{ name: 'ARGES', number: '13248' }} />);
  await ready(page);
  await expect(page.getByRole('button', { name: /Cambiar producto: ARGES/ })).toBeVisible();
  await page.getByRole('button', { name: 'Vaciar' }).click();
  await expect(name(page)).toHaveValue('');
});

test('a key answers in less than 50 ms on a slow processor', async ({ mount, page, browserName }) => {
  test.skip(browserName !== 'chromium', 'only Chromium can slow the processor down');
  await mount(<Harness />);
  await ready(page);
  await name(page).click();
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 });
  // From the key to the list drawn and laid out.
  const press = (query: string) => name(page).evaluate((el: HTMLInputElement, text: string) => {
    const start = performance.now();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el, text);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    return new Promise<number>((resolve) => {
      queueMicrotask(() => { void document.body.offsetHeight; resolve(performance.now() - start); });
    });
  }, query);
  const keys = ['cobre', 'glifozato', 'actiseal i', '849'].flatMap((q) => [...q].map((_, i) => q.slice(0, i + 1)));
  const passes: number[][] = [];
  for (let pass = 0; pass < 5; pass += 1) {
    passes.push([]);
    for (const key of keys) passes[pass]!.push(await press(key));
  }
  await expect(page.getByRole('option').first()).toContainText('ES-00849');
  // The middle one of five for each key: what the machine was doing besides does not count.
  const times = keys.map((key, k) => ({ key, ms: passes.map((p) => p[k]!).sort((a, b) => a - b)[2]! })).sort((a, b) => b.ms - a.ms);
  console.log(`per key, processor 4x slower: worst «${times[0]!.key}» ${times[0]!.ms.toFixed(1)} ms, median ${times[times.length >> 1]!.ms.toFixed(1)} ms; first pass worst ${Math.max(...passes[0]!).toFixed(1)} ms`);
  expect(times[0]!.ms).toBeLessThan(50);
});
