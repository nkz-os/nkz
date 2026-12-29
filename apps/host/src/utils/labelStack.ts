/**
 * Map labels of things drawn at the same point: each gets its place in a
 * column, so they can all be read. Only the label moves; the point stays
 * where the thing is.
 */

/** Two points closer than this (about 1 m) are drawn as the same point. */
const SAME_POINT_DECIMALS = 5;

export interface LabelledPoint {
  id: string;
  lng: number;
  lat: number;
}

/** Position of each label in the column of its point: 0 for the first there, 1 for the next, and so on. */
export function labelStackIndex(points: readonly LabelledPoint[]): Map<string, number> {
  const taken = new Map<string, number>();
  const index = new Map<string, number>();
  for (const { id, lng, lat } of points) {
    const place = `${lng.toFixed(SAME_POINT_DECIMALS)},${lat.toFixed(SAME_POINT_DECIMALS)}`;
    const position = taken.get(place) ?? 0;
    index.set(id, position);
    taken.set(place, position + 1);
  }
  return index;
}
