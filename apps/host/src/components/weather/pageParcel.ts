export interface ParcelChoice { id: string; name: string }

/**
 * The parcel a page's weather is about: the one a person chose in any of its
 * cards, else the one the page gives, else the first of the list. Worked out
 * from the same facts by every card and never copied into their state, so the
 * place named and the reading shown cannot be of different parcels.
 */
export function pageParcel(
  parcels: ParcelChoice[], chosen: string | null, given: string | undefined,
): { id: string | undefined; name: string } {
  const id = chosen || given || parcels[0]?.id;
  return { id, name: parcels.find((parcel) => parcel.id === id)?.name ?? '' };
}
