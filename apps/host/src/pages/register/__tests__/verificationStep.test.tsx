import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { RegistrationWizard } from '../RegistrationWizard'

const post = vi.fn()
vi.mock('axios', () => ({ default: { create: () => ({ post: (...a: unknown[]) => post(...a) }) } }))
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ login: vi.fn() }) }))
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }))
vi.mock('@/components/TermsAcceptance', () => ({
  TermsAcceptance: (p: Record<string, unknown>) => (
    <button
      type="button"
      onClick={() => Object.values(p).forEach((v) => typeof v === 'function' && v(true))}
    >
      accept-terms
    </button>
  ),
}))

const PASSWORD = 'Abcdef1!x'
const calls = (path: string) => post.mock.calls.filter((c) => c[0] === path)
const field = (id: string) => document.getElementById(id) as HTMLInputElement | null
const type = (id: string, value: string) => fireEvent.change(field(id) as HTMLInputElement, { target: { value } })
const submit = () => fireEvent.submit(document.querySelector('form') as HTMLFormElement)

function verificationStep(method: 'otp' | 'code') {
  render(<MemoryRouter><RegistrationWizard defaultMethod={method} /></MemoryRouter>)
  type('reg-email', 'a@example.test')
  type('reg-firstname', 'Name')
  type('reg-lastname', 'Surname')
  type('reg-org', 'Farm One')
  submit()
}

async function askForTheCode() {
  verificationStep('otp')
  fireEvent.click(await screen.findByText('registration.send_otp'))
  await waitFor(() => expect(field('reg-otp')).toBeTruthy())
}

describe('the verification step', () => {
  beforeEach(() => {
    post.mockReset()
    post.mockImplementation((path: string) =>
      Promise.resolve({ data: path.endsWith('check-tenant') ? { available: true } : { success: true } }))
  })

  it('signing up offers the emailed code only: no choice and no activation-code field', async () => {
    verificationStep('otp')
    expect(await screen.findByText('registration.send_otp')).toBeInTheDocument()
    expect(document.querySelectorAll('input[type=radio]')).toHaveLength(0)
    expect(field('reg-code')).toBeNull()
  })

  it('activating offers the activation code only: no choice and nothing to send by email', async () => {
    verificationStep('code')
    await waitFor(() => expect(field('reg-code')).toBeTruthy())
    expect(document.querySelectorAll('input[type=radio]')).toHaveLength(0)
    expect(screen.queryByText('registration.send_otp')).toBeNull()
    expect(field('reg-otp')).toBeNull()
  })

  it('takes a code pasted with spaces, and lets the phone offer it', async () => {
    await askForTheCode()
    type('reg-otp', ' 048 213 ')
    expect(field('reg-otp')?.value).toBe('048213')
    expect(field('reg-otp')?.getAttribute('inputmode')).toBe('numeric')
    expect(field('reg-otp')?.getAttribute('autocomplete')).toBe('one-time-code')
  })

  it('says what is missing when the code has fewer than six digits, and stays', async () => {
    await askForTheCode()
    type('reg-otp', '04821')
    submit()
    expect(await screen.findByText('registration.otp_incomplete')).toBeInTheDocument()
    expect(screen.queryByText('accept-terms')).toBeNull()
  })

  it('does not go on before a code was asked for', async () => {
    verificationStep('otp')
    await screen.findByText('registration.send_otp')
    submit()
    expect(await screen.findByText('registration.otp_not_sent')).toBeInTheDocument()
    expect(screen.queryByText('accept-terms')).toBeNull()
  })

  it.each(['048213', '04821', 'NEK-0482-13'])('refuses the emailed code %j as an activation code, and says where it goes', async (code) => {
    verificationStep('code')
    await waitFor(() => expect(field('reg-code')).toBeTruthy())
    type('reg-code', code)
    submit()
    expect(await screen.findByText('activation.code_is_emailed_code')).toBeInTheDocument()
    expect(screen.queryByText('accept-terms')).toBeNull()
    expect(calls('/webhook/activate')).toHaveLength(0)
  })

  it('still takes an activation code made of digits only', async () => {
    verificationStep('code')
    await waitFor(() => expect(field('reg-code')).toBeTruthy())
    type('reg-code', 'NEK-1234-5678-9012')
    submit()
    expect(await screen.findByText('accept-terms')).toBeInTheDocument()
  })

  it('after a refused code, going back still shows the code field and the answer is shown once', async () => {
    post.mockImplementation((path: string) => {
      if (path.endsWith('check-tenant')) return Promise.resolve({ data: { available: true } })
      if (path.endsWith('request-otp')) return Promise.resolve({ data: { success: true } })
      return Promise.reject({ response: { status: 400, data: { error: 'Invalid or expired verification code' } } })
    })
    await askForTheCode()
    type('reg-otp', '123456')
    submit()
    await screen.findByText('accept-terms')
    type('reg-password', PASSWORD)
    type('reg-confirm', PASSWORD)
    fireEvent.click(screen.getByText('accept-terms'))
    submit()
    await waitFor(() => expect(calls('/webhook/register')).toHaveLength(1))
    await waitFor(() => expect(screen.getAllByText(/^registration\./).filter((e) => e.className.includes('danger'))).toHaveLength(1))
    fireEvent.click(screen.getByText('registration.back'))
    await waitFor(() => expect(field('reg-otp')).toBeTruthy())
    expect(screen.queryByText('registration.send_otp')).toBeNull()
  })
})
