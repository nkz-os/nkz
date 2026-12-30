/**
 * Component test: KeycloakLogin (critical auth entry point).
 * Verifies that the login page renders title, status message and retry button.
 * No username/password inputs — auth is delegated to Keycloak.
 */
import React from 'react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import KeycloakLogin from '../KeycloakLogin'

const mockLogin = vi.fn().mockResolvedValue(undefined)

vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => ({
    isAuthenticated: false,
    isLoading: false,
    login: mockLogin,
  }),
}))

// i18n isn't initialized in this test environment — mock t() to echo the key,
// matching the convention used by other component tests in this app (see
// MapSearchLupa.test.tsx / CoreTimelineControls.test.tsx).
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

function renderWithRouter(ui: React.ReactElement, entry = '/login') {
  return render(<MemoryRouter initialEntries={[entry]}>{ui}</MemoryRouter>)
}

describe('KeycloakLogin', () => {
  it('renders login UI: title, status and retry button', () => {
    renderWithRouter(<KeycloakLogin />)
    expect(screen.getByRole('heading', { name: 'auth.connecting_to_keycloak' })).toBeInTheDocument()
    expect(screen.getByText('auth.redirecting_to_keycloak')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'auth.retry_login_button' })).toBeInTheDocument()
  })

  it('renders forgot password link', () => {
    renderWithRouter(<KeycloakLogin />)
    expect(screen.getByRole('link', { name: 'auth.forgot_password_link' })).toBeInTheDocument()
  })
})

describe('KeycloakLogin when a page asked for a session', () => {
  beforeEach(() => { mockLogin.mockClear() })

  it('asks to sign in, with nothing spinning and without going anywhere by itself', () => {
    const { container } = renderWithRouter(<KeycloakLogin />, '/login?session_expired=1')
    expect(screen.getByRole('heading', { name: 'auth.session_expired_title' })).toBeInTheDocument()
    expect(screen.getByText('auth.session_expired_message')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'auth.sign_in_button' })).toBeInTheDocument()
    expect(container.querySelector('.animate-spin')).toBeNull()
    expect(mockLogin).not.toHaveBeenCalled()
  })

  it('shows progress only while it is taking the person to sign in', () => {
    const { container } = renderWithRouter(<KeycloakLogin />)
    expect(container.querySelector('.animate-spin')).not.toBeNull()
    expect(mockLogin).toHaveBeenCalledTimes(1)
  })

  it.each(['es', 'en', 'ca', 'eu', 'fr', 'pt'])('words the sign-in texts for a person, in %s', (language) => {
    const file = resolve(__dirname, `../../../public/locales/${language}/common.json`)
    const auth = JSON.parse(readFileSync(file, 'utf8')).auth
    for (const key of ['connecting_to_keycloak', 'redirecting_to_keycloak', 'processing_keycloak_response', 'session_expired_title', 'session_expired_message', 'sign_in_button']) {
      expect(auth[key], `${language}.${key}`).toEqual(expect.any(String))
      expect(auth[key].toLowerCase(), `${language}.${key}`).not.toContain('keycloak')
    }
  })
})
