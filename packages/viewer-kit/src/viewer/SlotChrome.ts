/**
 * SlotChrome — how the host offers "hide this module" to the frame of a module's
 * panel widgets.
 *
 * The host wraps the widgets of ONE module in this context. A `SlotShell` that
 * paints its own header claims the offer and, if it is the first of its module
 * to do so, shows the hide control there (the host says which one). When nothing claims it, the host
 * paints its own thin header instead.
 *
 * Optional on both sides: without a provider `SlotShell` renders exactly as it
 * did before, and a frame that does not know this context simply never claims.
 */
import { createContext } from 'react';

export interface SlotChromeValue {
  /** Hides the whole module in the viewer. */
  onHide: () => void;
  /** Accessible name of the hide control, already translated by the host. */
  hideLabel: string;
  /**
   * A frame with its own header announces itself. The host tells it, now and
   * later, whether it is the one of its module that shows the hide control
   * (the first to claim; the next one when that frame goes away).
   * Returns the function that withdraws the claim.
   */
  claim: (setShowEye: (show: boolean) => void) => () => void;
}

export const SlotChromeContext = createContext<SlotChromeValue | null>(null);
