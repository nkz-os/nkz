/**
 * One module, one way to hide it: in the module frame's own header when it has
 * one, else in a thin header of the host — never both, and never a header that
 * shows up only to go away.
 */
import React, { Suspense } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { SlotChromeContext, SlotShell, SlotShellCompact } from '@nekazari/viewer-kit';

const toggleModule = vi.fn();
// A new function on every call, as the registry does after each change.
vi.mock('@/context/SlotRegistry', () => ({ useSlotRegistry: () => ({ toggleModule: (id: string) => toggleModule(id) }) }));
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (k: string, o?: { module?: string }) => (o?.module ? `${k}:${o.module}` : k), language: 'en' }),
}));
vi.mock('@/components/ModuleIcon', () => ({ ModuleIcon: () => <i data-testid="module-icon" /> }));

import { ModulePanelBox, ModulePanelSettled } from '../ModulePanelBox';
import { useModulePanelSettle } from '../modulePanelSettle';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const module = { id: 'demo', displayName: 'Demo' } as any;
const HIDE = 'viewer.modulesSection.hide:Demo';
const hostHeader = (c: HTMLElement) => c.querySelector('[data-module-box] > div:not([data-module-content])');

/** A widget as the slot renderer mounts it: the widget, then the settle mark. */
const Mounted: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <>
    {children}
    <ModulePanelSettled />
  </>
);

beforeEach(() => toggleModule.mockClear());

