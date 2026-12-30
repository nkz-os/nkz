import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { StepSuccess } from '../StepSuccess';
import type { ActivationResponse } from '../RegistrationWizard';

vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));

const success: ActivationResponse = {
  success: true,
  tenant_id: 'demo-coop',
  namespace: 'demo-coop',
  api_key: 'key-not-to-be-shown',
  plan: 'basic',
  limits: { max_users: 1, max_robots: 1, max_sensors: 1 },
  expires_at: '',
  keycloak_user_created: true,
};

describe('StepSuccess', () => {
  it('shows the organisation name and the plan, never the internal id, and keeps the key folded', () => {
    const { container } = render(
      <StepSuccess success={success} organizationName="Demo Cooperative" isCodePath={false} onLogin={() => {}} />,
    );
    expect(screen.getByText('Demo Cooperative')).toBeTruthy();
    expect(screen.getByText('basic')).toBeTruthy();
    expect(container.textContent).not.toContain('demo-coop');
    expect(container.textContent).not.toContain('key-not-to-be-shown');
    expect(container.textContent).not.toContain('activation.org_id');
    expect(container.textContent).toContain('activation.api_key_notice');
  });

  it('shows the key only after asking for it', () => {
    const { container } = render(
      <StepSuccess success={success} organizationName="Demo Cooperative" isCodePath={false} onLogin={() => {}} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'activation.show_api_key' }));
    expect(container.textContent).toContain('key-not-to-be-shown');
    expect(screen.queryByRole('button', { name: 'activation.show_api_key' })).toBeNull();
  });

  it('offers nothing about a key when the answer has none', () => {
    const { container } = render(
      <StepSuccess success={{ ...success, api_key: '' }} organizationName="Demo Cooperative" isCodePath={false} onLogin={() => {}} />,
    );
    expect(container.textContent).not.toContain('activation.show_api_key');
    expect(container.textContent).not.toContain('activation.api_key_notice');
  });

  it('leaves the organisation row out when no name was typed', () => {
    const { container } = render(<StepSuccess success={success} organizationName="  " isCodePath={false} onLogin={() => {}} />);
    expect(container.textContent).not.toContain('activation.organization');
  });
});
