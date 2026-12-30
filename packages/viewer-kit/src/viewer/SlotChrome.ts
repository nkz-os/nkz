/**
 * SlotChrome — how the host offers "hide this module" to the frame of a module's
 * panel widgets.
 *
 * The host wraps the widgets of ONE module in this context. A `SlotShell` that
 * paints its own header claims the offer and, if it is the first of its module
 * to do so, shows the hide control there. When nothing claims it, the host
 * paints its own thin header instead.
 *
 * Optional on both sides: without a provider `SlotShell` renders exactly as it
 * did before, and a frame that does not know this context simply never claims.
 */
import { createContext } from 'react';

export interface SlotChromeClaim {
  /** True for the first frame of the module that claims: it shows the hide control. */
  showEye: boolean;
  /** Called when the claiming frame goes away or loses its header. */
  release: () => void;
}

export interface SlotChromeValue {
  /** Hides the whole module in the viewer. */
  onHide: () => void;
  /** Accessible name of the hide control, already translated by the host. */
  hideLabel: string;
  /** A frame with its own header announces itself. */
  claim: () => SlotChromeClaim;
}

export const SlotChromeContext = createContext<SlotChromeValue | null>(null);
