import { test as base, expect, type Page } from '@playwright/test';
import { AUTH_STATE_PATH } from './global.setup';

/**
 * Page-level visual regression baseline for the host app.
 *
 * Complements the component-level nets in ui-kit/viewer-kit with full-page
 * screenshots of the key authenticated screens, in both themes. This exists
 * to catch regressions from the upcoming theme-engine rework, which touches
 * every page — a component-level net alone doesn't cover page composition,
 * layout, or cross-component theme interaction.
 *
 * Determinism sources neutralised (see report for the full rationale):
 *   1. Theme forced via localStorage['nekazari-theme'] in an init script,
 *      set before the app boots — bypasses 'system' theme resolution
 *      (prefers-color-scheme) entirely, so it doesn't depend on whatever
 *      color scheme the OS/browser/CI runner happens to report.
 *   2. Clock frozen (page.clock) before navigation — TenantInfoWidget runs
 *      `setInterval(() => setTime(new Date()), 1000)` unconditionally on
 *      /dashboard; without freezing, the displayed clock (and any other
 *      `new Date()` read) ticks between runs and the screenshot never
 *      matches itself twice.
 *   3. CSS animations/transitions collapsed to ~0 duration via an injected
 *      stylesheet — spinners (`animate-spin`), pulsing "live" indicators
 *      (`animate-pulse`) and hover/focus transitions otherwise land on a
 *      different frame every capture.
 *   4. The Cesium WebGL globe canvas (unified viewer + entity wizard, which
 *      renders on top of it) hidden via `visibility: hidden` — it renders
 *      continuously (tile loads, easing, atmosphere shading), so raw canvas
 *      pixels are never stable. Playwright's `mask` option was tried first
 *      and rejected: it paints an opaque box at the element's full-page
 *      bounding rect regardless of stacking order, which blotted out the
 *      wizard modal and viewer chrome rendered on top of the canvas.
 *   5. Chromium launched with --disable-gpu (playwright.config.ts) plus a
 *      10px crop on the viewer/entity-wizard capture edge — even in
 *      software rendering, those two screens (full-bleed near-black
 *      background flush against the viewport edge) showed a handful of
 *      1-LSB pixel drifts at the four corners/edges between runs, a
 *      Chromium compositor antialiasing artifact, not app content. Cropping
 *      it out is cheaper and more honest than loosening the comparison.
 *
 * Known local-stack gaps (not app bugs): the dashboard's weather/sensor/
 * robot widgets and the module-federation remote slot 404/502/504 locally.
 * (the weather one is answered by the test, see noWeatherPlaceConfigured).
 * Those error states are captured as-is — they are deterministic (same
 * request, same failure, every run) so they're valid baseline content; see
 * the report for exactly which regions they occupy. The exceptions are
 * admin's users-list error alert, whose text carries the upstream HTTP status
 * (502/503/504, whichever the stack answers that run), and the dashboard's two
 * "last refreshed" timestamps, which carry the server's wall-clock time — they
 * are masked, see adminUsersErrorMask and dashboardTimestampsMask.
 */

// Opt-in fixture for the Cesium-backed tests: guarantees teardownCesium runs
// after the test body whether it passed, failed or timed out. Fixture teardown
// runs for all three outcomes and before the `page` fixture it depends on is
// closed, so the GL context is released while the page still exists. A teardown
// failure is reported as its own error next to the test's, never swallowed and
// never replacing it. Tests that do not request it are unaffected.
const test = base.extend<{ cesiumTeardown: void }>({
  // The second argument is Playwright's "run the test now" callback. It is
  // called `run`, not the conventional `use`, because eslint's react-hooks rule
  // mistakes any `use(...)` call for a React hook.
  cesiumTeardown: async ({ page }, run) => {
    await run();
    await teardownCesium(page);
  },
});

test.use({ storageState: AUTH_STATE_PATH });

type ThemeName = 'light' | 'dark';
const THEMES: ThemeName[] = ['light', 'dark'];

const FROZEN_TIME = new Date('2026-01-01T09:00:00.000Z');

