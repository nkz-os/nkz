import { beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
const fail = (status: number, data: object = {}): Promise<unknown> =>
  Promise.reject({ response: { status, data } })
const calls = (path: string) => post.mock.calls.filter((c) => c[0] === path)

function type(id: string, value: string) {
  fireEvent.change(document.getElementById(id) as HTMLInputElement, { target: { value } })
}

function submit() {
  fireEvent.submit(document.querySelector('form') as HTMLFormElement)
}

function accountStep(method: 'otp' | 'code') {
  render(<MemoryRouter><RegistrationWizard defaultMethod={method} /></MemoryRouter>)
  type('reg-email', 'a@example.test')
  type('reg-firstname', 'Name')
  type('reg-lastname', 'Surname')
  type('reg-org', 'Farm One')
  submit()
}

function securityStep() {
  type('reg-password', PASSWORD)
  type('reg-confirm', PASSWORD)
  fireEvent.click(screen.getByText('accept-terms'))
  submit()
}

describe('RegistrationWizard', () => {
  beforeEach(() => {
    post.mockReset()
    post.mockImplementation((path: string) =>
      path.endsWith('check-tenant')
        ? Promise.resolve({ data: { available: true } })
        : Promise.resolve({ data: { success: true } }))
  })

  it('asks for the password before activating a code, and sends it', async () => {
    accountStep('code')
    await waitFor(() => expect(document.getElementById('reg-code')).toBeTruthy())
    type('reg-code', 'NEKAAAABBBBCCCC')
    submit()
    expect(calls('/webhook/activate')).toHaveLength(0)
    await screen.findByText('accept-terms')
    securityStep()
    await waitFor(() => expect(calls('/webhook/activate')).toHaveLength(1))
    expect(calls('/webhook/activate')[0][1]).toMatchObject({ password: PASSWORD, code: 'NEK-AAAA-BBBB-CCCC' })
  })

  it('does not require a free name for an activation code', async () => {
    post.mockImplementation((path: string) =>
      Promise.resolve({ data: path.endsWith('check-tenant') ? { available: false } : { success: true } }))
    accountStep('code')
    await waitFor(() => expect(document.getElementById('reg-code')).toBeTruthy())
    type('reg-code', 'NEKAAAABBBBCCCC')
    submit()
    expect(await screen.findByText('accept-terms')).toBeInTheDocument()
  })

  it('sends no code for a taken name', async () => {
    post.mockImplementation((path: string) =>
      Promise.resolve({ data: path.endsWith('check-tenant') ? { available: false } : { success: true } }))
    accountStep('otp')
    fireEvent.click(await screen.findByText('registration.send_otp'))
    expect(await screen.findByText('registration.org_name_taken')).toBeInTheDocument()
    expect(calls('/webhook/register/request-otp')).toHaveLength(0)
  })

  it.each([[403], [503]])('says registration is unavailable on %s', async (status) => {
    post.mockImplementation(() => fail(status))
    accountStep('otp')
    fireEvent.click(await screen.findByText('registration.send_otp'))
    expect(await screen.findByText('registration.unavailable')).toBeInTheDocument()
  })

  it('tells a taken name from a taken email on register', async () => {
    for (const [code, message] of [['TENANT_EXISTS', 'registration.org_name_taken'], ['EMAIL_EXISTS', 'registration.email_exists']]) {
      post.mockImplementation((path: string) => {
        if (path.endsWith('check-tenant')) return Promise.resolve({ data: { available: true } })
        if (path.endsWith('request-otp')) return Promise.resolve({ data: { success: true } })
        return fail(409, { error_code: code })
      })
      accountStep('otp')
      fireEvent.click(await screen.findByText('registration.send_otp'))
      await waitFor(() => expect(document.getElementById('reg-otp')).toBeTruthy())
      type('reg-otp', '123456')
      submit()
      await screen.findByText('accept-terms')
      securityStep()
      expect((await screen.findAllByText(message)).length).toBeGreaterThan(0)
      cleanup()
    }
  })

  const activateWith = async (answer: () => Promise<unknown>) => {
    post.mockImplementation((path: string) =>
      path.endsWith('check-tenant') ? Promise.resolve({ data: { available: true } }) : answer())
    accountStep('code')
    await waitFor(() => expect(document.getElementById('reg-code')).toBeTruthy())
    type('reg-code', 'NEKAAAABBBBCCCC')
    submit()
    await screen.findByText('accept-terms')
    securityStep()
    await waitFor(() => expect(calls('/webhook/activate')).toHaveLength(1))
  }

  const registerWith = async (answer: () => Promise<unknown>) => {
    post.mockImplementation((path: string) => {
      if (path.endsWith('check-tenant')) return Promise.resolve({ data: { available: true } })
      if (path.endsWith('request-otp')) return Promise.resolve({ data: { success: true } })
      return answer()
    })
    accountStep('otp')
    fireEvent.click(await screen.findByText('registration.send_otp'))
    await waitFor(() => expect(document.getElementById('reg-otp')).toBeTruthy())
    type('reg-otp', '123456')
    submit()
    await screen.findByText('accept-terms')
    securityStep()
  }

  it('shows none of what a failed activation answers', async () => {
    await activateWith(() => fail(500, {
      error: 'Failed to create account',
      reason: 'Failed to create Keycloak user: 409 Conflict for realm nekazari',
    }))
    expect((await screen.findAllByText('activation.error_activating. failure.unavailable')).length).toBeGreaterThan(0)
    expect(document.body.textContent).not.toMatch(/Keycloak|realm|Failed to create/)
  })

  it('still tells an invalid activation code apart', async () => {
    await activateWith(() => fail(400, { error: 'Invalid or expired activation code' }))
    expect((await screen.findAllByText('activation.invalid_code')).length).toBeGreaterThan(0)
    expect(document.body.textContent).not.toMatch(/Invalid or expired/)
  })

  it.each([[401], [403], [404]])('says nothing about an account on a failed activation with %s', async (status) => {
    await activateWith(() => fail(status, { error: 'User not found' }))
    expect((await screen.findAllByText('activation.error_activating')).length).toBeGreaterThan(0)
    expect(document.body.textContent).not.toMatch(/failure\.|not found/i)
  })

  it('words an unexpected failure of the registration without its text', async () => {
    await registerWith(() => fail(500, { error: 'psycopg2.OperationalError: could not connect' }))
    expect((await screen.findAllByText('registration.failed. failure.unavailable')).length).toBeGreaterThan(0)
    expect(document.body.textContent).not.toMatch(/psycopg2|could not connect/)
  })

  it('asks for the address the code was sent to only when activating a code', () => {
    render(<MemoryRouter><RegistrationWizard defaultMethod="code" /></MemoryRouter>)
    expect(screen.getByLabelText('activation.purchase_email')).toBeTruthy()
    expect(screen.queryByLabelText('registration.email')).toBeNull()
    cleanup()
    render(<MemoryRouter><RegistrationWizard defaultMethod="otp" /></MemoryRouter>)
    expect(screen.getByLabelText('registration.email')).toBeTruthy()
    expect(screen.queryByLabelText('activation.purchase_email')).toBeNull()
  })

  it('says nothing about an account on a registration that answers 404', async () => {
    await registerWith(() => fail(404, { error: 'Tenant not found' }))
    expect((await screen.findAllByText('registration.failed')).length).toBeGreaterThan(0)
    expect(document.body.textContent).not.toMatch(/failure\.|not found/i)
  })
})

describe('RegistrationWizard email check', () => {
  const fill = (email: string) => {
    render(<MemoryRouter><RegistrationWizard defaultMethod="otp" /></MemoryRouter>)
    type('reg-email', email)
    type('reg-firstname', 'Name')
    type('reg-lastname', 'Surname')
    type('reg-org', 'Farm One')
    submit()
  }

  it('asks for the email when there is none', () => {
    fill('')
    expect(screen.getByText('activation.email_required')).toBeInTheDocument()
    expect(document.getElementById('reg-email')).not.toBeNull()
  })

  it.each(['name example test', 'name@example', 'na me@example.test'])('says %j is not a valid address and stays on the step', (email) => {
    fill(email)
    expect(screen.getByText('auth.email_invalid')).toBeInTheDocument()
    expect(document.getElementById('reg-email')).not.toBeNull()
  })

  it('goes on with a well-formed address', () => {
    fill('name@example.test')
    expect(screen.queryByText('auth.email_invalid')).not.toBeInTheDocument()
    expect(screen.queryByText('activation.email_required')).not.toBeInTheDocument()
    expect(document.getElementById('reg-email')).toBeNull()
  })
})
