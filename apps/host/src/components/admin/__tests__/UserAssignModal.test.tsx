import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { UserAssignModal } from '../UserAssignModal'

const get = vi.fn()
const post = vi.fn()
vi.mock('@/services/api', () => ({ default: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) } }))
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? k }),
}))

const USERS = [
  { id: 'u1', email: 'ane.demo@example.com', firstName: 'Ane', lastName: 'Demo', username: 'ane', tenant_id: 'demo-coop' },
  { id: 'u2', email: 'jon@example.com', firstName: 'Jon', lastName: 'A Very Long Compound Surname', username: 'jon' },
]

async function search() {
  render(<UserAssignModal tenantId="acme" onClose={vi.fn()} onAssigned={vi.fn()} />)
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'dem' } })
  return screen.findByText('Ane Demo')
}

describe('UserAssignModal results', () => {
  beforeEach(() => get.mockReset().mockResolvedValue({ data: { users: USERS } }))

  it('renders each result as a row whose height follows its three lines', async () => {
    const row = (await search()).closest('button')!
    // Button's fixed height and centring made name, email and tenant overlap.
    expect(row.className).not.toMatch(/(^|\s)h-\d/)
    expect(row.className).not.toContain('justify-center')
    expect(row.className).toContain('text-left')
    expect(row.className).toContain('w-full')
    expect(row).toHaveTextContent('ane.demo@example.com')
    expect(row).toHaveTextContent('demo-coop')
    expect(row).toHaveAttribute('type', 'button')
  })

  it('selects the user on click', async () => {
    fireEvent.click((await search()).closest('button')!)
    expect(await screen.findByText(/Farmer/)).toBeInTheDocument()
    expect(screen.queryByText('jon@example.com')).not.toBeInTheDocument()
  })
})

describe('UserAssignModal failure', () => {
  beforeEach(() => { get.mockReset().mockResolvedValue({ data: { users: USERS } }); post.mockReset() })

  const assign = async () => {
    fireEvent.click((await search()).closest('button')!)
    fireEvent.click(await screen.findByText('Assign to Tenant'))
  }
  const answered = (status: number, error: string) =>
    Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { error } } })

  it('shows the reason the server gives when it refuses the assignment', async () => {
    post.mockRejectedValue(answered(409, 'The user already belongs to this tenant'))
    await assign()
    expect(await screen.findByText('admin.user_assign_error. The user already belongs to this tenant')).toBeInTheDocument()
  })

  it('does not show what a failing server says', async () => {
    post.mockRejectedValue(answered(500, 'Keycloak admin API: 502 from realm nekazari'))
    await assign()
    expect(await screen.findByText('admin.user_assign_error. failure.unavailable')).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/Keycloak|realm|status code/)
  })
})
