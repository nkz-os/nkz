// On a screen too narrow for both side panels of the viewer, the left one
// starts closed and opening one side closes the other.
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ViewerProvider, useViewer } from '../ViewerContext';
import { panelToClose, NARROW_SCREEN_QUERY, ONE_PANEL_QUERY } from '../viewerPanels';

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
    return <span data-testid="panels">{`${viewer.isLeftPanelOpen}/${viewer.isRightPanelOpen}`}</span>;
}
const mount = () => render(<MemoryRouter><ViewerProvider><Probe /></ViewerProvider></MemoryRouter>);
const panels = () => screen.getByTestId('panels').textContent;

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

    it('tablet: left starts open and gives way to the right one', () => {
        screenIs([ONE_PANEL_QUERY]);
        mount();
        expect(panels()).toBe('true/false');
        act(() => viewer.setRightPanelOpen(true));
        expect(panels()).toBe('false/true');
    });
});
