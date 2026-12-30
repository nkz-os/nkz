import { afterEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { render, screen } from '@testing-library/react';
import i18n from 'i18next';
import { StartupFailureNotice } from '../error/StartupFailureNotice';

const failure = Object.assign(new Error('Cannot read properties of undefined'), {
  stack: 'Error: Cannot read properties of undefined\n    at boot (https://app.test/assets/index-abc.js:1:2)',
});

describe('StartupFailureNotice', () => {
  const loaded = (value: boolean) => { (i18n as { isInitialized: boolean }).isInitialized = value; };
  const before = i18n.isInitialized;
  afterEach(() => { loaded(before); vi.restoreAllMocks(); });

  it('tells what to do in plain words when the texts did not load, and never shows the stack', () => {
    loaded(false);
    const { container } = render(<StartupFailureNotice error={failure} />);

    expect(screen.getByRole('heading', { name: 'The platform could not start' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload the page' })).toBeInTheDocument();
    expect(container.textContent).not.toContain('index-abc.js');
    expect(container.textContent).not.toContain('at boot');
  });

  it('keeps the short message of the error folded, for whoever reports it', () => {
    loaded(false);
    const { container } = render(<StartupFailureNotice error={failure} />);

    const details = container.querySelector('details');
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute('open');
    expect(details).toHaveTextContent('Cannot read properties of undefined');
  });

  it('shows no detail when there is no error to tell', () => {
    loaded(false);
    const { container } = render(<StartupFailureNotice />);
    expect(container.querySelector('details')).toBeNull();
  });

  it('uses the loaded texts when there are any', () => {
    loaded(true);
    vi.spyOn(i18n, 'exists').mockReturnValue(true);
    vi.spyOn(i18n, 't').mockImplementation(((key: string) => `t:${key}`) as never);
    render(<StartupFailureNotice error={failure} />);
    expect(screen.getByRole('heading', { name: 't:error_pages.startup_title' })).toBeInTheDocument();
  });

  it.each(['es', 'en', 'ca', 'eu', 'fr', 'pt'])('has its three texts in %s', (language) => {
    const file = resolve(__dirname, `../../../public/locales/${language}/common.json`);
    const pages = JSON.parse(readFileSync(file, 'utf8')).error_pages;
    for (const key of ['startup_title', 'startup_message', 'startup_detail', 'page_load_reload']) {
      expect(pages[key], `${language}.${key}`).toEqual(expect.any(String));
    }
  });
});
