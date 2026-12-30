/**
 * The host may offer "hide this module" to a module's frame. The offer is
 * optional on both sides: a frame without it renders as it always did.
 */
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { SlotShell, SlotShellCompact } from '../SlotShell';
import { SlotChromeContext, type SlotChromeValue } from '../SlotChrome';

function offer(overrides: Partial<SlotChromeValue> = {}) {
  let owner: symbol | null = null;
  const released = vi.fn();
  const value: SlotChromeValue = {
    onHide: vi.fn(),
    hideLabel: 'Hide Weather',
    claim: vi.fn(() => {
      const id = Symbol('claim');
      const showEye = owner === null;
      if (showEye) owner = id;
      return {
        showEye,
        release: () => {
          if (owner === id) owner = null;
          released();
        },
      };
    }),
    ...overrides,
  };
  return { value, released };
}

describe('SlotShell without the host offer', () => {
  it('renders the same markup as a frame that knows nothing about it', () => {
    const plain = render(
      <SlotShell moduleId="demo" title="Weather" collapsible>
        <p>body</p>
      </SlotShell>,
    );
    const underNull = render(
      <SlotChromeContext.Provider value={null}>
        <SlotShell moduleId="demo" title="Weather" collapsible>
          <p>body</p>
        </SlotShell>
      </SlotChromeContext.Provider>,
    );
    expect(underNull.container.innerHTML).toBe(plain.container.innerHTML);
    // Title, then the collapse button directly in the header: no extra wrapper, no hide control.
    const header = plain.container.querySelector('button[aria-label="Collapse"]')!.parentElement!;
    expect(header.querySelectorAll('button')).toHaveLength(1);
    expect(header.textContent).toBe('Weather');
  });
});

describe('SlotShell with the host offer', () => {
  it('claims it and shows the hide control in its own header', () => {
    const { value } = offer();
    render(
      <SlotChromeContext.Provider value={value}>
        <SlotShell moduleId="demo" title="Weather">
          <p>body</p>
        </SlotShell>
      </SlotChromeContext.Provider>,
    );
    expect(value.claim).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Hide Weather' }));
    expect(value.onHide).toHaveBeenCalledTimes(1);
  });

  it('does not claim when it paints no header', () => {
    const { value } = offer();
    render(
      <SlotChromeContext.Provider value={value}>
        <SlotShell moduleId="demo">
          <p>body</p>
        </SlotShell>
        <SlotShellCompact moduleId="demo">
          <p>compact</p>
        </SlotShellCompact>
      </SlotChromeContext.Provider>,
    );
    expect(value.claim).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Hide Weather' })).toBeNull();
  });

  it('shows one hide control when several frames of a module have a header', () => {
    const { value } = offer();
    render(
      <SlotChromeContext.Provider value={value}>
        <SlotShell moduleId="demo" title="One"><p>a</p></SlotShell>
        <SlotShell moduleId="demo" title="Two"><p>b</p></SlotShell>
        <SlotShell moduleId="demo" title="Three"><p>c</p></SlotShell>
      </SlotChromeContext.Provider>,
    );
    expect(value.claim).toHaveBeenCalledTimes(3);
    expect(screen.getAllByRole('button', { name: 'Hide Weather' })).toHaveLength(1);
  });

  it('releases the claim when the frame goes away', () => {
    const { value, released } = offer();
    const view = render(
      <SlotChromeContext.Provider value={value}>
        <SlotShell moduleId="demo" title="Weather"><p>body</p></SlotShell>
      </SlotChromeContext.Provider>,
    );
    expect(released).not.toHaveBeenCalled();
    view.unmount();
    expect(released).toHaveBeenCalledTimes(1);
  });
});