// Viewer/entity-wizard are fixed-height (non-scrolling) command-center
// layouts, exactly viewport-sized — crop a margin off all four edges to
// dodge the corner/edge antialiasing drift (see note 5 above).
const VIEWPORT = { width: 1280, height: 720 };
const EDGE_CROP = 10;
const CROPPED_CLIP = {
  x: EDGE_CROP,
  y: EDGE_CROP,
  width: VIEWPORT.width - EDGE_CROP * 2,
  height: VIEWPORT.height - EDGE_CROP * 2,
};

// The two Cesium-backed screens (unified viewer, entity wizard) pay a cold-start
// cost the other pages don't: Cesium itself and the module-federation remotes
// behind the viewer slots.
// Observed on CI: the first attempt of each overran the old 60s per-test cap while
// the retry finished in about 4-11s. The per-test cap is raised for those
// tests only (the global default stays as configured), and the readiness waits
// below get their own explicit budget so a genuine hang still fails with a named
// step rather than the bare test timeout.
const CESIUM_TEST_TIMEOUT = 90_000;
const CESIUM_READY_TIMEOUT = 60_000;

async function prepare(page: Page, theme: ThemeName, opts: { hideCanvas?: boolean } = {}) {
  await page.clock.install({ time: FROZEN_TIME });

  await page.addInitScript((t) => {
    window.localStorage.setItem('nekazari-theme', t);
  }, theme);

  await page.addInitScript((hideCanvas) => {
    const style = document.createElement('style');
    style.setAttribute('data-visual-net', 'freeze-animations');
    style.textContent = `
      *, *::before, *::after {
        animation-duration: 0.001ms !important;
        animation-delay: -0.001ms !important;
        animation-iteration-count: 1 !important;
        transition-duration: 0.001ms !important;
        transition-delay: 0s !important;
        scroll-behavior: auto !important;
        caret-color: transparent !important;
      }
      ${hideCanvas ? `
      /* Cesium's WebGL globe renders continuously (tile loads, easing,
         atmosphere shading) — CSS animation-freeze doesn't touch canvas
         pixel content, so no two captures are ever pixel-identical.
         Hiding it (layout box preserved, so surrounding chrome doesn't
         reflow) neutralises it at the source. Note: Playwright's own
         'mask' option was tried first and rejected — it paints an opaque
         box at the element's full-page bounding rect regardless of
         stacking order, which blots out the wizard modal and viewer
         chrome rendered *on top* of the (full-viewport) canvas. */
      canvas { visibility: hidden !important; }
      ` : ''}
    `;
    document.addEventListener('DOMContentLoaded', () => document.head.appendChild(style));
  }, opts.hideCanvas ?? false);
}

// CesiumMap creates a real WebGL context on mount even with the canvas
// hidden via CSS (visibility doesn't stop it rendering). Its cleanup effect
// calls viewer.destroy() on unmount, but Playwright's own context teardown
// between tests doesn't wait for that React unmount to run — leaving a live
// GL context that intermittently breaks the *next* test's CDP screenshot
// capture with "Protocol error (Page.captureScreenshot): Unable to capture
// screenshot" (reproduced consistently: entity-wizard → admin, worker
// reused). Navigating away first forces the unmount/destroy synchronously
// before the test ends, so the next test in the worker starts clean. Run via the
// `cesiumTeardown` fixture above, so it also happens when the test body fails.
async function teardownCesium(page: Page) {
  await page.goto('about:blank');
}

// A navigation that begins while a barrier is mid-flight (the app's own
// redirects, a late reload) tears down the execution context the barrier's
// `page.evaluate` is running in, and Playwright rejects it with "Execution
// context was destroyed, most likely because of a navigation". That says
// nothing about the page under test — it only means the barrier measured a
// document that no longer exists. Re-running it against the new document, once,
// after the load settles is the correct response. Anything else (a real
// timeout, a script error) is not this condition and is rethrown untouched, and
// a second destruction is rethrown too: a page that keeps navigating is a
// real failure, not something to paper over.
function isContextDestroyedByNavigation(err: unknown): boolean {
  return err instanceof Error && err.message.includes('Execution context was destroyed');
}

async function retryOnceAfterNavigation(page: Page, step: () => Promise<void>) {
  try {
    await step();
  } catch (err) {
    if (!isContextDestroyedByNavigation(err)) throw err;
    await page.waitForLoadState('networkidle');
    await step();
  }
}

