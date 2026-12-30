import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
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
  it('shows the organisation name and the plan, never the internal id or the key', () => {
    const { container } = render(
      <StepSuccess success={success} organizationName="Demo Cooperative" isCodePath={false} onLogin={() => {}} />,
    );
    expect(screen.getByText('Demo Cooperative')).toBeTruthy();
    expect(screen.getByText('basic')).toBeTruthy();
    expect(container.textContent).not.toContain('demo-coop');
    expect(container.textContent).not.toContain('key-not-to-be-shown');
    expect(container.textContent).not.toContain('activation.org_id');
    expect(container.textContent).not.toContain('activation.api_key');
  });

  it('leaves the organisation row out when no name was typed', () => {
    const { container } = render(<StepSuccess success={success} organizationName="  " isCodePath={false} onLogin={() => {}} />);
    expect(container.textContent).not.toContain('activation.organization');
  });
});
