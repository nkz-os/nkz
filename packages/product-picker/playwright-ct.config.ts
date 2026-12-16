import { defineConfig, devices } from '@playwright/experimental-ct-react';

export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.ct.tsx',
  timeout: 20_000,
  fullyParallel: true,
  forbidOnly: !!process.env['CI'],
  retries: 0,
  reporter: [['list']],
  projects: [
    // The browser installed on the machine: PW_CHROME=1. Otherwise Playwright's own build.
    { name: 'chrome', use: { ...devices['Desktop Chrome'], ...(process.env['PW_CHROME'] ? { channel: 'chrome' } : {}) } },
    { name: 'firefox', use: { ...devices['Desktop Firefox'] } },
    { name: 'phone', use: { ...devices['Pixel 7'], ...(process.env['PW_CHROME'] ? { channel: 'chrome' } : {}) } },
  ],
});
