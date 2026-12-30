/**
 * What the wizard's main button does. Until a type is chosen the wizard has a
 * single step, which is not its last one: there is nothing to create yet.
 */
export type WizardPrimaryAction = 'create' | 'next' | 'choose-type';

export function wizardPrimaryAction(isLastStep: boolean, entityType: string | null): WizardPrimaryAction {
  if (entityType === null) return 'choose-type';
  return isLastStep ? 'create' : 'next';
}
