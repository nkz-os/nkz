// Shared by the module box, the slot renderer and the hidden-modules row.
import { createContext, useContext, useMemo } from 'react';

/** DOM id of the row that lists hidden modules; focus goes there when a module hides itself. */
export const HIDDEN_MODULES_TOGGLE_ID = 'nkz-viewer-hidden-modules';

/**
 * Lets a widget tell its box that it is on screen. The call returns the
 * function that takes that back (the widget went away or is loading again).
 */
export const SettleContext = createContext<(() => () => void) | null>(null);

/** For what replaces a widget that failed: an error card is on screen too. */
export const useModulePanelSettle = (): (() => void) | null => {
    const settle = useContext(SettleContext);
    return useMemo(() => (settle ? () => { settle(); } : null), [settle]);
};
