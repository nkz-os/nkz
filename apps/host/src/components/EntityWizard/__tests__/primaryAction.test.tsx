/** The wizard offers to create only once there is something to create. */
import { describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { ReactNode } from 'react';

vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));

import { WizardProvider, useWizard } from '../WizardContext';
import { wizardPrimaryAction } from '../primaryAction';

const wrapper = ({ children }: { children: ReactNode }) => <WizardProvider>{children}</WizardProvider>;

describe('wizardPrimaryAction', () => {
  it('asks for a type first, then goes on, and creates only on the last step', () => {
    expect(wizardPrimaryAction(true, null)).toBe('choose-type');
    expect(wizardPrimaryAction(false, null)).toBe('choose-type');
    expect(wizardPrimaryAction(false, 'AgriParcel')).toBe('next');
    expect(wizardPrimaryAction(true, 'AgriParcel')).toBe('create');
  });

  it('a wizard just opened is on its only step with no type: nothing to create', () => {
    const { result } = renderHook(() => useWizard(), { wrapper });
    expect(result.current.entityType).toBeNull();
    expect(result.current.isLastStep).toBe(true);
    expect(wizardPrimaryAction(result.current.isLastStep, result.current.entityType)).toBe('choose-type');

    act(() => result.current.setEntityType('AgriParcel'));
    expect(wizardPrimaryAction(result.current.isLastStep, result.current.entityType)).toBe('next');
  });

  it('the wizard draws its buttons from it', () => {
    const code = readFileSync(resolve(__dirname, '../index.tsx'), 'utf8');
    expect(code).toContain("primaryAction === 'create' ? (");
    expect(code).toContain("disabled={loading || primaryAction === 'choose-type'}");
    expect(code).not.toContain('{isLastStep ? (');
  });
});