// `networkidle` only proves the network is quiet — it says nothing about
// whether React has committed (and painted) the render that resulted from
// the last response. Every async panel in this app (dashboard widgets,
// admin's user/activation tables, and every settings credential/risk/module
// panel: RiskAlertSubscriptions, RiskWebhooksPanel, ModuleVisibilitySettings,
// CopernicusCredentials, ExternalApiCredentials, TenantUsersManagement, the
// Entities page list, plus the entity wizard and SlotRenderer's lazy-loaded
// widgets) gates its content behind a `loading`/`isLoading` boolean that
// renders a spinner — a `Loader2`/`RefreshCw`/`RefreshCcw` icon or a bare
// `<div>`, always carrying Tailwind's `animate-spin` class — and swaps it
// for real content once the fetch's try/finally resolves `loading`. That
// class is this app's one reliable, page-wide "still loading" signal:
// there is no `aria-busy` anywhere in src/, and the one dedicated
// `role="status"` component (src/components/loading/Skeleton.tsx) is
// defined but not imported by any page or panel.
//
// `animate-pulse` was deliberately left out of this check. It's used for
// two unrelated things in this codebase: genuine loading skeletons (e.g.
// TenantInfoWidget's forecast placeholder, gated on its own `loading`
// state and fine), and decorative "live/connected" status dots (e.g.
// CoreContextPanel, TelemetryRealtime) that pulse forever while
// connected — never a "still loading" signal. Worse, on the dashboard,
// WeatherAgroPanel's ParcelAgroStatus rows render an `animate-pulse`
// skeleton gated on an IntersectionObserver `isVisible` flag, not on a
// data fetch: a row that never scrolls into the viewport keeps pulsing
// indefinitely, so waiting for zero `.animate-pulse` elements would hang
// instead of settle.
async function waitForNoSpinners(page: Page, timeout = 10_000) {
  // All three barriers (spinner gate, fonts, paint) measure the *current*
  // document, so they are retried together — not individually — if a navigation
  // replaces it mid-way (see retryOnceAfterNavigation).
  await retryOnceAfterNavigation(page, async () => {
    await page.waitForFunction(
      () => document.querySelectorAll('.animate-spin').length === 0,
      undefined,
      { timeout },
    );
    // tokens.css pulls Inter from Google Fonts with display=swap: first paint
    // uses the fallback stack and swaps when the network lands. Native form
    // controls (the Timezone/Language/Currency <select>s in TenantProfileEditor
    // on /settings) lag behind regular text nodes picking up that swap, so a
    // capture that races it lands on the fallback glyphs for just that control.
    // packages/ui-kit and packages/viewer-kit's component harnesses already
    // await this before their first paint (playwright/index.tsx in each) — this
    // suite never got the same treatment. document.fonts.ready resolves once no
    // font load is pending, including the failure case, so this cannot hang an
    // offline or CDN-blocked run.
    await page.evaluate(() => document.fonts.ready);
    // Once the spinner is gone and fonts have settled, the `loading` state
    // flipped to false and the final typeface is in place — but a commit still
    // needs a paint to reach the screen. Two animation frames is the browser's
    // own signal that a commit has been painted (React/the browser flush
    // pending DOM mutations before the next paint); this is a paint barrier
    // tied to the browser's render pipeline, not a guessed clock duration.
    await page.evaluate(
      () =>
        new Promise<void>((resolve) => {
          requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
        }),
    );
  });
}

async function gotoAndSettle(page: Page, path: string, opts: { settleTimeout?: number } = {}) {
  await page.goto(path, { waitUntil: 'networkidle' });
  await page.waitForLoadState('networkidle');
  await waitForNoSpinners(page, opts.settleTimeout);
}

