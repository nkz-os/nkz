/**
 * The registration steps check their fields themselves, in the language of the page:
 * the browser's own check (which speaks the browser's language) is switched off.
 */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const step = (name: string) => readFileSync(resolve(__dirname, `../${name}.tsx`), 'utf8');

describe('registration steps', () => {
  it.each(['StepAccountDetails', 'StepVerification', 'StepSecurity'])('%s leaves the checks to the page', (name) => {
    const forms = step(name).match(/<form\b[^>]*>/g) ?? [];
    expect(forms).toHaveLength(1);
    expect(forms[0]).toContain('noValidate');
    expect(forms[0]).toContain('onSubmit={handleSubmit}');
  });
});
