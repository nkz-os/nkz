/**
 * The first-parcel card shows only when the parcel list has answered and is empty:
 * never while loading and never after a failed read, which is not "no parcels".
 */
export function showFirstParcelCard(state: { isLoading: boolean; loaded: boolean; failed: boolean; parcels: number }): boolean {
  return !state.isLoading && state.loaded && !state.failed && state.parcels === 0;
}
