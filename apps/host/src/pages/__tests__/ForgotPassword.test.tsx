/** ForgotPassword: whatever the server answers, the page says the same one sentence. */
import { describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { post } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));

import { ForgotPassword } from '../ForgotPassword';

const ask = async () => {
  const { container } = render(<MemoryRouter><ForgotPassword /></MemoryRouter>);
  fireEvent.change(screen.getByPlaceholderText('forgot_password.email_placeholder'), { target: { value: 'a@example.test' } });
  fireEvent.submit(container.querySelector('form') as HTMLFormElement);
  await screen.findByText('forgot_password.error');
  const shown = container.querySelector('form')?.textContent ?? '';
  cleanup();
  return shown;
};
const answered = (status: number, error: string) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { error } } });

describe('ForgotPassword', () => {
  it('says the same sentence for 404, 429 and 500, and for a refusal inside a 200', async () => {
    const pages: string[] = [];
    for (const failure of [answered(404, 'User not found'), answered(429, 'Too many requests for this account'), answered(500, 'Failed to get admin token')]) {
      post.mockRejectedValue(failure);
      pages.push(await ask());
    }
    post.mockResolvedValue({ data: { success: false, error: 'No account with that email' } });
    pages.push(await ask());

    expect(new Set(pages).size).toBe(1);
    expect(pages[0]).toContain('forgot_password.error');
    expect(pages[0]).not.toMatch(/not found|Too many|admin token|No account|status code/i);
  });
});

describe('ForgotPassword own checks', () => {
  it.each([['', 'forgot_password.email_required'], ['name@example', 'auth.email_invalid'], ['na me@example.test', 'auth.email_invalid']])(
    'sends nothing for %j and says why', (email, message) => {
      post.mockClear();
      const { container } = render(<MemoryRouter><ForgotPassword /></MemoryRouter>);
      const form = container.querySelector('form') as HTMLFormElement;
      expect(form.noValidate).toBe(true);
      fireEvent.change(screen.getByPlaceholderText('forgot_password.email_placeholder'), { target: { value: email } });
      fireEvent.submit(form);
      expect(screen.getByText(message)).toBeInTheDocument();
      expect(post).not.toHaveBeenCalled();
      cleanup();
    });
});