// Readiness for the two Cesium-backed screens (unified viewer, entity wizard).
// `networkidle` + "no spinners" can both be satisfied *before* the viewer has
// mounted — nothing is spinning yet, and Cesium's own requests have not started
// — so neither proves the screen is usable on a slow start. This waits for the
// things that do:
//   1. `.cesium-widget canvas` — the canvas Cesium.Viewer() builds inside its own
//      widget container (CesiumWidget.css targets exactly this selector), i.e.
//      the globe was constructed; a bare `canvas` would also match any
//      unrelated one. Attached, not visible: the suite hides it on purpose.
//   2. The spinner gate again, now that the viewer exists: CesiumMap keeps an
//      `animate-spin` "loading" overlay up until its viewer is ready, and the
//      entity-tree slot lazy-loads behind a Suspense spinner.
//   3. The asset panel's "Add" button — rendered by the entity-tree slot once
//      it has loaded, and the control the wizard test drives, so it proves the
//      slot (not just the map) is usable.
async function waitForViewerReady(page: Page) {
  await page
    .locator('.cesium-widget canvas')
    .first()
    .waitFor({ state: 'attached', timeout: CESIUM_READY_TIMEOUT });
  await waitForNoSpinners(page, CESIUM_READY_TIMEOUT);
  await expect(page.getByRole('button', { name: 'Add' })).toBeVisible({
    timeout: CESIUM_READY_TIMEOUT,
  });
}

// KNOWN FLAKE, MASKED DELIBERATELY (not a threshold change — see below).
//
// TenantProfileEditor's Timezone/Language/Currency <select> row (settings,
// both themes) renders through Chromium's native form-control rasterizer,
// a different code path from regular DOM text. That path does not reliably
// re-layout when the 'Inter' webfont (Google Fonts, display=swap) swaps in
// after the fallback-font first paint — so `document.fonts.ready` (awaited
// above, and the fix that *does* cover every other font-swap race on this
// page) does not cover it. Measured: 2/10 failures on a tight settings-only
// loop, byte-identical each time — same region, same ~1730-1750px count —
// confirming a real, bounded, non-deterministic rendering path rather than
// app or data flakiness.
//
// Masking these three controls (not raising maxDiffPixels for the whole
// settings screen) is the deliberate fix: a threshold change would hide
// every future regression on this entire screen, forever. A mask declares
// "this specific region is known non-deterministic" while the rest of the
// page — including everything else TenantProfileEditor renders — stays
// pixel-exact. Selected by the fixed <option value="..."> content each
// select is hardcoded to render (not by class names, which several other
// panels on this page reuse, and not by coordinates, which rot when layout
// shifts), so this can't drift onto unrelated controls as the page evolves.
function tenantProfileSelectsMask(page: Page) {
  return page.locator(
    [
      'select:has(option[value="Europe/Madrid"])', // Timezone
      'select:has(option[value="es"]):has(option[value="eu"])', // Language
      'select:has(option[value="EUR"]):has(option[value="GBP"])', // Currency
    ].join(', '),
  );
}

// SECOND KNOWN NON-DETERMINISTIC REGION, MASKED DELIBERATELY: the error alert
// above admin's "All Platform Users" table. The local stack has no backing data
// for /api/admin/users, so the gateway answers with a 50x, and AdminManagement
// says the users could not be loaded, followed by a reason worded from the
// status. *Which* 50x (502/503/504) depends on how far the upstream got that
// run, and 504 reads as a timeout while the others read as unavailable, so the
// alert's text is not stable between runs even though the failure is.
// Masked rather than pinned: the rest of the screen (header, tabs, table, empty
// state) stays pixel-exact, and a mask — unlike a status-code assertion — does
// not couple the baseline to which upstream happens to be down.
//
// The alert has no role, test id or other stable hook (and gets none here: no
// app code is touched for a test), and its utility classes are shared with
// other danger banners. It is selected by the fixed English sentence that opens
// it (`admin.users_load_error`); the reason after it is deliberately not part
// of the match.
// Zero matches (a stack that does return users) masks nothing and fails the
// comparison normally, which is the right outcome.
function adminUsersErrorMask(page: Page) {
  return page.getByText(/^The users could not be loaded\b/);
}

