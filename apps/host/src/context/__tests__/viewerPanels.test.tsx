// On a screen too narrow for both side panels of the viewer, the left one
// starts closed and opening one side closes the other.
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ViewerProvider, useViewer } from '../ViewerContext';
import { barOrSides, bottomBarInsets, panelToClose, NARROW_SCREEN_QUERY, ONE_PANEL_QUERY } from '../viewerPanels';

function screenIs(matching: string[]) {
    vi.stubGlobal('matchMedia', (query: string) => ({
        matches: matching.includes(query),
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
    }));
}

let viewer: ReturnType<typeof useViewer>;
function Probe() {
    viewer = useViewer();
    return (
        <>
            <span data-testid="panels">{`${viewer.isLeftPanelOpen}/${viewer.isRightPanelOpen}`}</span>
            <span data-testid="bar">{String(viewer.isBottomPanelOpen)}</span>
        </>
    );
}
const mount = () => render(<MemoryRouter><ViewerProvider><Probe /></ViewerProvider></MemoryRouter>);
const panels = () => screen.getByTestId('panels').textContent;
const bar = () => screen.getByTestId('bar').textContent;

afterEach(() => vi.unstubAllGlobals());

describe('panelToClose', () => {
    it('closes nothing unless both are open', () => {
        expect(panelToClose({ left: false, right: false }, { left: true, right: false })).toBeNull();
        expect(panelToClose({ left: true, right: true }, { left: false, right: true })).toBeNull();
    });
    it('keeps the side that was just opened', () => {
        expect(panelToClose({ left: true, right: false }, { left: true, right: true })).toBe('left');
        expect(panelToClose({ left: false, right: true }, { left: true, right: true })).toBe('right');
    });
    it('keeps the right side when both were already open', () => {
        expect(panelToClose({ left: true, right: true }, { left: true, right: true })).toBe('left');
    });
    it('keeps the right side when both open at once', () => {
        expect(panelToClose({ left: false, right: false }, { left: true, right: true })).toBe('left');
    });
});

describe('barOrSides', () => {
    const none = { left: false, right: false, bottom: false };
    it('decides nothing unless the bar and a side panel are both open', () => {
        expect(barOrSides(none, { ...none, bottom: true })).toBeNull();
        expect(barOrSides(none, { ...none, left: true })).toBeNull();
    });
    it('opening the bar closes the side panels', () => {
        expect(barOrSides({ ...none, left: true }, { ...none, left: true, bottom: true })).toBe('sides');
    });
    it('opening a side panel closes the bar', () => {
        expect(barOrSides({ ...none, bottom: true }, { ...none, right: true, bottom: true })).toBe('bottom');
    });
});

describe('bottomBarInsets', () => {
    it('steps aside for the panels on a wide screen', () => {
        expect(bottomBarInsets('compact', 'closed', false)).toEqual({ left: '380px', marginRight: '0px' });
        expect(bottomBarInsets('expanded', 'compact', false)).toEqual({ left: '650px', marginRight: '400px' });
        expect(bottomBarInsets('closed', 'expanded', false)).toEqual({ left: '16px', marginRight: '600px' });
    });
    it('keeps the full width where only one panel fits', () => {
        expect(bottomBarInsets('compact', 'closed', true)).toEqual({ left: '16px', marginRight: '0px' });
        expect(bottomBarInsets('closed', 'compact', true)).toEqual({ left: '16px', marginRight: '0px' });
    });
});

describe('viewer panels by screen width', () => {
    it('wide screen: left starts open and both may be open', () => {
        screenIs([]);
        mount();
        expect(panels()).toBe('true/false');
        act(() => viewer.setRightPanelOpen(true));
        expect(panels()).toBe('true/true');
    });

    it('phone: left starts closed', () => {
        screenIs([NARROW_SCREEN_QUERY, ONE_PANEL_QUERY]);
        mount();
        expect(panels()).toBe('false/false');
    });

    it('phone: opening one side closes the other, whoever opens it', () => {
        screenIs([NARROW_SCREEN_QUERY, ONE_PANEL_QUERY]);
        mount();
        act(() => viewer.toggleLeftPanel());
        expect(panels()).toBe('true/false');
        act(() => viewer.selectEntity('urn:ngsi-ld:AgriParcel:acme:p1', 'AgriParcel'));
        expect(panels()).toBe('false/true');
        act(() => viewer.toggleLeftPanel());
        expect(panels()).toBe('true/false');
    });

    it('phone: both opened in the same batch leaves the right one', () => {
        screenIs([NARROW_SCREEN_QUERY, ONE_PANEL_QUERY]);
        mount();
        act(() => { viewer.setLeftPanelOpen(true); viewer.setRightPanelOpen(true); });
        expect(panels()).toBe('false/true');
    });

    it('phone: the bar at the bottom and a side panel take turns', () => {
        screenIs([NARROW_SCREEN_QUERY, ONE_PANEL_QUERY]);
        mount();
        act(() => viewer.toggleLeftPanel());
        act(() => viewer.toggleBottomPanel());
        expect(`${panels()} ${bar()}`).toBe('false/false true');
        act(() => viewer.selectEntity('urn:ngsi-ld:AgriParcel:acme:p1', 'AgriParcel'));
        expect(`${panels()} ${bar()}`).toBe('false/true false');
    });

    it('wide screen: the bar and the panels share the screen', () => {
        screenIs([]);
        mount();
        act(() => viewer.toggleBottomPanel());
        act(() => viewer.setRightPanelOpen(true));
        expect(`${panels()} ${bar()}`).toBe('true/true true');
    });

    it('tablet: left starts open and gives way to the right one', () => {
        screenIs([ONE_PANEL_QUERY]);
        mount();
        expect(panels()).toBe('true/false');
        act(() => viewer.setRightPanelOpen(true));
        expect(panels()).toBe('false/true');
    });
});
