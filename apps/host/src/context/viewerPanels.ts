// Side panels of the viewer on screens too narrow for both.
import { useEffect, useState } from 'react';

/** Phone-sized screen: the left panel starts closed and panels have no expanded step. */
export const NARROW_SCREEN_QUERY = '(max-width: 639px)';
/** Narrower than two open panels plus the strip each leaves free: only one side stays open. */
export const ONE_PANEL_QUERY = '(max-width: 831px)';

export interface PanelsOpen {
    left: boolean;
    right: boolean;
}

/**
 * Which side to close when only one may stay open. The side that was just
 * opened stays; if both were already open (the screen got narrower), the
 * right one stays, since it shows what is selected.
 */
export function panelToClose(before: PanelsOpen, now: PanelsOpen): 'left' | 'right' | null {
    if (!now.left || !now.right) return null;
    return now.left && !before.left ? 'right' : 'left';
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