// THIRD KNOWN NON-DETERMINISTIC REGION, MASKED DELIBERATELY: the two "last
// refreshed" stamps on the dashboard. Both render `tenantUsage.timestamp`, the
// time the backend answered the usage request, so they carry the wall-clock time
// of the run: `page.clock.install` freezes only the browser's own clock and
// cannot touch a server-side value.
//   - "Updated 11:09 AM"                   footer of the "Registered entities" card
//   - "Data updated 9/10/2026, 11:09:23"   footer of the "Plan Summary" card
// Selected by their fixed English prefix, which is the localized template with
// the time left out (`dashboard.updated_at`, `dashboard.plan.updated`); the
// digits are deliberately not part of the match. Neither element has a role,
// test id or stable class, and none is added for a test.
//
// The mask is painted at the element's bounding box, and that box must not
// depend on the text it hides, or two runs would differ at the box edge even
// though the content under it is masked. The first stamp is a block-level footer
// as wide as its card, so it is already stable. The second is an inline `<span>`
// whose width follows the digits ("9:09:23" is narrower than "11:09:23"), so the
// mask is taken one level up instead: the card's footer row, selected as the
// innermost <div> holding both the stamp and the "Plan: ..." label that shares
// the row. That row spans the card, so its box is the same every run. The cost
// is that the plan label on that row is masked with it.
// Zero matches (a stack that does not report a timestamp) masks nothing.
function dashboardTimestampsMask(page: Page) {
  const registeredEntitiesStamp = page.getByText(/^Updated \d{1,2}:\d{2}\b/);
  const planSummaryFooterRow = page
    .locator('div')
    .filter({ has: page.getByText(/^Data updated\b/) })
    .filter({ has: page.getByText(/^Plan: /) })
    .last();
  return registeredEntitiesStamp.or(planSummaryFooterRow);
}

// The local stack has no weather service. The weather cards say so and count down
// the seconds to the next retry, and that number depends on when the picture is
// taken. The baseline is the screen of an organisation with no place configured,
// so that answer is given here; the failure and its countdown have unit tests.
async function noWeatherPlaceConfigured(page: Page) {
  await page.route('**/api/weather/locations', (route) => route.fulfill({ json: { locations: [] } }));
}

test.describe('Page visual baseline', () => {
  for (const theme of THEMES) {
    test.describe(`theme=${theme}`, () => {
      test(`dashboard (${theme})`, async ({ page }) => {
        await prepare(page, theme);
        await noWeatherPlaceConfigured(page);
        await gotoAndSettle(page, '/dashboard');
        await expect(page).toHaveScreenshot(`dashboard-${theme}.png`, {
          fullPage: true,
          mask: [dashboardTimestampsMask(page)],
        });
      });

      test(`unified viewer (${theme})`, async ({ page, cesiumTeardown: _cesiumTeardown }) => {
        // Cesium init + explicit teardown navigation (see teardownCesium)
        // routinely runs past the 30s default under load, and a cold first
        // attempt past 60s (see CESIUM_TEST_TIMEOUT).
        test.setTimeout(CESIUM_TEST_TIMEOUT);
        await prepare(page, theme, { hideCanvas: true });
        await gotoAndSettle(page, '/entities', { settleTimeout: CESIUM_READY_TIMEOUT });
        await waitForViewerReady(page);
        await expect(page).toHaveScreenshot(`viewer-${theme}.png`, { clip: CROPPED_CLIP });
      });

      test(`entity wizard (${theme})`, async ({ page, cesiumTeardown: _cesiumTeardown }) => {
        test.setTimeout(CESIUM_TEST_TIMEOUT);
        await prepare(page, theme, { hideCanvas: true });
        await gotoAndSettle(page, '/entities', { settleTimeout: CESIUM_READY_TIMEOUT });
        // The wizard modal renders over the viewer chrome, so the viewer has to
        // be fully up before the modal is opened and captured.
        await waitForViewerReady(page);
        await page.getByRole('button', { name: 'Add' }).click();
        // Wizard modal's own heading (not the pre-existing "Assets" panel
        // heading behind it) — proves the modal has mounted.
        await expect(page.getByRole('heading', { name: 'Create new item' })).toBeVisible({ timeout: 10_000 });
        await page.waitForTimeout(300);
        await expect(page).toHaveScreenshot(`entity-wizard-${theme}.png`, { clip: CROPPED_CLIP });
      });

      test(`admin (${theme})`, async ({ page }) => {
        await prepare(page, theme);
        await gotoAndSettle(page, '/admin/management');
        await expect(page).toHaveScreenshot(`admin-${theme}.png`, {
          fullPage: true,
          mask: [adminUsersErrorMask(page)],
        });
      });

      test(`settings (${theme})`, async ({ page }) => {
        await prepare(page, theme);
        await gotoAndSettle(page, '/settings');
        await expect(page).toHaveScreenshot(`settings-${theme}.png`, {
          fullPage: true,
          mask: [tenantProfileSelectsMask(page)],
        });
      });
    });
  }
});
