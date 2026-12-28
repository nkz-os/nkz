/** Purge dialog: a failed purge is worded by the page; the phases the server reports are still listed. */
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { PurgeTenantDialog } from '../PurgeTenantDialog'

const get = vi.fn()
const del = vi.fn()
vi.mock('@/services/api', () => ({
  default: { get: (...a: unknown[]) => get(...a), delete: (...a: unknown[]) => del(...a) },
}))
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn(), debug: vi.fn(), log: vi.fn() } }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }))

const answered = (status: number, data: unknown) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } })

describe('PurgeTenantDialog failures', () => {
  it('words a failed purge itself, even when the server explains a refusal', async () => {
    get.mockResolvedValue({ data: {} })
    del.mockRejectedValue(answered(409, {
      error: 'relation tenant_acme_rows is locked by pid 4312',
      phases: [{ phase: 'precheck', ok: true }, { phase: 'relational_data', ok: false }],
    }))
    render(<PurgeTenantDialog tenantId="acme" tenantName="Acme" onClose={vi.fn()} onPurged={vi.fn()} />)
    fireEvent.click(await screen.findByText('admin.purge_continue_button'))
    fireEvent.change(screen.getByPlaceholderText('admin.purge_type_tenant_id'), { target: { value: 'acme' } })
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByText('admin.purge_execute_button'))

    expect(await screen.findByText('admin.purge_error. failure.conflict')).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/locked by pid|status code/)
    // What was left half done is still there to read.
    expect(screen.getByText('Deleting relational data')).toBeTruthy()
  })

  it('words a failed inventory read', async () => {
    get.mockRejectedValue(answered(500, { error: 'psycopg2.OperationalError' }))
    render(<PurgeTenantDialog tenantId="acme" tenantName="Acme" onClose={vi.fn()} onPurged={vi.fn()} />)
    expect(await screen.findByText('admin.inventory_load_error. failure.unavailable')).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/psycopg2|status code/)
  })
})
