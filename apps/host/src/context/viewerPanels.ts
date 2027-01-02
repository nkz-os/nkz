// Side panels of the viewer on screens too narrow for both.
import { useEffect, useState } from 'react';

/** Phone-sized screen: the left panel starts closed and panels have no expanded step. */
export const NARROW_SCREEN_QUERY = '(max-width: 639px)';
/** Narrower than two open panels plus the strip each leaves free: only one side stays open. */
export const ONE_PANEL_QUERY = '(max-width: 831px)';
/** Phone-sized, or no mouse to hover with: the viewer menu opens and closes by touch. */
export const MENU_BY_TOUCH_QUERY = '(max-width: 639px), (hover: none)';

export interface PanelsOpen {
    left: boolean;
    right: boolean;
}

/**
 * Which side to close when only one may stay open. The side that was just
 * opened stays. When that does not decide (both were already open because the
 * screen got narrower, or both opened at once), the right one stays, since it
 * shows what is selected.
 */
export function panelToClose(before: PanelsOpen, now: PanelsOpen): 'left' | 'right' | null {
    if (!now.left || !now.right) return null;
    return !before.left && before.right ? 'right' : 'left';
}

export interface OverlaysOpen extends PanelsOpen {
    bottom: boolean;
}

/**
 * Where only one panel fits, the bar at the bottom and a side panel do not
 * share the screen either: whichever was just opened stays. `sides` closes
 * both side panels, `bottom` closes the bar.
 */
export function barOrSides(before: OverlaysOpen, now: OverlaysOpen): 'sides' | 'bottom' | null {
    if (!now.bottom || (!now.left && !now.right)) return null;
    return !before.bottom ? 'sides' : 'bottom';
}

type PanelState = 'closed' | 'compact' | 'expanded';

/**
 * Room the bar at the bottom leaves for the side panels. Where only one panel
 * fits, the bar keeps the full width: stepping aside would leave it no width.
 */
export function bottomBarInsets(left: PanelState, right: PanelState, onePanelOnly: boolean): { left: string; marginRight: string } {
    if (onePanelOnly) return { left: '16px', marginRight: '0px' };
    return {
        left: left === 'expanded' ? '650px' : left === 'compact' ? '380px' : '16px',
        marginRight: right === 'expanded' ? '600px' : right === 'compact' ? '400px' : '0px',
    };
}

export function screenMatches(query: string): boolean {
    return typeof window !== 'undefined'
        && typeof window.matchMedia === 'function'
        && window.matchMedia(query).matches;
}

/** Follows a media query, so turning the device is picked up. */
export function useScreenMatches(query: string): boolean {
    const [matches, setMatches] = useState(() => screenMatches(query));
    useEffect(() => {
        if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
        const list = window.matchMedia(query);
        const onChange = () => setMatches(list.matches);
        onChange();
        list.addEventListener('change', onChange);
        return () => list.removeEventListener('change', onChange);
    }, [query]);
    return matches;
}