describe('ModulePanelBox', () => {
  it('leaves the control to a frame that has its own header', () => {
    const { container } = render(
      <ModulePanelBox module={module}>
        <Mounted><SlotShell moduleId="demo" title="Demo panel"><p>body</p></SlotShell></Mounted>
      </ModulePanelBox>,
    );
    expect(hostHeader(container)).toBeNull();
    expect(screen.getAllByRole('button', { name: HIDE })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: HIDE }));
    expect(toggleModule).toHaveBeenCalledWith('demo');
  });

  it('never paints its own header on the way to a frame that claims', () => {
    // Every DOM change is recorded: the host header must never be inserted, not even for one commit.
    const observer = new MutationObserver(() => {});
    observer.observe(document.body, { childList: true, subtree: true });
    const { container } = render(
      <ModulePanelBox module={module}>
        <Mounted><SlotShell moduleId="demo" title="Demo panel"><p>body</p></SlotShell></Mounted>
      </ModulePanelBox>,
    );
    const added = observer.takeRecords().flatMap(r => Array.from(r.addedNodes));
    observer.disconnect();
    const isHostHeader = (n: Node) =>
      n instanceof HTMLElement && n.parentElement?.hasAttribute('data-module-box') === true && !n.hasAttribute('data-module-content');
    expect(added.length).toBeGreaterThan(0);
    expect(added.filter(isHostHeader)).toHaveLength(0);
    expect(hostHeader(container)).toBeNull();
  });

  it('paints a thin header when no frame claims: compact frame or hand-made title', () => {
    const { container } = render(
      <ModulePanelBox module={module}>
        <Mounted><SlotShellCompact moduleId="demo"><h3>Hand-made title</h3></SlotShellCompact></Mounted>
      </ModulePanelBox>,
    );
    expect(hostHeader(container)).not.toBeNull();
    expect(hostHeader(container)!.textContent).toContain('Demo');
    fireEvent.click(screen.getByRole('button', { name: HIDE }));
    expect(toggleModule).toHaveBeenCalledWith('demo');
  });

  it('paints no header while a widget is still loading, and none after it if the frame claims', async () => {
    let finish: (m: { default: React.ComponentType }) => void = () => {};
    const Lazy = React.lazy(() => new Promise<{ default: React.ComponentType }>(resolve => { finish = resolve; }));
    const { container } = render(
      <ModulePanelBox module={module}>
        <Suspense fallback={<span>loading</span>}>
          <Lazy />
          <ModulePanelSettled />
        </Suspense>
      </ModulePanelBox>,
    );
    expect(screen.getByText('loading')).toBeInTheDocument();
    expect(hostHeader(container)).toBeNull();

    await act(async () => {
      finish({ default: () => <SlotShell moduleId="demo" title="Demo panel"><p>late</p></SlotShell> });
    });
    expect(await screen.findByText('late')).toBeInTheDocument();
    expect(hostHeader(container)).toBeNull();
    expect(screen.getAllByRole('button', { name: HIDE })).toHaveLength(1);
  });

  it('paints the thin header after loading when the loaded widget does not claim', async () => {
    let finish: (m: { default: React.ComponentType }) => void = () => {};
    const Lazy = React.lazy(() => new Promise<{ default: React.ComponentType }>(resolve => { finish = resolve; }));
    const { container } = render(
      <ModulePanelBox module={module}>
        <Suspense fallback={<span>loading</span>}>
          <Lazy />
          <ModulePanelSettled />
        </Suspense>
      </ModulePanelBox>,
    );
    expect(hostHeader(container)).toBeNull();
    await act(async () => {
      finish({ default: () => <div>plain widget</div> });
    });
    expect(await screen.findByText('plain widget')).toBeInTheDocument();
    expect(hostHeader(container)).not.toBeNull();
  });

  it('takes the header back when the claiming frame goes away', () => {
    const Widget: React.FC<{ framed: boolean }> = ({ framed }) =>
      framed ? <SlotShell moduleId="demo" title="Demo panel"><p>body</p></SlotShell> : <div>plain</div>;
    const view = render(
      <ModulePanelBox module={module}><Mounted><Widget framed /></Mounted></ModulePanelBox>,
    );
    expect(hostHeader(view.container)).toBeNull();
    view.rerender(
      <ModulePanelBox module={module}><Mounted><Widget framed={false} /></Mounted></ModulePanelBox>,
    );
    expect(hostHeader(view.container)).not.toBeNull();
  });

  it('shows one control for a module with several framed widgets', () => {
    const { container } = render(
      <ModulePanelBox module={module}>
        <Mounted><SlotShell moduleId="demo" title="One"><p>a</p></SlotShell></Mounted>
        <Mounted><SlotShell moduleId="demo" title="Two"><p>b</p></SlotShell></Mounted>
      </ModulePanelBox>,
    );
    expect(hostHeader(container)).toBeNull();
    expect(screen.getAllByRole('button', { name: HIDE })).toHaveLength(1);
  });

  it('is hidden as a whole when the module renders nothing', () => {
    const { container } = render(
      <ModulePanelBox module={module}><Mounted>{null}</Mounted></ModulePanelBox>,
    );
    const box = container.querySelector('[data-module-box]')!;
    expect(box.querySelector('[data-module-content]')!.childElementCount).toBe(0);
    // The rule that hides it is CSS; the test pins the rule and the empty content it keys on.
    expect(box.className).toContain('has-[>[data-module-content]:empty]:hidden');
  });

  it('replaces its thin header in one step when a frame claims late (skeleton first, frame after)', () => {
    const Widget: React.FC<{ ready: boolean }> = ({ ready }) =>
      ready ? <SlotShell moduleId="demo" title="Demo panel"><p>body</p></SlotShell> : <div>skeleton</div>;
    const view = render(
      <ModulePanelBox module={module}><Mounted><Widget ready={false} /></Mounted></ModulePanelBox>,
    );
    expect(hostHeader(view.container)).not.toBeNull();
    // The claim lands in a layout effect of the same commit, so the next thing painted is already the final state.
    const snapshots: Array<{ host: boolean; eyes: number }> = [];
    view.rerender(
      <ModulePanelBox module={module}><Mounted><Widget ready /></Mounted></ModulePanelBox>,
    );
    snapshots.push({ host: hostHeader(view.container) !== null, eyes: screen.getAllByRole('button', { name: HIDE }).length });
    expect(snapshots).toEqual([{ host: false, eyes: 1 }]);
  });

  it('hands the control to the next framed widget when the one that had it goes away', () => {
    const Pair: React.FC<{ first: boolean }> = ({ first }) => (
      <ModulePanelBox module={module}>
        {first && <Mounted><SlotShell moduleId="demo" title="One"><p>a</p></SlotShell></Mounted>}
        <Mounted><SlotShell moduleId="demo" title="Two"><p>b</p></SlotShell></Mounted>
      </ModulePanelBox>
    );
    const view = render(<Pair first />);
    expect(screen.getAllByRole('button', { name: HIDE })).toHaveLength(1);
    view.rerender(<Pair first={false} />);
    expect(hostHeader(view.container)).toBeNull();
    const eyes = screen.getAllByRole('button', { name: HIDE });
    expect(eyes).toHaveLength(1);
    // The remaining frame carries it, in its own header.
    expect(eyes[0].closest('[data-module-content]')).not.toBeNull();
    expect(screen.getByText('Two').parentElement!.parentElement!.contains(eyes[0])).toBe(true);
  });

  it('keeps the same offer when the registry hands out a new toggle', () => {
    const claims = vi.fn();
    const Spy: React.FC = () => {
      const chrome = React.useContext(SlotChromeContext);
      React.useEffect(() => { claims(chrome); }, [chrome]);
      return null;
    };
    const tree = (round: number) => (
      <ModulePanelBox module={module}><Mounted><Spy key="spy" /></Mounted><i data-round={round} /></ModulePanelBox>
    );
    const view = render(tree(0));
    view.rerender(tree(1));
    view.rerender(tree(2));
    expect(claims).toHaveBeenCalledTimes(1);
  });

  it('shows no thin header while a framed widget is loading again', async () => {
    let wake: () => void = () => {};
    let pending: Promise<void> | null = null;
    const Widget: React.FC<{ round: number }> = () => {
      if (pending) throw pending;
      return <SlotShell moduleId="demo" title="Demo panel"><p>body</p></SlotShell>;
    };
    const tree = (round: number) => (
      <ModulePanelBox module={module}>
        <Suspense fallback={<span>loading again</span>}>
          <Widget round={round} />
          <ModulePanelSettled />
        </Suspense>
      </ModulePanelBox>
    );
    const view = render(tree(0));
    expect(hostHeader(view.container)).toBeNull();

    pending = new Promise<void>(resolve => { wake = resolve; });
    view.rerender(tree(1));
    expect(screen.getByText('loading again')).toBeInTheDocument();
    expect(hostHeader(view.container)).toBeNull();

    await act(async () => { pending = null; wake(); });
    expect(await screen.findByText('body')).toBeVisible();
    expect(hostHeader(view.container)).toBeNull();
    expect(screen.getAllByRole('button', { name: HIDE })).toHaveLength(1);
  });

  it('gives a widget that failed on its first render a way to be hidden', () => {
    class Boundary extends React.Component<{ onError: () => void; children: React.ReactNode }, { failed: boolean }> {
      state = { failed: false };
      static getDerivedStateFromError() { return { failed: true }; }
      componentDidCatch() { this.props.onError(); }
      render() { return this.state.failed ? <div>error card</div> : this.props.children; }
    }
    const Broken: React.FC = () => { throw new Error('boom'); };
    // As the slot renderer mounts a widget: boundary outside, settle mark inside.
    const Slot: React.FC = () => {
      const settle = useModulePanelSettle();
      return (
        <Boundary onError={() => settle?.()}>
          <Broken />
          <ModulePanelSettled />
        </Boundary>
      );
    };
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { container } = render(<ModulePanelBox module={module}><Slot /></ModulePanelBox>);
    quiet.mockRestore();
    expect(screen.getByText('error card')).toBeInTheDocument();
    expect(hostHeader(container)).not.toBeNull();
    expect(screen.getAllByRole('button', { name: HIDE })).toHaveLength(1);
  });

  it('moves focus to the hidden-modules row after hiding', () => {
    vi.useFakeTimers();
    const row = document.createElement('button');
    row.id = 'nkz-viewer-hidden-modules';
    document.body.appendChild(row);
    render(
      <ModulePanelBox module={module}>
        <Mounted><SlotShell moduleId="demo" title="Demo panel"><p>body</p></SlotShell></Mounted>
      </ModulePanelBox>,
    );
    fireEvent.click(screen.getByRole('button', { name: HIDE }));
    vi.runAllTimers();
    vi.useRealTimers();
    expect(document.activeElement).toBe(row);
    row.remove();
  });

  it('falls back to its own header when the module runs another copy of the viewer kit', async () => {
    // A module that fell back to its bundled copy has a different context object:
    // its frame cannot see the offer, so nobody claims.
    vi.resetModules();
    const otherCopy = await import('@nekazari/viewer-kit');
    expect(otherCopy.SlotChromeContext).not.toBe(SlotChromeContext);
    const Other = otherCopy.SlotShell;
    const { container } = render(
      <ModulePanelBox module={module}>
        <Mounted><Other moduleId="demo" title="Old frame"><p>body</p></Other></Mounted>
      </ModulePanelBox>,
    );
    expect(screen.getByText('Old frame')).toBeInTheDocument();
    expect(hostHeader(container)).not.toBeNull();
    expect(screen.getAllByRole('button', { name: HIDE })).toHaveLength(1);
  });
});
